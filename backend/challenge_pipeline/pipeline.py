"""Adding, refreshing, reviewing and retiring challenges.

Life of a link: submit -> fetch -> extract -> check -> admin review -> published -> re-fetched on
a schedule (hourly within 48 h of a date, else every 6 h) -> archived 14 days after its last
date. A page whose text has not changed adds nothing; a change creates a new version, which goes
live on its own only when it passes every check and leaves the timeline, eligibility, team size
and prizes as they were.
"""

from __future__ import annotations

import asyncio
import hashlib
import time as monotonic_time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
import structlog
from anthropic import AsyncAnthropic
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_pipeline.extraction import (
    CRITICAL_TOPICS,
    EXTRACTION_MODEL,
    PROMPT_VERSION,
    build_version,
    changed_topics,
    extract,
)
from challenge_pipeline.fetching import (
    FeedEvent,
    FetchError,
    challenge_url,
    fetch_feed,
    fetch_page,
    is_hackerearth,
    link_key,
    new_http_client,
    resolve_url,
)
from core.orm import (
    Challenge,
    ChallengeCheckResult,
    ChallengePhase,
    ChallengeReviewState,
    ChallengeState,
    ChallengeUrl,
    ChallengeVersion,
)
from kb_pipeline.pipeline import SessionFactory
from services import ops
from services.alerts import send_alert

logger = structlog.get_logger(__name__)

AUTO_REVIEWER = "auto (no critical change)"
SYNC_ACTOR = "auto sync"
_CLAIM_TIMEOUT = timedelta(minutes=5)
_NEAR_DEADLINE = timedelta(hours=48)
_NEAR_DEADLINE_INTERVAL = timedelta(hours=1)
_NORMAL_INTERVAL = timedelta(hours=6)
_ARCHIVE_AFTER_LAST_DATE = timedelta(days=14)
_PRUNE_ARCHIVED_AFTER = timedelta(days=90)
_ALERT_AFTER_FAILURES = 2
_SUGGEST_ARCHIVE_AFTER_NOT_FOUND = 3
_FEED_CACHE_SECONDS = 600


class ChallengeError(Exception):
    """A request the admin can fix (wrong state, unknown version); the message says what."""


def content_hash(page_text: str) -> str:
    return hashlib.sha256(page_text.encode()).hexdigest()


@dataclass(frozen=True)
class SubmitOutcome:
    outcome: str  # created | already_tracked | alias_added
    challenge_id: int
    title: str


async def _challenge_for_urls(session: AsyncSession, urls: set[str]) -> Challenge | None:
    return await session.scalar(
        select(Challenge)
        .join(ChallengeUrl, ChallengeUrl.challenge_id == Challenge.id)
        .where(ChallengeUrl.url.in_(urls))
        .limit(1)
    )


async def _add_aliases(session: AsyncSession, challenge_id: int, urls: set[str], actor: str):
    await session.execute(
        insert(ChallengeUrl)
        .values([{"url": url, "challenge_id": challenge_id, "added_by": actor} for url in urls])
        .on_conflict_do_nothing()
    )


async def _feed_events(http_client: httpx.AsyncClient) -> list[FeedEvent]:
    """The feed is a cross-check, never required: if it is down, work goes on without it."""
    try:
        return await fetch_feed(http_client)
    except (httpx.HTTPError, ValueError):
        logger.warning("challenge_feed_unavailable", exc_info=True)
        return []


async def _feed_event_for(
    http_client: httpx.AsyncClient, feed: list[FeedEvent], urls: set[str]
) -> FeedEvent | None:
    """The feed entry for a page: same link, or a feed link that redirects to the page."""
    for event in feed:
        if event.url in urls:
            return event
    for event in feed:
        try:
            if await resolve_url(http_client, event.url) in urls:
                return event
        except FetchError:
            continue
    return None


def _phase_rows(version_id: int, built) -> list[ChallengePhase]:
    return [ChallengePhase(version_id=version_id, **phase.__dict__) for phase in built.phases]


async def submit_url(
    session_factory: SessionFactory,
    http_client: httpx.AsyncClient,
    client: AsyncAnthropic,
    url: str,
    actor: str,
    any_host: bool = False,
) -> SubmitOutcome:
    """Track a challenge from a link, unless that link or its event is already tracked.

    Raises ChallengeUrlError (not a challenge link) or FetchError (page unreachable).
    """
    submitted = link_key(url) if any_host and not is_hackerearth(url) else challenge_url(url)
    async with session_factory() as session:
        if known := await _challenge_for_urls(session, {submitted}):
            return SubmitOutcome("already_tracked", known.id, known.title)
    page = await fetch_page(http_client, url, any_host)
    landed = link_key(page.final_url)
    feed_event = await _feed_event_for(
        http_client, await _feed_events(http_client), {submitted, landed}
    )
    urls = {submitted, landed} | ({feed_event.url} if feed_event else set())
    async with session_factory() as session, session.begin():
        if known := await _challenge_for_urls(session, urls):
            await _add_aliases(session, known.id, urls, actor)
            return SubmitOutcome("alias_added", known.id, known.title)

    built = build_version(
        await extract(client, page.page_text, session_factory), page.page_text, feed_event
    )
    now = datetime.now(UTC)
    try:
        async with session_factory() as session, session.begin():
            challenge = Challenge(
                canonical_url=page.final_url,
                feed_url=feed_event.url if feed_event else None,
                title=built.details["title"],
                organiser=built.details["organiser"],
                state=ChallengeState.DRAFT,
                last_checked_at=now,
                last_check_result=ChallengeCheckResult.CREATED,
                created_by=actor,
            )
            session.add(challenge)
            await session.flush()
            await _add_aliases(session, challenge.id, urls, actor)
            version = ChallengeVersion(
                challenge_id=challenge.id,
                content_hash=content_hash(page.page_text),
                fetched_url=page.final_url,
                page_text=page.page_text,
                details=built.details,
                validation=built.validation,
                extraction_model=EXTRACTION_MODEL,
                prompt_version=PROMPT_VERSION,
                review_state=ChallengeReviewState.PENDING_REVIEW,  # the first version: always
            )
            session.add(version)
            await session.flush()
            session.add_all(_phase_rows(version.id, built))
    except IntegrityError:  # someone added the same event while this one was being read
        async with session_factory() as session, session.begin():
            known = await _challenge_for_urls(session, urls)
            if known is None:
                raise
            await _add_aliases(session, known.id, urls, actor)
            return SubmitOutcome("alias_added", known.id, known.title)
    return SubmitOutcome("created", challenge.id, challenge.title)


# --- Daily sync -------------------------------------------------------------------------------


async def sync_feed(
    session_factory: SessionFactory, http_client: httpx.AsyncClient, client: AsyncAnthropic
) -> dict:
    """Add every live or upcoming event on hackerearth.com that is not tracked yet, and publish
    it unless a check blocks it (then it waits for an admin as a draft)."""
    stats = {"added": 0, "published": 0}
    for event in await _feed_events(http_client):
        try:
            outcome = await submit_url(session_factory, http_client, client, event.url, SYNC_ACTOR)
        except FetchError as error:  # expected for off-site events: no traceback
            logger.warning("challenge_sync_skipped", url=event.url, reason=str(error))
            continue
        except Exception:  # one bad event must not stop the rest
            logger.warning("challenge_sync_skipped", url=event.url, exc_info=True)
            continue
        if outcome.outcome != "created":
            continue
        stats["added"] += 1
        async with session_factory() as session, session.begin():
            version = await session.scalar(
                select(ChallengeVersion).where(
                    ChallengeVersion.challenge_id == outcome.challenge_id
                )
            )
            if not any(issue["blocking"] for issue in version.validation["issues"]):
                await approve(session, outcome.challenge_id, version.id, SYNC_ACTOR, None)
                stats["published"] += 1
            ops.record_action(
                session,
                SYNC_ACTOR,
                "challenge_created",
                str(outcome.challenge_id),
                {"url": event.url},
            )
    forget_feed_cache()
    return stats


# --- Refresh ----------------------------------------------------------------------------------


async def _claim(session_factory: SessionFactory, challenge_id: int) -> Challenge | None:
    """Marks the challenge as refreshing; None if another refresh is running (or it's gone)."""
    async with session_factory() as session, session.begin():
        return await session.scalar(
            update(Challenge)
            .where(
                Challenge.id == challenge_id,
                or_(
                    Challenge.refresh_started_at.is_(None),
                    Challenge.refresh_started_at < func.now() - _CLAIM_TIMEOUT,
                ),
            )
            .values(refresh_started_at=func.now())
            .returning(Challenge)
        )


async def _record_failure(
    session_factory: SessionFactory, challenge: Challenge, error: FetchError
) -> dict:
    failures = challenge.failed_checks + 1
    message = str(error)
    if error.status_code in (404, 410) and failures >= _SUGGEST_ARCHIVE_AFTER_NOT_FOUND:
        message += f" (page not found {failures} times in a row: consider archiving)"
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Challenge)
            .where(Challenge.id == challenge.id)
            .values(
                failed_checks=failures,
                last_error=message,
                last_checked_at=func.now(),
                last_check_result=ChallengeCheckResult.FAILED,
                refresh_started_at=None,
            )
        )
    if failures == _ALERT_AFTER_FAILURES:
        try:
            await send_alert(
                f"Challenge '{challenge.title}' could not be refreshed twice in a row: {message}. "
                "The bot keeps answering from the last approved version."
            )
        except Exception:
            logger.exception("challenge_alert_failed", challenge_id=challenge.id)
    return {"result": ChallengeCheckResult.FAILED.value, "error": message}


async def _published(session: AsyncSession, challenge_id: int) -> ChallengeVersion | None:
    return await session.scalar(
        select(ChallengeVersion).where(
            ChallengeVersion.challenge_id == challenge_id, ChallengeVersion.is_published
        )
    )


async def phases_of(session: AsyncSession, version_id: int) -> list[ChallengePhase]:
    return list(
        await session.scalars(
            select(ChallengePhase)
            .where(ChallengePhase.version_id == version_id)
            .order_by(ChallengePhase.position)
        )
    )


async def _publish(session: AsyncSession, version: ChallengeVersion, reviewer: str, note=None):
    """Make this the version the bot answers from (the old one stays for history)."""
    await session.execute(
        update(ChallengeVersion)
        .where(ChallengeVersion.challenge_id == version.challenge_id, ChallengeVersion.is_published)
        .values(is_published=False)
    )
    await session.flush()
    version.is_published = True
    version.review_state = ChallengeReviewState.APPROVED
    version.reviewed_by = reviewer
    version.reviewed_at = datetime.now(UTC)
    version.review_note = note
    await session.execute(
        update(Challenge)
        .where(Challenge.id == version.challenge_id)
        .values(title=version.details["title"], organiser=version.details["organiser"])
    )


async def refresh(
    session_factory: SessionFactory,
    http_client: httpx.AsyncClient,
    client: AsyncAnthropic,
    challenge_id: int,
) -> dict:
    """Fetch the page again. {"result": unchanged | changed | failed | busy, ...}."""
    challenge = await _claim(session_factory, challenge_id)
    if challenge is None:
        return {"result": "busy"}
    try:
        return await _refresh_claimed(session_factory, http_client, client, challenge)
    finally:
        async with session_factory() as session, session.begin():
            await session.execute(
                update(Challenge)
                .where(Challenge.id == challenge_id)
                .values(refresh_started_at=None)
            )


async def _refresh_claimed(
    session_factory: SessionFactory,
    http_client: httpx.AsyncClient,
    client: AsyncAnthropic,
    challenge: Challenge,
) -> dict:
    try:
        page = await fetch_page(
            http_client,
            challenge.canonical_url,
            any_host=not is_hackerearth(challenge.canonical_url),
        )
    except FetchError as error:
        return await _record_failure(session_factory, challenge, error)
    page_hash = content_hash(page.page_text)
    async with session_factory() as session, session.begin():
        moved_within_site = (
            urlsplit(page.final_url).hostname == urlsplit(challenge.canonical_url).hostname
        )
        if page.final_url != challenge.canonical_url and moved_within_site:  # remember it
            await _add_aliases(session, challenge.id, {link_key(page.final_url)}, "refresh")
        latest = await session.scalar(
            select(ChallengeVersion)
            .where(ChallengeVersion.challenge_id == challenge.id)
            .order_by(ChallengeVersion.fetched_at.desc(), ChallengeVersion.id.desc())
            .limit(1)
        )
        checked = {
            "last_checked_at": func.now(),
            "failed_checks": 0,
            "last_error": None,
        }
        if latest and latest.content_hash == page_hash:
            await session.execute(
                update(Challenge)
                .where(Challenge.id == challenge.id)
                .values(last_check_result=ChallengeCheckResult.UNCHANGED, **checked)
            )
            return {"result": ChallengeCheckResult.UNCHANGED.value}
        earlier = await session.scalar(
            select(ChallengeVersion).where(
                ChallengeVersion.challenge_id == challenge.id,
                ChallengeVersion.content_hash == page_hash,
            )
        )
        if earlier is not None and earlier.is_published:
            # Back to the text that is live: any change waiting for review no longer applies.
            await session.execute(
                update(ChallengeVersion)
                .where(
                    ChallengeVersion.challenge_id == challenge.id,
                    ChallengeVersion.review_state == ChallengeReviewState.PENDING_REVIEW,
                )
                .values(review_state=ChallengeReviewState.SUPERSEDED)
            )
            await session.execute(
                update(Challenge)
                .where(Challenge.id == challenge.id)
                .values(last_check_result=ChallengeCheckResult.UNCHANGED, **checked)
            )
            return {"result": ChallengeCheckResult.UNCHANGED.value, "reverted_to_published": True}
        # Text seen before but not live (rejected or superseded): it is read and reviewed afresh.
        earlier_id = earlier.id if earlier is not None else None

    feed = await _feed_events(http_client)
    feed_event = next((event for event in feed if event.url == challenge.feed_url), None)
    built = build_version(
        await extract(client, page.page_text, session_factory), page.page_text, feed_event
    )

    async with session_factory() as session, session.begin():
        published = await _published(session, challenge.id)
        topics = (
            changed_topics(
                published.details,
                await phases_of(session, published.id),
                built.details,
                built.phases,
            )
            if published
            else []
        )
        await session.execute(
            update(ChallengeVersion)
            .where(
                ChallengeVersion.challenge_id == challenge.id,
                ChallengeVersion.review_state == ChallengeReviewState.PENDING_REVIEW,
            )
            .values(review_state=ChallengeReviewState.SUPERSEDED)
        )
        if earlier_id is not None:  # replaced by a fresh row with this read's results
            await session.execute(delete(ChallengeVersion).where(ChallengeVersion.id == earlier_id))
        version = ChallengeVersion(
            challenge_id=challenge.id,
            content_hash=page_hash,
            fetched_url=page.final_url,
            page_text=page.page_text,
            details=built.details,
            validation=built.validation,
            changed_topics=topics,
            extraction_model=EXTRACTION_MODEL,
            prompt_version=PROMPT_VERSION,
            review_state=ChallengeReviewState.PENDING_REVIEW,
        )
        session.add(version)
        await session.flush()
        session.add_all(_phase_rows(version.id, built))
        auto_publish = (
            published is not None
            and is_hackerearth(challenge.canonical_url)  # other sites: an admin reads every change
            and is_hackerearth(page.final_url)
            and not built.has_blocking_issues
            and not CRITICAL_TOPICS.intersection(topics)
        )
        if auto_publish:
            await _publish(session, version, AUTO_REVIEWER)
        await session.execute(
            update(Challenge)
            .where(Challenge.id == challenge.id)
            .values(last_check_result=ChallengeCheckResult.CHANGED, **checked)
        )
    return {
        "result": ChallengeCheckResult.CHANGED.value,
        "version_id": version.id,
        "published": auto_publish,
        "changed_topics": topics,
    }


# --- Review and state -------------------------------------------------------------------------


async def approve(session: AsyncSession, challenge_id: int, version_id: int, actor: str, note):
    version = await session.get(ChallengeVersion, version_id)
    if version is None or version.challenge_id != challenge_id:
        raise ChallengeError("Version not found")
    if version.review_state != ChallengeReviewState.PENDING_REVIEW:
        raise ChallengeError(
            f"Only a version waiting for review can be approved ({version.review_state})"
        )
    await _publish(session, version, actor, note)
    challenge = await session.get(Challenge, challenge_id)
    if challenge.state == ChallengeState.DRAFT:
        challenge.state = ChallengeState.LIVE


async def reject(session: AsyncSession, challenge_id: int, version_id: int, actor: str, note):
    version = await session.get(ChallengeVersion, version_id)
    if version is None or version.challenge_id != challenge_id:
        raise ChallengeError("Version not found")
    if version.review_state != ChallengeReviewState.PENDING_REVIEW:
        raise ChallengeError(
            f"Only a version waiting for review can be rejected ({version.review_state})"
        )
    version.review_state = ChallengeReviewState.REJECTED
    version.reviewed_by = actor
    version.reviewed_at = datetime.now(UTC)
    version.review_note = note


async def set_state(session: AsyncSession, challenge_id: int, state: ChallengeState) -> None:
    challenge = await session.get(Challenge, challenge_id)
    if challenge is None:
        raise ChallengeError("Challenge not found")
    if state == ChallengeState.LIVE and await _published(session, challenge_id) is None:
        raise ChallengeError("Approve a version before putting the challenge live")
    if state == ChallengeState.DRAFT:
        raise ChallengeError("A challenge cannot go back to draft")
    challenge.state = state
    challenge.archived_at = datetime.now(UTC) if state == ChallengeState.ARCHIVED else None


# --- Schedule ---------------------------------------------------------------------------------


def refresh_interval(phases: list, now: datetime) -> timedelta:
    """Hourly while any date on the timeline is within 48 hours, else every 6 hours."""
    for phase in phases:
        for moment in (phase.starts_at, phase.ends_at):
            if moment and now - _NEAR_DEADLINE_INTERVAL <= moment <= now + _NEAR_DEADLINE:
                return _NEAR_DEADLINE_INTERVAL
    return _NORMAL_INTERVAL


def last_date(phases: list) -> datetime | None:
    moments = [m for phase in phases for m in (phase.starts_at, phase.ends_at) if m]
    return max(moments, default=None)


async def current_timelines(session: AsyncSession, challenge_ids: list[int]) -> dict[int, list]:
    """Each challenge's published timeline, else its newest one (a draft has nothing published
    yet). Two queries, however many challenges."""
    versions = dict(
        (
            await session.execute(
                select(ChallengeVersion.id, ChallengeVersion.challenge_id)
                .where(ChallengeVersion.challenge_id.in_(challenge_ids))
                .ext(distinct_on(ChallengeVersion.challenge_id))
                .order_by(
                    ChallengeVersion.challenge_id,
                    ChallengeVersion.is_published.desc(),
                    ChallengeVersion.fetched_at.desc(),
                )
            )
        ).all()
    )
    timelines: dict[int, list] = {challenge_id: [] for challenge_id in challenge_ids}
    for phase in await session.scalars(
        select(ChallengePhase)
        .where(ChallengePhase.version_id.in_(versions))
        .order_by(ChallengePhase.position)
    ):
        timelines[versions[phase.version_id]].append(phase)
    return timelines


async def run_scheduled(
    session_factory: SessionFactory,
    http_client: httpx.AsyncClient,
    client: AsyncAnthropic,
    now: datetime | None = None,
) -> dict:
    """Refresh what is due, archive what has ended, prune long-archived history."""
    now = now or datetime.now(UTC)
    stats = {"refreshed": 0, "archived": 0, "pruned_versions": 0}
    async with session_factory() as session:
        candidates = list(
            await session.scalars(
                select(Challenge).where(
                    Challenge.state.in_(
                        [ChallengeState.DRAFT, ChallengeState.LIVE, ChallengeState.PAUSED]
                    )
                )
            )
        )
        timelines = await current_timelines(session, [c.id for c in candidates])

    for challenge in candidates:
        ended = last_date(timelines[challenge.id])
        if ended and ended + _ARCHIVE_AFTER_LAST_DATE < now:
            async with session_factory() as session, session.begin():
                await set_state(session, challenge.id, ChallengeState.ARCHIVED)
            stats["archived"] += 1
            continue
        if challenge.state == ChallengeState.PAUSED:
            continue
        interval = refresh_interval(timelines[challenge.id], now)
        if challenge.last_checked_at is None or now - challenge.last_checked_at >= interval:
            try:
                outcome = await refresh(session_factory, http_client, client, challenge.id)
            except Exception:
                logger.exception("challenge_refresh_failed", challenge_id=challenge.id)
                continue
            logger.info("challenge_refreshed", challenge_id=challenge.id, **outcome)
            stats["refreshed"] += 1

    async with session_factory() as session, session.begin():
        pruned = await session.execute(
            delete(ChallengeVersion).where(
                ChallengeVersion.challenge_id.in_(
                    select(Challenge.id).where(
                        Challenge.state == ChallengeState.ARCHIVED,
                        Challenge.archived_at < now - _PRUNE_ARCHIVED_AFTER,
                    )
                ),
                ChallengeVersion.is_published.is_(False),
            )
        )
        stats["pruned_versions"] = pruned.rowcount
    return stats


# --- Events on hackerearth.com not yet tracked --------------------------------------------------

_feed_cache: tuple[float, list[dict]] | None = None
_feed_refresh: asyncio.Task | None = None


async def _load_feed(http_client: httpx.AsyncClient) -> list[dict]:
    global _feed_cache

    async def entry(event: FeedEvent) -> dict:
        try:
            final_url = await resolve_url(http_client, event.url)
        except FetchError:
            final_url = event.url  # already a key
        return {
            "title": event.title,
            "url": event.url,
            "final_url": final_url,
            "status": event.status,
            "starts_at": event.starts_at,
            "ends_at": event.ends_at,
        }

    events = list(await asyncio.gather(*map(entry, await _feed_events(http_client))))
    # The feed being down gives an empty list: keep what we had rather than show nothing.
    if not events and _feed_cache:
        events = _feed_cache[1]
    _feed_cache = (monotonic_time.monotonic(), events)
    return events


async def _reload_feed() -> None:
    try:
        async with new_http_client() as http_client:
            await _load_feed(http_client)
    except Exception:
        logger.warning("challenge_feed_reload_failed", exc_info=True)


async def untracked_feed_events(
    session_factory: SessionFactory, http_client: httpx.AsyncClient
) -> list[dict]:
    """Live and upcoming events from the feed, each marked with the challenge tracking it.

    Only the remote list is cached; "tracked" is read from the database every time. A list
    older than 10 minutes is still returned at once and reloaded behind the request.

    shortcut: cached per process; move to a shared cache if the console runs on several
    replicas and the list must agree.
    """
    global _feed_refresh
    if _feed_cache is None:
        events = await _load_feed(http_client)
    else:
        loaded_at, events = _feed_cache
        stale = monotonic_time.monotonic() - loaded_at >= _FEED_CACHE_SECONDS
        if stale and (_feed_refresh is None or _feed_refresh.done()):
            _feed_refresh = asyncio.create_task(_reload_feed(), name="challenge-feed")
    async with session_factory() as session:
        known = dict(
            (
                await session.execute(
                    select(ChallengeUrl.url, ChallengeUrl.challenge_id).where(
                        ChallengeUrl.url.in_(
                            [e["url"] for e in events] + [e["final_url"] for e in events]
                        )
                    )
                )
            ).all()
        )
    return [
        event | {"challenge_id": known.get(event["url"]) or known.get(event["final_url"])}
        for event in events
    ]


def forget_feed_cache() -> None:
    """Drop the cached feed list, so the next read fetches it again."""
    global _feed_cache
    _feed_cache = None

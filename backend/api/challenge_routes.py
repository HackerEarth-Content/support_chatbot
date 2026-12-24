"""Admin routes for challenges (hackerearth.com events the bot answers about).

GET  /v1/admin/challenges?state=live           list, with status and next date computed now
POST /v1/admin/challenges {"url"}              track a link: created, already_tracked, alias_added
GET  /v1/admin/challenges/feed                 events on hackerearth.com, marked if tracked
GET  /v1/admin/challenges/{id}                 published and pending versions, history, bot preview
POST /v1/admin/challenges/{id}/refresh         re-scrape now
POST /v1/admin/challenges/{id}/versions/{version_id}/approve|reject  {"note"}
PUT  /v1/admin/challenges/{id}/state {"state": "live" | "paused" | "archived"}

Adding, refreshing and the feed fetch pages: when slow they answer 202 {job_id}; poll
GET /v1/admin/jobs/{job_id}.

Changes need X-Admin-Actor and are written to the audit log with the change.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from anthropic import AsyncAnthropic
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api.admin_routes import Actor, require_admin
from challenge_pipeline import pipeline
from challenge_pipeline.extraction import ExtractionDeclinedError
from challenge_pipeline.fetching import ChallengeUrlError, FetchError, new_http_client
from core.database import db_manager
from core.orm import (
    Challenge,
    ChallengeCheckResult,
    ChallengePhase,
    ChallengeReviewState,
    ChallengeState,
    ChallengeUrl,
    ChallengeVersion,
)
from services import background, ops
from services.challenges import (
    LiveChallenge,
    event_status,
    phase_when,
    render_challenge,
    render_index,
)

# Many links can be queued at once; this many pages are read at the same time.
_adding = asyncio.Semaphore(3)

router = APIRouter(
    prefix="/v1/admin/challenges", tags=["admin"], dependencies=[Depends(require_admin)]
)


def _client(request: Request) -> AsyncAnthropic:
    client = getattr(request.app.state, "anthropic", None)
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "ANTHROPIC_API_KEY not set")
    return client


def _phase_out(phase: ChallengePhase, now: datetime) -> dict:
    return {
        "name": phase.name,
        "description": phase.description,
        "starts_at": phase.starts_at,
        "ends_at": phase.ends_at,
        "precision": phase.date_precision,
        "source_timezone": phase.source_timezone,
        "source_text": phase.source_text,
        "when": phase_when(phase, now, None),
    }


def _status_out(phases: list[ChallengePhase], now: datetime) -> dict:
    current = event_status(phases, now)
    return {
        "status": current.status,
        "current_phase": current.current_phase.name if current.current_phase else None,
        "next_phase": (
            {"name": current.next_phase.name, "when": phase_when(current.next_phase, now, None)}
            if current.next_phase
            else None
        ),
    }


@router.get("")
async def list_challenges(
    state: Annotated[ChallengeState | None, Query()] = None,
) -> list[dict]:
    now = datetime.now(UTC)
    async with db_manager.session_factory() as session:
        query = select(Challenge).order_by(Challenge.created_at.desc())
        if state:
            query = query.where(Challenge.state == state)
        challenges = list(await session.scalars(query))
        ids = [challenge.id for challenge in challenges]
        pending = dict(
            (
                await session.execute(
                    select(ChallengeVersion.challenge_id, ChallengeVersion.changed_topics).where(
                        ChallengeVersion.challenge_id.in_(ids),
                        ChallengeVersion.review_state == ChallengeReviewState.PENDING_REVIEW,
                    )
                )
            ).all()
        )
        link_counts = dict(
            (
                await session.execute(
                    select(ChallengeUrl.challenge_id, func.count())
                    .where(ChallengeUrl.challenge_id.in_(ids))
                    .group_by(ChallengeUrl.challenge_id)
                )
            ).all()
        )
        timelines = await pipeline.current_timelines(session, ids)
        rows = []
        for challenge in challenges:
            timeline = timelines[challenge.id]
            rows.append(
                {
                    "id": challenge.id,
                    "title": challenge.title,
                    "organiser": challenge.organiser,
                    "url": challenge.canonical_url,
                    "state": challenge.state,
                    **_status_out(timeline, now),
                    "last_checked_at": challenge.last_checked_at,
                    "last_check_result": challenge.last_check_result,
                    "last_error": challenge.last_error,
                    "refreshing": challenge.refresh_started_at is not None,
                    "pending_review": challenge.id in pending,
                    "pending_topics": pending.get(challenge.id, []),
                    "link_count": link_counts.get(challenge.id, 0),
                    "has_updates": bool(challenge.organiser_updates),
                }
            )
    return rows


class SubmitIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


@router.post("")
async def submit(body: SubmitIn, actor: Actor, request: Request) -> Any:
    client = _client(request)

    async def queued() -> dict:
        async with _adding:
            return await _submit(client, body, actor)

    return await background.run("admin", queued, key=body.url)


async def _submit(client: AsyncAnthropic, body: SubmitIn, actor: str) -> dict:
    try:
        async with new_http_client() as http_client:
            outcome = await pipeline.submit_url(
                db_manager.session_factory, http_client, client, body.url, actor, any_host=True
            )
    except ChallengeUrlError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except FetchError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from None
    except ExtractionDeclinedError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The page could not be read") from None
    async with db_manager.session_factory() as session, session.begin():
        ops.record_action(
            session,
            actor,
            f"challenge_{outcome.outcome}",
            str(outcome.challenge_id),
            {"url": body.url},
        )
    return outcome.__dict__


@router.get("/feed")
async def feed() -> Any:
    return await background.run("admin", _feed, key="feed")


async def _feed() -> list[dict]:
    async with new_http_client() as http_client:
        return await pipeline.untracked_feed_events(db_manager.session_factory, http_client)


def _preview(
    challenge: Challenge,
    version: ChallengeVersion,
    phases: list[ChallengePhase],
    withheld: set[str],
    now: datetime,
) -> str:
    """Exactly what the bot is given about this event right now (user time zone unknown)."""
    live = LiveChallenge(
        id=challenge.id,
        title=version.details["title"],
        organiser=version.details["organiser"],
        url=challenge.canonical_url,
        summary=version.details["summary"],
        facts=version.details["facts"],
        faqs=version.details["faqs"],
        phases=phases,
        organiser_updates=challenge.organiser_updates,
        last_checked_at=challenge.last_checked_at,
        last_check_failed=challenge.last_check_result == ChallengeCheckResult.FAILED,
        withheld_topics=withheld,
    )
    return render_index([live], now).strip() + "\n\n" + render_challenge(live, now, None)


@router.get("/{challenge_id}")
async def get_challenge(challenge_id: int) -> dict:
    now = datetime.now(UTC)
    async with db_manager.session_factory() as session:
        challenge = await session.get(Challenge, challenge_id)
        if challenge is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Challenge not found")
        versions = list(
            await session.scalars(
                select(ChallengeVersion)
                .where(ChallengeVersion.challenge_id == challenge_id)
                .order_by(ChallengeVersion.fetched_at.desc(), ChallengeVersion.id.desc())
            )
        )
        links = list(
            await session.scalars(
                select(ChallengeUrl.url).where(ChallengeUrl.challenge_id == challenge_id)
            )
        )
        published = next((v for v in versions if v.is_published), None)
        pending = next(
            (v for v in versions if v.review_state == ChallengeReviewState.PENDING_REVIEW), None
        )
        timelines = {
            v.id: await pipeline.phases_of(session, v.id) for v in (published, pending) if v
        }

    def version_out(version: ChallengeVersion | None) -> dict | None:
        if version is None:
            return None
        phases = timelines[version.id]
        return {
            "id": version.id,
            "fetched_at": version.fetched_at,
            "review_state": version.review_state,
            "changed_topics": version.changed_topics,
            "validation": version.validation,
            "details": version.details,
            "phases": [_phase_out(phase, now) for phase in phases],
            **_status_out(phases, now),
            "reviewed_by": version.reviewed_by,
            "reviewed_at": version.reviewed_at,
            "review_note": version.review_note,
        }

    shown = published or pending
    preview = None
    if shown is not None:
        withheld = set(pending.changed_topics) if published and pending else set()
        preview = _preview(challenge, shown, timelines[shown.id], withheld, now)
    return {
        "id": challenge.id,
        "title": challenge.title,
        "organiser": challenge.organiser,
        "organiser_updates": challenge.organiser_updates,
        "url": challenge.canonical_url,
        "feed_url": challenge.feed_url,
        "links": sorted(links),
        "state": challenge.state,
        "last_checked_at": challenge.last_checked_at,
        "last_check_result": challenge.last_check_result,
        "last_error": challenge.last_error,
        "created_by": challenge.created_by,
        "created_at": challenge.created_at,
        "published": version_out(published),
        "pending": version_out(pending),
        "versions": [
            {
                "id": version.id,
                "fetched_at": version.fetched_at,
                "content_hash": version.content_hash[:12],
                "review_state": version.review_state,
                "is_published": version.is_published,
                "reviewed_by": version.reviewed_by,
                "changed_topics": version.changed_topics,
            }
            for version in versions
        ],
        "bot_preview": preview,
        "bot_preview_is_draft": published is None and pending is not None,
    }


@router.post("/{challenge_id}/refresh")
async def refresh_now(challenge_id: int, actor: Actor, request: Request) -> Any:
    client = _client(request)
    async with db_manager.session_factory() as session:
        if await session.get(Challenge, challenge_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Challenge not found")
    return await background.run(
        "admin", lambda: _refresh(client, challenge_id, actor), key=("refresh", challenge_id)
    )


async def _refresh(client: AsyncAnthropic, challenge_id: int, actor: str) -> dict:
    try:
        async with new_http_client() as http_client:
            outcome = await pipeline.refresh(
                db_manager.session_factory, http_client, client, challenge_id
            )
    except ExtractionDeclinedError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The page could not be read") from None
    if outcome["result"] == "busy":
        raise HTTPException(status.HTTP_409_CONFLICT, "A refresh is already running")
    async with db_manager.session_factory() as session, session.begin():
        ops.record_action(session, actor, "challenge_refreshed", str(challenge_id), outcome)
    return outcome


class ReviewIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


@router.post("/{challenge_id}/versions/{version_id}/{decision}")
async def review_version(
    challenge_id: int,
    version_id: int,
    decision: Literal["approve", "reject"],
    actor: Actor,
    body: ReviewIn | None = None,
) -> dict:
    note = body.note if body else None
    async with db_manager.session_factory() as session, session.begin():
        try:
            if decision == "approve":
                await pipeline.approve(session, challenge_id, version_id, actor, note)
            else:
                await pipeline.reject(session, challenge_id, version_id, actor, note)
        except pipeline.ChallengeError as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
        ops.record_action(
            session,
            actor,
            f"challenge_version_{decision}d",
            str(challenge_id),
            {"version_id": version_id, "note": note},
        )
    return {"challenge_id": challenge_id, "version_id": version_id, "decision": decision}


class StateIn(BaseModel):
    state: Literal["live", "paused", "archived"]


@router.put("/{challenge_id}/state")
async def put_state(challenge_id: int, body: StateIn, actor: Actor) -> dict:
    async with db_manager.session_factory() as session, session.begin():
        try:
            await pipeline.set_state(session, challenge_id, ChallengeState(body.state))
        except pipeline.ChallengeError as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
        ops.record_action(session, actor, f"challenge_{body.state}", str(challenge_id))
    return {"challenge_id": challenge_id, "state": body.state}


class UpdatesIn(BaseModel):
    updates: str = Field(max_length=2000)  # empty removes them


@router.put("/{challenge_id}/updates")
async def put_updates(challenge_id: int, body: UpdatesIn, actor: Actor) -> dict:
    """Organiser updates the bot reads alongside the page (round dates, stipend, corrections)."""
    updates = body.updates.strip() or None
    async with db_manager.session_factory() as session, session.begin():
        challenge = await session.get(Challenge, challenge_id)
        if challenge is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Challenge not found")
        challenge.organiser_updates = updates
        ops.record_action(
            session, actor, "challenge_updates_set", str(challenge_id), {"updates": updates}
        )
    return {"challenge_id": challenge_id, "organiser_updates": updates}

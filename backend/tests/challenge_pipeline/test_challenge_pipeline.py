"""Tests for adding, refreshing, reviewing and retiring challenges, on a throwaway database."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

from challenge_pipeline import pipeline
from core.orm import (
    Challenge,
    ChallengeReviewState,
    ChallengeState,
    ChallengeUrl,
    ChallengeVersion,
)
from services.challenges import load_live_challenges, render_challenge
from tests.challenge_pipeline.conftest import LP_URL, OLD_URL

ACTOR = "ops@hackerearth.com"


async def _count(session_factory, model) -> int:
    async with session_factory() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def _submit(session_factory, http_client, claude, url=LP_URL):
    return await pipeline.submit_url(session_factory, http_client, claude, url, ACTOR)


async def _approve_latest(session_factory, challenge_id):
    async with session_factory() as session, session.begin():
        version_id = await session.scalar(
            select(ChallengeVersion.id).where(
                ChallengeVersion.challenge_id == challenge_id,
                ChallengeVersion.review_state == ChallengeReviewState.PENDING_REVIEW,
            )
        )
        await pipeline.approve(session, challenge_id, version_id, ACTOR, None)


async def test_one_event_is_stored_once_whichever_link_is_given(
    session_factory, http_client, claude, site
):
    site.feed = {"response": []}  # so the old link is only known through its redirect

    created = await _submit(session_factory, http_client, claude, LP_URL)
    via_redirect = await _submit(session_factory, http_client, claude, OLD_URL)
    again = await _submit(session_factory, http_client, claude, OLD_URL.rstrip("/"))
    with_slash = await _submit(session_factory, http_client, claude, LP_URL + "/")

    assert [created.outcome, via_redirect.outcome, again.outcome, with_slash.outcome] == [
        "created",
        "alias_added",
        "already_tracked",
        "already_tracked",
    ]
    assert {created.challenge_id, via_redirect.challenge_id, again.challenge_id} == {
        created.challenge_id
    }
    assert await _count(session_factory, Challenge) == 1
    assert await _count(session_factory, ChallengeVersion) == 1
    assert await _count(session_factory, ChallengeUrl) == 2
    assert claude.calls == 1  # the page was read by the model once


async def test_a_new_event_starts_as_a_draft_waiting_for_review(
    session_factory, http_client, claude
):
    outcome = await _submit(session_factory, http_client, claude)

    async with session_factory() as session:
        challenge = await session.get(Challenge, outcome.challenge_id)
        version = await session.scalar(select(ChallengeVersion))
    assert challenge.state == ChallengeState.DRAFT
    assert challenge.canonical_url == LP_URL
    assert challenge.feed_url == OLD_URL.rstrip("/")
    assert version.review_state == ChallengeReviewState.PENDING_REVIEW
    assert not version.is_published
    assert [issue["code"] for issue in version.validation["issues"]] == ["feed_end_mismatch"]
    async with session_factory() as session:
        assert await load_live_challenges(session) == []  # the bot sees nothing yet


async def test_approving_puts_the_event_in_front_of_the_bot(session_factory, http_client, claude):
    outcome = await _submit(session_factory, http_client, claude)

    await _approve_latest(session_factory, outcome.challenge_id)

    async with session_factory() as session:
        [live] = await load_live_challenges(session)
    assert live.title == "ContextCon"
    assert [phase.name for phase in live.phases][1] == "Submissions due"
    assert LP_URL in live.urls


async def test_an_unchanged_page_adds_nothing(session_factory, http_client, claude):
    outcome = await _submit(session_factory, http_client, claude)

    result = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert result == {"result": "unchanged"}
    assert await _count(session_factory, ChallengeVersion) == 1
    assert claude.calls == 1


async def test_a_wording_change_goes_live_on_its_own(session_factory, http_client, claude, site):
    site.feed = {"response": []}
    outcome = await _submit(session_factory, http_client, claude)
    await _approve_latest(session_factory, outcome.challenge_id)
    site.page_text += "\nNew sponsor video added."

    result = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert result["result"] == "changed"
    assert result["published"] is True
    assert result["changed_topics"] == []
    async with session_factory() as session:
        published = await session.scalar(
            select(ChallengeVersion).where(ChallengeVersion.is_published)
        )
    assert published.id == result["version_id"]
    assert published.reviewed_by == pipeline.AUTO_REVIEWER


async def test_a_moved_deadline_waits_for_review_and_the_bot_withholds_dates(
    session_factory, http_client, claude, site
):
    site.feed = {"response": []}
    outcome = await _submit(session_factory, http_client, claude)
    await _approve_latest(session_factory, outcome.challenge_id)
    site.page_text = site.page_text.replace("Jan 17, 2027", "Jan 20, 2027")
    claude.extraction["phases"][1].update(quote="Jan 20, 2027", start_date="2027-01-20")

    result = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert result["published"] is False
    assert "timeline" in result["changed_topics"]
    async with session_factory() as session:
        [live] = await load_live_challenges(session)
    assert live.withheld_topics == {"timeline"}
    rendered = render_challenge(live, datetime(2027, 1, 10, tzinfo=UTC), None)
    assert "Do not give any date" in rendered
    assert "Jan 17" not in rendered and "17 Jan" not in rendered


async def test_a_page_back_to_the_published_text_cancels_the_pending_change(
    session_factory, http_client, claude, site
):
    site.feed = {"response": []}
    outcome = await _submit(session_factory, http_client, claude)
    await _approve_latest(session_factory, outcome.challenge_id)
    original = site.page_text
    site.page_text = original.replace("Jan 17, 2027", "Jan 20, 2027")
    claude.extraction["phases"][1].update(quote="Jan 20, 2027", start_date="2027-01-20")
    await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)
    site.page_text = original

    result = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert result == {"result": "unchanged", "reverted_to_published": True}
    async with session_factory() as session:
        states = set(await session.scalars(select(ChallengeVersion.review_state)))
        [live] = await load_live_challenges(session)
    assert ChallengeReviewState.PENDING_REVIEW not in states
    assert live.withheld_topics == set()


async def test_failed_fetches_keep_the_published_version_and_alert_on_the_second(
    session_factory, http_client, claude, site, monkeypatch
):
    alerts = []

    async def record_alert(text):
        alerts.append(text)

    monkeypatch.setattr(pipeline, "send_alert", record_alert)
    outcome = await _submit(session_factory, http_client, claude)
    await _approve_latest(session_factory, outcome.challenge_id)
    site.status = 503

    first = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)
    second = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert first["result"] == second["result"] == "failed"
    assert len(alerts) == 1 and "twice in a row" in alerts[0]
    async with session_factory() as session:
        assert len(await load_live_challenges(session)) == 1


async def test_a_refresh_already_running_is_not_started_twice(session_factory, http_client, claude):
    outcome = await _submit(session_factory, http_client, claude)
    async with session_factory() as session, session.begin():
        await session.execute(update(Challenge).values(refresh_started_at=datetime.now(UTC)))

    result = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert result == {"result": "busy"}


async def test_an_event_cannot_go_live_before_a_version_is_approved(
    session_factory, http_client, claude
):
    outcome = await _submit(session_factory, http_client, claude)

    async with session_factory() as session, session.begin():
        with pytest.raises(pipeline.ChallengeError, match="Approve a version"):
            await pipeline.set_state(session, outcome.challenge_id, ChallengeState.LIVE)


def test_refresh_is_hourly_within_48_hours_of_a_date():
    now = datetime(2027, 1, 16, 12, tzinfo=UTC)
    near = [SimpleNamespace(starts_at=now + timedelta(hours=30), ends_at=None)]
    far = [SimpleNamespace(starts_at=now + timedelta(days=5), ends_at=None)]

    assert pipeline.refresh_interval(near, now) == timedelta(hours=1)
    assert pipeline.refresh_interval(far, now) == timedelta(hours=6)


async def test_the_schedule_archives_events_two_weeks_after_their_last_date(
    session_factory, http_client, claude
):
    outcome = await _submit(session_factory, http_client, claude)
    await _approve_latest(session_factory, outcome.challenge_id)

    # Winners are announced in February 2027, so the last date ends on 1 March.
    stats = await pipeline.run_scheduled(
        session_factory, http_client, claude, now=datetime(2027, 3, 20, tzinfo=UTC)
    )

    assert stats["archived"] == 1
    async with session_factory() as session:
        challenge = await session.get(Challenge, outcome.challenge_id)
    assert challenge.state == ChallengeState.ARCHIVED


async def test_the_feed_list_marks_events_already_tracked(session_factory, http_client, claude):
    outcome = await _submit(session_factory, http_client, claude)
    pipeline.forget_feed_cache()

    [event] = await pipeline.untracked_feed_events(session_factory, http_client)

    assert event["challenge_id"] == outcome.challenge_id
    assert event["final_url"] == LP_URL


async def test_the_daily_sync_adds_and_publishes_new_events_once(
    session_factory, http_client, claude, site
):
    site.feed = {"response": [{**site.feed["response"][0], "end_utc_tz": None}]}  # no mismatch

    first = await pipeline.sync_feed(session_factory, http_client, claude)
    second = await pipeline.sync_feed(session_factory, http_client, claude)

    assert first == {"added": 1, "published": 1}
    assert second == {"added": 0, "published": 0}
    async with session_factory() as session:
        assert [live.title for live in await load_live_challenges(session)] == ["ContextCon"]


async def test_the_daily_sync_leaves_a_blocked_event_as_a_draft(
    session_factory, http_client, claude
):
    stats = await pipeline.sync_feed(session_factory, http_client, claude)  # feed_end_mismatch

    assert stats == {"added": 1, "published": 0}
    async with session_factory() as session:
        assert await load_live_challenges(session) == []


async def test_another_websites_changes_always_wait_for_review(
    session_factory, http_client, claude, site, monkeypatch
):
    site.feed = {"response": []}
    outcome = await _submit(session_factory, http_client, claude)
    await _approve_latest(session_factory, outcome.challenge_id)
    site.page_text += " A small wording change."
    # Treat the fake page as another website's, keeping the same transport.
    monkeypatch.setattr(pipeline, "is_hackerearth", lambda url: False)
    fetch = pipeline.fetch_page

    async def as_hackerearth(client, url, any_host=False):
        return await fetch(client, url)

    monkeypatch.setattr(pipeline, "fetch_page", as_hackerearth)

    result = await pipeline.refresh(session_factory, http_client, claude, outcome.challenge_id)

    assert result["result"] == "changed"
    assert result["published"] is False

"""Review queue, verdicts, conversation detail and the overview numbers."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from core.auth import Caller
from core.orm import (
    AdminAction,
    Channel,
    Conversation,
    Feedback,
    Message,
    Persona,
    ReviewVerdict,
    Turn,
)
from services import ops, review
from services.insights import build_overview

_CUSTOMER = Caller("b" * 64, Persona.RECRUITER, Channel.PLATFORM, "acme")
_CANDIDATE = Caller("c" * 64, Persona.COMMUNITY, Channel.COMMUNITY_PAGE, None)
_SINCE = datetime.now(UTC) - timedelta(days=1)


async def _turn(session, caller, outcome, *, flags=(), ago_minutes=0, conversation=None):
    if conversation is None:
        conversation = Conversation(
            persona=caller.persona,
            channel=caller.channel,
            tenant_id=caller.tenant_id,
            user_hash=caller.user_hash,
            prompt_version="test",
        )
        session.add(conversation)
        await session.flush()
    turn = Turn(
        conversation_id=conversation.id,
        user_hash=caller.user_hash,
        status="completed",
        persona=caller.persona,
        tenant_id=caller.tenant_id,
        topic="invites",
        outcome=outcome,
        flags=list(flags),
        first_text_ms=3000,
        cost_usd=Decimal("0.02"),
        created_at=datetime.now(UTC) - timedelta(minutes=ago_minutes),
    )
    session.add(turn)
    await session.flush()
    return conversation, turn


@pytest.fixture
async def empty(session_factory):
    async with session_factory() as session, session.begin():
        await session.execute(delete(Conversation))  # cascades to turns, feedback, messages
    return session_factory


async def test_queue_lists_only_replies_with_a_reason_and_hides_reviewed_ones(empty):
    async with empty() as session, session.begin():
        await _turn(session, _CUSTOMER, "answered_cited")  # fine: not in the queue
        _, withheld = await _turn(session, _CUSTOMER, "withheld", flags=["ungrounded"])
        conversation, rated = await _turn(session, _CANDIDATE, "answered_cited")
        session.add(
            Feedback(conversation_id=conversation.id, turn_id=rated.id, kind="answer", rating=-1)
        )
        await session.flush()

        queue = await review.review_queue(session, since=_SINCE)
        assert {item["turn_id"] for item in queue["items"]} == {withheld.id, rated.id}
        by_id = {item["turn_id"]: item for item in queue["items"]}
        assert by_id[withheld.id]["reasons"] == ["withheld", "ungrounded"]
        assert by_id[rated.id]["reasons"] == ["thumbs_down"]
        assert by_id[rated.id]["has_transcript"] is False
        assert queue["open_counts"]["withheld"] == 1 and queue["open_counts"]["blocked"] == 0

        only_thumbs = await review.review_queue(session, since=_SINCE, reason="thumbs_down")
        assert [item["turn_id"] for item in only_thumbs["items"]] == [rated.id]

        assert await review.record_review(
            session, withheld.id, ReviewVerdict.KB_GAP, "add the default", "ops@example.com"
        )
        assert await review.record_review(
            session, withheld.id, ReviewVerdict.OK, None, "lead@example.com"
        )  # again: replaces
        await session.flush()
        open_now = await review.review_queue(session, since=_SINCE)
        assert [item["turn_id"] for item in open_now["items"]] == [rated.id]
        reviewed = await review.review_queue(session, since=_SINCE, state="reviewed")
        assert reviewed["items"][0]["review"]["verdict"] == "ok"
        assert reviewed["items"][0]["review"]["reviewer_email"] == "lead@example.com"
        assert open_now["open_counts"]["withheld"] == 0

        assert await review.clear_review(session, withheld.id)
        assert not await review.clear_review(session, withheld.id)


async def test_queue_pages_newest_first_without_gaps_or_repeats(empty):
    async with empty() as session, session.begin():
        turns = [
            (await _turn(session, _CUSTOMER, "not_covered", ago_minutes=minutes))[1].id
            for minutes in range(5)
        ]
        seen, cursor = [], None
        while True:
            page = await review.review_queue(session, since=_SINCE, cursor=cursor, limit=2)
            seen += [item["turn_id"] for item in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
    assert seen == turns  # created newest first (0 minutes ago first)
    with pytest.raises(review.InvalidCursorError):
        review.decode_cursor("not-a-cursor")


async def test_conversation_detail_and_unknown_reply(empty):
    async with empty() as session, session.begin():
        conversation, turn = await _turn(session, _CUSTOMER, "answered_cited")
        session.add(Message(conversation_id=conversation.id, role="user", text_redacted="hi"))
        await session.flush()
        detail = await review.conversation_detail(session, conversation.id)
        assert [m["text"] for m in detail["messages"]] == ["hi"]
        assert detail["turns"][0]["id"] == turn.id and detail["turns"][0]["review"] is None
        assert await review.conversation_detail(session, turn.id) is None  # not a conversation
        assert not await review.record_review(
            session, conversation.id, ReviewVerdict.OK, None, "ops@example.com"
        )


async def test_overview_counts_the_period_and_compares_with_the_one_before(empty):
    async with empty() as session, session.begin():
        conversation, _ = await _turn(session, _CUSTOMER, "answered_cited")
        await _turn(session, _CUSTOMER, "error", conversation=conversation)
        await _turn(session, _CANDIDATE, "answered_cited", ago_minutes=60 * 24 * 10)  # earlier
        session.add(Feedback(conversation_id=conversation.id, kind="resolved", rating=1))
        await session.flush()

        report = await build_overview(session, days=7)
    current = report["current"]
    assert current["turns"] == 2 and current["conversations"] == 2  # the older one started now
    assert current["answered_pct"] == 50.0 and current["failed_pct"] == 50.0
    assert current["resolved"] == 1 and current["resolved_pct"] == 100.0
    assert current["response_pct"] == 50.0
    assert current["cost_per_resolved_usd"] == 0.04
    assert report["previous"]["turns"] == 1 and report["previous"]["resolved_pct"] is None
    assert report["now"]["running_turns"] == 0


async def test_overview_groups_every_conversation_by_how_it_ended(empty):
    async def chat(session, user, *turns, rating=None, ticket=None):
        """turns: (outcome, minutes ago, topic, flags)"""
        caller = Caller(user * 64, Persona.COMMUNITY, Channel.COMMUNITY_PAGE, None)
        conversation = None
        for outcome, ago, topic, flags in turns:
            conversation, turn = await _turn(
                session, caller, outcome, flags=flags, ago_minutes=ago, conversation=conversation
            )
            turn.topic = topic
        conversation.handoff_ticket_id = ticket
        if rating:
            session.add(Feedback(conversation_id=conversation.id, kind="resolved", rating=rating))
        await session.flush()

    day = 60 * 24
    cited, thanks = ("answered_cited", 9, "invites", ()), ("answered_cited", 1, "greeting_meta", ())
    async with empty() as session, session.begin():
        await chat(session, "1", ("not_covered", 9, "invites", ()), rating=1)  # their answer wins
        await chat(session, "2", cited, rating=-1, ticket="T1")
        await chat(session, "3", cited, ticket="T2")
        await chat(session, "4", ("not_covered", 9, "invites", ()), thanks)  # "thanks" is skipped
        await chat(session, "5", ("answered_cited", 9, "invites", ("ungrounded",)))
        # Same topic again within 7 days: the earlier chat didn't settle it, the later one may have.
        await chat(session, "6", ("answered_cited", 3 * day, "invites", ()))
        await chat(session, "6", cited)
        # Another topic, "other", or more than 7 days later says nothing about the first chat.
        await chat(session, "7", ("answered_cited", 3 * day, "proctoring", ()))
        await chat(session, "7", cited)
        await chat(session, "8", ("answered_cited", 3 * day, "other", ()))
        await chat(session, "8", ("answered_cited", 9, "other", ()))
        await chat(session, "9", ("answered_cited", 8 * day, "invites", ()))
        await chat(session, "9", cited)
        await chat(session, "a", thanks)
        await chat(session, "d", ("blocked", 9, "invites", ()))
        report = await build_overview(session, days=30)
    assert report["endings"] == {
        "solved": 1,
        "not_solved": 1,
        "handed_to_support": 1,
        "silent_problem": 3,
        "silent_no_problem": 7,
        "no_question": 2,
    }
    assert report["current"]["resolved_pct"] == 50.0  # yes and no only


async def test_audit_rows_page_newest_first(session_factory):
    async with session_factory() as session, session.begin():
        await session.execute(delete(AdminAction))
        for action in ("a", "b", "c"):
            ops.record_action(session, "ops@example.com", action, details={"n": 1})
        await session.flush()
        first = await ops.list_actions(session, limit=2)
        rest = await ops.list_actions(session, before_id=first[-1].id, limit=2)
        stored = await session.scalar(select(AdminAction.details).limit(1))
    assert [r.action for r in first + rest] == ["c", "b", "a"]
    assert stored == {"n": 1}

"""Review queue, verdicts, conversation detail and the overview numbers."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from core.auth import Caller
from core.orm import (
    AdminAction,
    Conversation,
    Feedback,
    LlmCall,
    Message,
    ReviewVerdict,
    Turn,
    TurnStatus,
)
from services import ops, review
from services.insights import build_overview, cached_overview, model_spend

_CALLER = Caller("b" * 64)
_CANDIDATE = Caller("c" * 64)
_SINCE = datetime.now(UTC) - timedelta(days=1)


async def _turn(session, caller, outcome, *, flags=(), ago_minutes=0, conversation=None):
    if conversation is None:
        conversation = Conversation(
            user_hash=caller.user_hash,
            prompt_version="test",
        )
        session.add(conversation)
        await session.flush()
    turn = Turn(
        conversation_id=conversation.id,
        user_hash=caller.user_hash,
        status="completed",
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
        await _turn(session, _CALLER, "answered_cited")  # fine: not in the queue
        _, withheld = await _turn(session, _CALLER, "withheld", flags=["ungrounded"])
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
            (await _turn(session, _CALLER, "not_covered", ago_minutes=minutes))[1].id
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
        conversation, turn = await _turn(session, _CALLER, "answered_cited")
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
        conversation, _ = await _turn(session, _CALLER, "answered_cited")
        await _turn(session, _CALLER, "error", conversation=conversation)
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


async def test_a_record_left_running_is_not_a_reply_in_progress(empty):
    async with empty() as session, session.begin():
        _, turn = await _turn(session, _CALLER, "answered_cited", ago_minutes=16)
        turn.status = TurnStatus.RUNNING
        await session.flush()

        report = await build_overview(session, days=7)
    assert report["now"]["running_turns"] == 0


async def test_every_call_has_one_use_and_both_pages_report_the_same_spend(empty):
    async with empty() as session, session.begin():
        _, turn = await _turn(session, _CALLER, "answered_cited")
        calls = (
            (turn.id, "agent", "chat", "small"),
            (turn.id, "agent", "chat", "large"),
            (None, "judge", "question-analysis-1", "large"),
            (None, "enrichment", "event-page", "large"),
            (None, "enrichment", "help-article", "large"),
        )
        for turn_id, purpose, version, model in calls:
            session.add(
                LlmCall(
                    turn_id=turn_id,
                    purpose=purpose,
                    model=model,
                    prompt_version=version,
                    input_tokens=1,
                    output_tokens=1,
                    cost_usd=Decimal("0.01"),
                    latency_ms=1,
                )
            )
        await session.flush()

        overview = await cached_overview(session, days=7)
        page = await model_spend(session, days=7)
    assert overview["spend"]["total_usd"] == page["total_usd"] == pytest.approx(0.05)
    by_use = {row["use"]: 0 for row in page["rows"]}
    for row in page["rows"]:
        by_use[row["use"]] += row["cost_usd"]
    assert by_use == pytest.approx(
        {"replies": 0.02, "analysis": 0.01, "event_pages": 0.01, "help_articles": 0.01}
    )
    assert page["replies"] == 1 and page["reply_usd"] == pytest.approx(0.02)


async def test_overview_groups_every_conversation_by_how_it_ended(empty):
    async def chat(session, user, *turns, rating=None, ticket=None):
        """turns: (outcome, minutes ago, topic, flags)"""
        caller = Caller(user * 64)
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
        await chat(session, "2", cited, rating=-1, ticket="T1")  # a ticket beats their "no"
        await chat(session, "b", cited, rating=-1)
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
        "handed_to_support": 2,
        "silent_problem": 3,
        "silent_no_problem": 7,
        "no_question": 2,
    }
    assert report["current"]["resolved_pct"] == 75.0  # one yes, two tickets, one no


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

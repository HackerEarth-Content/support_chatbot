"""Feedback is the user's own: latest answer wins, candidates' comments are never stored."""

from sqlalchemy import delete, select

from core.auth import Caller
from core.orm import Channel, Conversation, ConversationOutcome, Feedback, Persona, Turn
from services import feedback

_CUSTOMER = Caller("b" * 64, Persona.RECRUITER, Channel.PLATFORM, "acme")
_CANDIDATE = Caller("c" * 64, Persona.COMMUNITY, Channel.COMMUNITY_PAGE, None)


async def _conversation_with_turn(session, caller, outcome=None):
    conversation = Conversation(
        persona=caller.persona,
        channel=caller.channel,
        tenant_id=caller.tenant_id,
        user_hash=caller.user_hash,
        prompt_version="test",
        outcome=outcome,
    )
    session.add(conversation)
    await session.flush()
    turn = Turn(conversation_id=conversation.id, user_hash=caller.user_hash, status="completed")
    session.add(turn)
    await session.flush()
    return conversation, turn


async def test_rating_again_replaces_and_candidate_comments_are_dropped(session_factory):
    async with session_factory() as session, session.begin():
        conversation, turn = await _conversation_with_turn(session, _CANDIDATE)
        await feedback.rate_answer(session, _CANDIDATE, conversation.id, turn.id, True, "hi")
        await feedback.rate_answer(session, _CANDIDATE, conversation.id, turn.id, False, "x")
        rows = (
            await session.scalars(
                select(Feedback).where(Feedback.conversation_id == conversation.id)
            )
        ).all()
    assert [(row.rating, row.comment_redacted, row.kind) for row in rows] == [(-1, None, "answer")]


async def test_customer_comment_is_redacted(session_factory):
    async with session_factory() as session, session.begin():
        conversation, turn = await _conversation_with_turn(session, _CUSTOMER)
        await feedback.rate_answer(
            session, _CUSTOMER, conversation.id, turn.id, False, "mail me at priya@example.com"
        )
        row = await session.scalar(
            select(Feedback).where(Feedback.conversation_id == conversation.id)
        )
    assert "priya@example.com" not in row.comment_redacted


async def test_resolution_sets_the_outcome_but_never_overrides_escalated(session_factory):
    async with session_factory() as session, session.begin():
        open_conversation, _ = await _conversation_with_turn(session, _CUSTOMER)
        escalated, _ = await _conversation_with_turn(
            session, _CUSTOMER, ConversationOutcome.ESCALATED
        )
        first = await feedback.record_resolution(session, open_conversation.id, resolved=False)
        second = await feedback.record_resolution(session, open_conversation.id, resolved=True)
        await feedback.record_resolution(session, escalated.id, resolved=True)
        await session.refresh(open_conversation)
        await session.refresh(escalated)
        ratings = (
            await session.scalars(
                select(Feedback.rating).where(
                    Feedback.conversation_id.in_([open_conversation.id, escalated.id])
                )
            )
        ).all()
    assert open_conversation.outcome == "unresolved"
    assert escalated.outcome == "escalated"
    assert (first, second) == (True, False)  # one review per conversation
    assert open_conversation.ended_at is not None  # and the review closes the chat
    assert sorted(ratings) == [-1, 1]  # one row per conversation, the first answer kept


async def test_insights_report_topics_outcomes_and_resolved_rate(session_factory):
    from services.insights import QUERIES, build_insights

    async with session_factory() as session, session.begin():
        await session.execute(delete(Turn))  # only this test's turns (rolled back afterwards)
        conversation, turn = await _conversation_with_turn(session, _CANDIDATE)
        turn.topic, turn.outcome, turn.persona = "invites", "answered_cited", "community"
        turn.cited_article_ids = ["11"]
        _, other = await _conversation_with_turn(session, _CUSTOMER)
        other.topic, other.outcome, other.persona = "invites", "not_covered", "recruiter"
        other.tenant_id, other.cost_usd = "acme", 0.02
        await feedback.record_resolution(session, conversation.id, resolved=True)
        await feedback.rate_answer(session, _CANDIDATE, conversation.id, turn.id, False, None)
        report = await build_insights(session, days=7)

    assert set(QUERIES) <= set(report)
    assert report["most_asked_topics"][0] == {
        "topic": "invites",
        "turns": 2,
        "candidate_turns": 1,
        "customer_turns": 1,
        "share_pct": 100.0,
    }
    outcomes = report["outcomes_by_topic"][0]
    assert (outcomes["answered_pct"], outcomes["not_covered"]) == (50.0, 1)
    resolved = report["resolved_by_topic"][0]
    assert (resolved["conversations"], resolved["resolved"], resolved["resolved_pct"]) == (
        2,
        1,
        100.0,
    )
    assert resolved["response_pct"] == 50.0  # always shown next to the resolved rate
    article = report["most_cited_articles"][0]
    assert (article["article_id"], article["times_cited"], article["thumbs_down"]) == ("11", 1, 1)
    assert report["documentation_gaps"][0]["not_covered"] == 1
    (today,) = report["daily_health"]
    assert today["turns"] == 2 and today["failed_pct"] == 0.0
    assert report["usage_by_company"] == [
        {
            "tenant_id": "acme",
            "conversations": 1,
            "turns": 1,
            "cost_usd": 0.02,
            "not_covered_pct": 100.0,
        }
    ]

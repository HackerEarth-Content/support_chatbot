"""Issues open for risky conversations and for problems many users hit, alert once, and close."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select

from core.config import settings
from core.orm import Conversation, Feedback, Issue, Turn
from services import issues

_DAY = 24 * 60


@pytest.fixture
async def empty(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "ISSUE_MIN_USERS", 3)
    monkeypatch.setattr(settings, "ISSUE_SPIKE_MULTIPLIER", 3.0)
    async with session_factory() as session, session.begin():
        await session.execute(delete(Issue))
        await session.execute(delete(Conversation))
    return session_factory


async def _turn(
    factory, user, outcome="answered_cited", *, topic="invites", flags=(), ago=10, rating=None
):
    """One conversation with one reply, `ago` minutes ago."""
    user_hash = f"a{user:063x}"  # zero-padded ids are test traffic, which opens no issue
    async with factory() as session, session.begin():
        conversation = Conversation(user_hash=user_hash, prompt_version="t")
        session.add(conversation)
        await session.flush()
        turn = Turn(
            conversation_id=conversation.id,
            user_hash=user_hash,
            status="completed",
            topic=topic,
            outcome=outcome,
            flags=list(flags),
            created_at=datetime.now(UTC) - timedelta(minutes=ago),
        )
        session.add(turn)
        await session.flush()
        if rating:
            session.add(
                Feedback(
                    conversation_id=conversation.id, turn_id=turn.id, kind="answer", rating=rating
                )
            )
    return conversation.id


async def _open(factory):
    await issues.scan(factory)
    async with factory() as session:
        return await issues.open_issues(session)


def _keys(found):
    return {(i["reason"], i["topic"]) for i in found}


async def test_risky_conversations_open_an_issue_each_but_handled_replies_do_not(empty):
    crisis = await _turn(empty, 1, "blocked", flags=["guard:self_harm", "blocked"])
    billing = await _turn(
        empty, 2, topic="billing_plans", flags=["high_risk", "grounded"], rating=-1
    )
    await _turn(empty, 3, rating=-1)  # an ordinary "no"
    await _turn(empty, 4, "withheld", flags=["high_risk", "answer_withheld"])
    await _turn(empty, 5, "blocked", flags=["guard:prompt_injection", "blocked"], topic="other")

    found = await _open(empty)

    assert {(i["reason"], i["conversation_id"]) for i in found} == {
        ("self_harm", crisis),
        ("high_stakes", billing),
    }
    assert len(await _open(empty)) == 2  # scanning again opens nothing new


async def test_many_users_with_one_problem_open_one_issue(empty):
    for user in range(3):
        await _turn(empty, user, "not_covered")
    for _ in range(5):
        await _turn(empty, 9, "not_covered", topic="proctoring")  # one user asking repeatedly
    for user, topic in enumerate(("invites", "proctoring", None), start=20):
        await _turn(empty, user, "error", topic=topic)  # an outage spans topics
    for user in range(30, 34):
        await _turn(empty, user, "answered_uncited", topic="greeting_meta")  # hello needs no source

    found = await _open(empty)

    assert _keys(found) == {("not_covered", "invites"), ("failed", None)}
    gap = next(i for i in found if i["reason"] == "not_covered")
    assert (gap["users"], gap["replies"], len(gap["examples"])) == (3, 3, 3)


async def test_rule_handoffs_and_answered_complaints_are_not_gaps_in_the_bot(empty):
    for user in range(3):
        await _turn(empty, user, "not_covered", flags=["handoff:asked_for_human"])
    for user in range(10, 13):  # answered, then disliked: not "no answer"
        await _turn(empty, user, rating=-1, topic="proctoring")

    assert await _open(empty) == []


async def test_usual_volume_is_quiet_and_a_surge_is_not(empty):
    user = 0
    for day in range(2, 9):  # a normal week: 2 users a day on invites
        for _ in range(2):
            user += 1
            await _turn(empty, user, "not_covered", ago=day * _DAY - 60)
    for _ in range(4):  # today 4 on invites: under 3x the usual 2
        user += 1
        await _turn(empty, user, "not_covered")
    assert await _open(empty) == []

    for _ in range(3):  # a topic nobody asked about last week
        user += 1
        await _turn(empty, user, topic="contests_events")
    assert _keys(await _open(empty)) == {("surge", "contests_events")}


async def test_a_closed_issue_only_reopens_for_newer_replies(empty):
    crisis = {"flags": ["guard:self_harm"]}
    for user in range(3):
        await _turn(empty, user, "not_covered")
    await _turn(empty, 8, "blocked", **crisis)
    found = await _open(empty)
    async with empty() as session, session.begin():
        for issue in found:
            assert await issues.close_issue(session, issue["id"], "ops@example.com")
        assert await issues.close_issue(session, found[0]["id"], "ops@example.com") is None
        # Every test statement shares one transaction, so now() stands still: date the close back.
        for issue in await session.scalars(select(Issue)):
            issue.closed_at = datetime.now(UTC) - timedelta(minutes=5)
    assert await _open(empty) == []

    for user in range(10, 13):
        await _turn(empty, user, "not_covered", ago=1)
    assert _keys(await _open(empty)) == {("not_covered", "invites")}


async def test_quiet_issues_close_themselves_but_risky_ones_wait_for_a_person(empty):
    conversation = await _turn(empty, 1, ago=10 * _DAY)
    old = datetime.now(UTC) - timedelta(days=issues.QUIET_DAYS, hours=1)
    common = {"users": 1, "replies": 1, "last_seen_at": old}
    async with empty() as session, session.begin():
        session.add(Issue(key="failed:all", reason="failed", **common))
        session.add(Issue(key="x", reason="self_harm", conversation_id=conversation, **common))
    assert _keys(await _open(empty)) == {("self_harm", None)}


async def test_each_issue_alerts_once_and_a_failed_send_is_retried(empty):
    await _turn(empty, 1, "blocked", flags=["guard:self_harm"])
    await _turn(empty, 2, "blocked", flags=["canary_leak"])  # alerted as a security event
    await issues.scan(empty)

    async def down(text):
        raise RuntimeError("webhook down")

    sent = []

    async def outbox(text):
        sent.append(text)

    with pytest.raises(RuntimeError):
        await issues.alert_new_issues(empty, down)
    assert await issues.alert_new_issues(empty, outbox) == 1
    assert await issues.alert_new_issues(empty, outbox) == 0
    assert len(sent) == 1 and "self-harm" in sent[0]

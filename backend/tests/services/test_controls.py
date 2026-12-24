"""Feature switches, the audit drill-down, support repeats and the article suggestion's input."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete

from core.config import settings
from core.orm import AdminAction, Conversation, Handoff, Issue, Message
from services import insights, issues, ops, runtime_settings


@pytest.fixture(autouse=True)
def unread_settings():
    runtime_settings.forget()
    yield
    runtime_settings._overrides = {}
    runtime_settings.forget()


async def test_a_switch_is_on_until_someone_turns_it_off(session_factory):
    async with session_factory() as session, session.begin():
        await runtime_settings.refresh(session)
        assert runtime_settings.enabled("HANDOFF_ENABLED")
        await runtime_settings.set_switch(session, "HANDOFF_ENABLED", False, "a@example.com")
        runtime_settings.forget()
        await runtime_settings.refresh(session)
        assert not runtime_settings.enabled("HANDOFF_ENABLED")
        with pytest.raises(KeyError):
            await runtime_settings.set_switch(session, "AGENT_MODEL", False, "a@example.com")


async def test_audit_counts_group_by_day_and_a_day_lists_its_entries(session_factory):
    async with session_factory() as session, session.begin():
        await session.execute(delete(AdminAction))
        for _ in range(2):
            ops.record_action(session, "a@example.com", "mode_set", "off")
    async with session_factory() as session:
        [row] = await ops.action_counts(session)
        today = row["day"]
        assert (row["action"], row["count"]) == ("mode_set", 2)
        assert len(await ops.list_actions(session, day=today)) == 2
        assert await ops.list_actions(session, day=today.replace(year=today.year - 1)) == []
        assert len(await ops.mode_history(session)) == 2


async def test_repeated_tickets_and_the_questions_behind_an_issue(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "ISSUE_MIN_USERS", 2)
    now = datetime.now(UTC)
    async with session_factory() as session, session.begin():
        await session.execute(delete(Handoff))
        await session.execute(delete(Issue))
        for n in range(2):
            conversation = Conversation(user_hash=f"{n:064x}", prompt_version="t")
            session.add(conversation)
            await session.flush()
            session.add(
                Handoff(
                    conversation_id=conversation.id,
                    trigger="no_answer",
                    status="ticket_created",
                    topic="invites",
                    ticket_created_at=now.replace(tzinfo=None),
                )
            )
            session.add(
                Message(conversation_id=conversation.id, role="user", text_redacted="Where?")
            )
        issue = Issue(
            key="k", reason="surge", topic="invites", users=2, replies=2, last_seen_at=now
        )
        session.add(issue)
    async with session_factory() as session:
        [group] = await issues.raised_to_support(session)
        assert (group["topic"], group["tickets"]) == ("invites", 2)
        assert await issues.questions_behind(session, -1) is None
        assert isinstance(await issues.questions_behind(session, issue.id), list)


async def test_long_periods_are_served_from_the_stored_summary(session_factory):
    async with session_factory() as session:
        first = await insights.cached_overview(session, 30)
        again = await insights.cached_overview(session, 30)
    assert first["since"] == again["since"]  # stored, not recomputed
    assert "running_turns" in again["now"]


async def test_long_period_insights_are_stored_and_the_overview_leaves_them_out(session_factory):
    async with session_factory() as session:
        first = await insights.cached_insights(session, 90, only=["most_asked_topics"])
        stored = await insights.cached_insights(session, 90)
        overview = await insights.cached_overview(session, 90)

    assert set(first) == {"days", "since", "most_asked_topics"}
    assert set(insights.QUERIES) < set(stored)
    assert stored["since"] == first["since"]  # not recomputed
    assert "insights" not in overview

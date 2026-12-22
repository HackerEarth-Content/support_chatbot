"""Live settings: bounds, overrides that reach get() after a refresh, reset, and the spend cap."""

from decimal import Decimal

import pytest
from sqlalchemy import delete

from core.config import settings
from core.orm import LlmCall, RuntimeSetting
from services import runtime_settings, service_mode


@pytest.fixture
async def clean(session_factory):
    async with session_factory() as session, session.begin():
        await session.execute(delete(RuntimeSetting))  # undone by the test's rollback
    runtime_settings.forget()
    yield session_factory
    runtime_settings._overrides.clear()  # the next test reads env defaults again
    runtime_settings.forget()
    service_mode.forget_cached_state()


def test_bounds_and_whole_numbers():
    assert runtime_settings.check("MAX_USER_TURNS_PER_CONVERSATION", 40.0) == 40
    with pytest.raises(runtime_settings.InvalidSettingError):
        runtime_settings.check("MAX_USER_TURNS_PER_CONVERSATION", 2.5)
    with pytest.raises(runtime_settings.InvalidSettingError):
        runtime_settings.check("GROUNDING_SAMPLE_RATE", 1.5)
    with pytest.raises(KeyError):
        runtime_settings.check("ANTHROPIC_API_KEY", 1)  # secrets and models are never editable


async def test_override_applies_after_refresh_and_reset_restores_the_default(clean, monkeypatch):
    monkeypatch.setattr(settings, "MAX_RUNNING_TURNS_PER_USER", 2)
    actor = "ops@example.com"
    async with clean() as session, session.begin():
        assert (
            await runtime_settings.set_value(session, "MAX_RUNNING_TURNS_PER_USER", 4, actor) == 2
        )
        assert (
            await runtime_settings.set_value(session, "MAX_RUNNING_TURNS_PER_USER", 5, actor) == 4
        )
    async with clean() as session:
        await runtime_settings.refresh(session)
        assert runtime_settings.get("MAX_RUNNING_TURNS_PER_USER") == 5
        listed = {s["name"]: s for s in await runtime_settings.list_settings(session)}
    row = listed["MAX_RUNNING_TURNS_PER_USER"]
    assert (row["value"], row["default"], row["overridden"], row["updated_by"]) == (
        5,
        2,
        True,
        actor,
    )

    async with clean() as session, session.begin():
        assert await runtime_settings.reset(session, "MAX_RUNNING_TURNS_PER_USER")
        assert not await runtime_settings.reset(session, "MAX_RUNNING_TURNS_PER_USER")
    runtime_settings.forget()
    async with clean() as session:
        await runtime_settings.refresh(session)
    assert runtime_settings.get("MAX_RUNNING_TURNS_PER_USER") == 2


async def test_an_overridden_spend_cap_switches_to_search_only(clean, monkeypatch):
    monkeypatch.setattr(settings, "DAILY_SPEND_CAP_USD", 0.0)  # env: no cap
    async with clean() as session, session.begin():
        session.add(
            LlmCall(
                purpose="agent",
                model="claude-opus-5-5",
                prompt_version="test",
                input_tokens=1,
                output_tokens=1,
                cost_usd=Decimal("0.5"),
                latency_ms=1,
            )
        )
    async with clean() as session:
        assert (await service_mode.read_state(session)).cause != "spend_cap"
    async with clean() as session, session.begin():
        await runtime_settings.set_value(session, "DAILY_SPEND_CAP_USD", 0.25, "ops@example.com")
    runtime_settings.forget()
    async with clean() as session:
        state = await service_mode.read_state(session)
    assert (state.mode, state.cause) == ("search_only", "spend_cap")

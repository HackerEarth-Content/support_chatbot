"""Tests for severity-1 and spend alerts."""

from decimal import Decimal

import pytest

from core.config import settings
from core.orm import LlmCall, SecurityEvent
from services.alerts import alert_severe_security_events, alert_spend


class _Outbox:
    def __init__(self):
        self.sent = []

    async def __call__(self, text):
        self.sent.append(text)


class _Down:
    async def __call__(self, text):
        raise RuntimeError("webhook down")


async def test_severity_one_event_is_alerted_once_and_retried_after_a_failed_send(
    session_factory,
):
    async with session_factory() as session, session.begin():
        event = SecurityEvent(
            user_hash="3" * 64,
            category="data_exfiltration",
            severity=1,
            action_taken="blocked",
            excerpt_redacted="secret question text",
        )
        session.add(event)

    with pytest.raises(RuntimeError):
        await alert_severe_security_events(session_factory, _Down())
    async with session_factory() as session:
        assert (await session.get(SecurityEvent, event.id)).alerted_at is None

    outbox = _Outbox()
    await alert_severe_security_events(session_factory, outbox)
    await alert_severe_security_events(session_factory, outbox)

    assert len(outbox.sent) == 1
    assert f"#{event.id} data_exfiltration" in outbox.sent[0]
    assert "secret question text" not in outbox.sent[0]  # never message text
    async with session_factory() as session:
        assert (await session.get(SecurityEvent, event.id)).alerted_at is not None


async def test_spend_spike_alerts_once_per_hour(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "SPEND_SPIKE_MIN_USD", 5.0)
    monkeypatch.setattr(settings, "DAILY_SPEND_ALERT_USD", 0.0)
    async with session_factory() as session, session.begin():
        session.add(
            LlmCall(
                purpose="agent",
                model="claude-opus-5-5",
                prompt_version="test",
                input_tokens=1,
                output_tokens=1,
                cost_usd=Decimal("1000"),
                latency_ms=1,
            )
        )
    outbox = _Outbox()

    first = await alert_spend(session_factory, outbox)
    second = await alert_spend(session_factory, outbox)

    assert first == ["spend_spike"] and second == []
    assert len(outbox.sent) == 1 and "spend spike" in outbox.sent[0]


async def test_no_spend_alert_below_the_floor(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "SPEND_SPIKE_MIN_USD", 10**9)
    monkeypatch.setattr(settings, "DAILY_SPEND_ALERT_USD", 0.0)
    outbox = _Outbox()

    assert await alert_spend(session_factory, outbox) == []
    assert outbox.sent == []

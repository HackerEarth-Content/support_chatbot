"""A slow safety screen is retried once before the turn falls back to help-centre links."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from core.orm import Persona
from services import input_guard

_VERDICT = {"category": "ok", "pii_shared": False, "high_risk_topic": False, "topic": "invites"}


class _Haiku:
    def __init__(self, slow_tries):
        self.tries = 0

        async def create(**_):
            self.tries += 1
            if self.tries <= slow_tries:
                await asyncio.sleep(5)
            return SimpleNamespace(
                model="claude-haiku-5-5",
                usage=SimpleNamespace(model_dump=dict),
                stop_reason="end_turn",
                stop_details=None,
                content=[SimpleNamespace(type="text", text=json.dumps(_VERDICT))],
            )

        self.messages = SimpleNamespace(create=create)


@pytest.mark.parametrize(
    ("slow_tries", "category", "tries"),
    [(0, "ok", 1), (1, "ok", 2), (2, None, 2)],  # None: unavailable, and no third try
)
async def test_one_slow_try_is_retried(monkeypatch, slow_tries, category, tries):
    monkeypatch.setattr(input_guard, "_TIMEOUT_SECONDS", 0.02)
    client = _Haiku(slow_tries)
    verdict = await input_guard.classify(
        client,
        persona=Persona.RECRUITER,
        user_hash="h",
        earlier_user_messages=[],
        message="How do I cancel an invite?",
    )
    assert (verdict.category, client.tries) == (category, tries)

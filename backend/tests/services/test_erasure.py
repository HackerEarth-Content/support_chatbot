"""Tests for erasure of one user's data."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select

from core.orm import (
    Channel,
    Conversation,
    LlmCall,
    Message,
    Persona,
    RateLimitWindow,
    SecurityEvent,
    ToolCall,
)
from services.erasure import erase_user

_ERASED, _KEPT = "1" * 64, "2" * 64


async def _seed(session, user_hash):
    conversation = Conversation(
        persona=Persona.RECRUITER,
        channel=Channel.PLATFORM,
        tenant_id="acme",
        user_hash=user_hash,
        prompt_version="test",
    )
    session.add(conversation)
    await session.flush()
    call = LlmCall(
        conversation_id=conversation.id,
        purpose="agent",
        model="claude-opus-5-5",
        prompt_version="test",
        input_tokens=1,
        output_tokens=1,
        cost_usd=Decimal("0.01"),
        latency_ms=1,
    )
    session.add_all(
        [
            call,
            Message(conversation_id=conversation.id, role="user", text_redacted="hello"),
            SecurityEvent(
                user_hash=user_hash,
                category="abuse",
                severity=2,
                action_taken="blocked",
                excerpt_redacted="x",
            ),
        ]
    )
    await session.flush()
    session.add(
        ToolCall(
            llm_call_id=call.id,
            tool_name="search_kb",
            arguments_redacted={"query": "my question"},
            succeeded=True,
            latency_ms=1,
        )
    )
    return conversation.id, call.id


async def test_erasure_removes_one_users_data_and_keeps_cost_rows(session_factory):
    async with session_factory() as session, session.begin():
        erased_conversation, erased_call = await _seed(session, _ERASED)
        kept_conversation, _ = await _seed(session, _KEPT)
        session.add_all(
            [
                RateLimitWindow(
                    key=f"message:user:{h}:60", window_start=datetime(2026, 1, 1), count=1
                )
                for h in (_ERASED, _KEPT)
            ]
        )

    deleted = await erase_user(session_factory, _ERASED)

    assert deleted == {
        "conversations": 1,
        "screenshots": 0,
        "tool_calls": 1,
        "security_events": 1,
        "rate_limit_windows": 1,
    }
    async with session_factory() as session:
        assert await session.get(Conversation, erased_conversation) is None
        assert await session.get(Conversation, kept_conversation) is not None
        call = await session.get(LlmCall, erased_call)
        assert call is not None and call.conversation_id is None  # cost kept, link gone
        messages = (await session.scalars(select(Message.conversation_id))).all()
        assert erased_conversation not in messages and kept_conversation in messages
        hashes = (await session.scalars(select(SecurityEvent.user_hash))).all()
        assert _ERASED not in hashes and _KEPT in hashes

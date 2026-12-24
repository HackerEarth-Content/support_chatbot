"""Tests for the chat request models."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.chat_routes import MessageIn, _require_details
from core.orm import Conversation, Message


@pytest.mark.parametrize("timezone", ["Asia/Kolkata", "America/Los_Angeles", "UTC"])
def test_message_keeps_a_known_timezone(timezone):
    assert MessageIn(text="hi", timezone=timezone).timezone == timezone


@pytest.mark.parametrize("timezone", ["Not/AZone", "America", "../../etc/passwd", "", None])
def test_message_drops_an_unknown_timezone_instead_of_failing(timezone):
    assert MessageIn(text="hi", timezone=timezone).timezone is None


async def test_a_ticket_without_a_chat_needs_a_description(session_factory):
    async with session_factory() as session:
        conversation = Conversation(id=uuid4(), user_hash="a" * 64, prompt_version="test")
        session.add(conversation)
        await session.flush()

        with pytest.raises(HTTPException) as short:
            await _require_details(session, conversation.id, "  help   ")
        assert short.value.status_code == 400
        await _require_details(session, conversation.id, "Link expired")

        session.add(Message(conversation_id=conversation.id, role="user", text_redacted="Hi"))
        await session.flush()
        await _require_details(session, conversation.id, "")  # the chat says it

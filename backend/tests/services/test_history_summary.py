"""Messages that leave the agent's window are folded into a stored, redacted summary."""

from types import SimpleNamespace

from sqlalchemy import select

from core.orm import Channel, Conversation, LlmCall, Message, Persona
from services.history_summary import (
    HISTORY_MESSAGES,
    SUMMARY_PROMPT_VERSION,
    summarise_older_messages,
)


class _FakeHaiku:
    def __init__(self, text):
        self.requests = []

        async def create(**request):
            self.requests.append(request)
            usage = {"input_tokens": 300, "output_tokens": 40}
            return SimpleNamespace(
                model="claude-haiku-5-5",
                usage=SimpleNamespace(**usage, model_dump=lambda: usage),
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=text)],
            )

        self.messages = SimpleNamespace(create=create)


async def test_older_messages_are_summarised_once(session_factory):
    async with session_factory() as session, session.begin():
        conversation = Conversation(
            persona=Persona.RECRUITER,
            channel=Channel.PLATFORM,
            tenant_id="acme",
            user_hash="d" * 64,
            prompt_version="test",
        )
        session.add(conversation)
        await session.flush()
        for index in range(HISTORY_MESSAGES + 4):
            session.add(
                Message(
                    conversation_id=conversation.id,
                    role="user" if index % 2 == 0 else "assistant",
                    text_redacted=f"message {index}",
                )
            )
    client = _FakeHaiku("Wants to extend a test for <NAME>; tried Settings. Mail priya@example.com")

    assert await summarise_older_messages(session_factory, client, conversation.id, "d" * 64)
    assert not await summarise_older_messages(session_factory, client, conversation.id, "d" * 64)

    prompt = client.requests[0]["messages"][0]["content"]
    assert "message 3" in prompt and "message 4" not in prompt  # only the 4 out of view
    async with session_factory() as session:
        stored = await session.get(Conversation, conversation.id)
        oldest_ids = (
            await session.scalars(
                select(Message.id)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.id)
                .limit(4)
            )
        ).all()
        calls = (
            await session.scalars(select(LlmCall).where(LlmCall.conversation_id == conversation.id))
        ).all()
    assert stored.history_summary_upto == oldest_ids[-1]
    assert "priya@example.com" not in stored.history_summary  # redacted before storing
    assert [c.prompt_version for c in calls] == [SUMMARY_PROMPT_VERSION]
    assert len(client.requests) == 1  # nothing new out of view the second time

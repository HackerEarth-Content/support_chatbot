"""Tests for retention purges."""

from datetime import timedelta

from sqlalchemy import func, select, update

from core.orm import Conversation, Feedback, Message, Turn, TurnEvent
from services.retention import STALE_TURN_MINUTES, purge_expired


async def test_old_events_transcripts_and_stale_turns_are_purged(session_factory):
    async with session_factory() as session, session.begin():
        conversation = Conversation(
            user_hash="9" * 64,
            prompt_version="test",
            history_summary="asked about a test link",
            handoff_summary="needs a new link",
        )
        session.add(conversation)
        await session.flush()
        old_turn, new_turn = (
            Turn(conversation_id=conversation.id, user_hash="9" * 64) for _ in "ab"
        )
        session.add_all([old_turn])
        await session.flush()
        old_turn.status = "completed"
        session.add(new_turn)
        await session.flush()
        session.add_all(
            [
                TurnEvent(turn_id=old_turn.id, seq=1, event="text", data={}),
                TurnEvent(turn_id=new_turn.id, seq=1, event="text", data={}),
                Message(conversation_id=conversation.id, role="user", text_redacted="old"),
                Message(conversation_id=conversation.id, role="user", text_redacted="new"),
            ]
        )
        session.add(
            Feedback(
                conversation_id=conversation.id,
                turn_id=old_turn.id,
                kind="answer",
                rating=-1,
                comment_redacted="did not help",
            )
        )
        await session.flush()
        long_ago = func.now() - timedelta(days=400)
        await session.execute(update(Feedback).values(created_at=long_ago))
        await session.execute(
            update(Conversation)
            .where(Conversation.id == conversation.id)
            .values(started_at=func.now() - timedelta(days=100))
        )
        await session.execute(
            update(TurnEvent).where(TurnEvent.turn_id == old_turn.id).values(created_at=long_ago)
        )
        await session.execute(
            update(Message).where(Message.text_redacted == "old").values(created_at=long_ago)
        )
        await session.execute(
            update(Turn)
            .where(Turn.id == new_turn.id)
            .values(created_at=func.now() - timedelta(minutes=STALE_TURN_MINUTES + 1))
        )

    stats = await purge_expired(session_factory)

    async with session_factory() as session:
        texts = (
            await session.scalars(
                select(Message.text_redacted).where(Message.conversation_id == conversation.id)
            )
        ).all()
        events = (await session.scalars(select(TurnEvent.turn_id))).all()
        stale = await session.get(Turn, new_turn.id)
        kept = await session.get(Conversation, conversation.id)
        comment = await session.scalar(
            select(Feedback.comment_redacted).where(Feedback.turn_id == old_turn.id)
        )
    assert (kept.history_summary, kept.handoff_summary, comment) == (None, None, None)
    assert texts == ["new"] and old_turn.id not in events and new_turn.id in events
    assert stale.status == "failed"
    assert stats["stale_turns"] >= 1

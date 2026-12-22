"""The user's own feedback: thumbs on a reply, and "Did this solve your issue?" for the
conversation. This is the only source of the resolved rate; nothing is inferred.

A reply's thumbs are an upsert (the latest wins). "Did this solve your issue?" is answered once
per conversation: the first answer stands and closes the chat, so one candidate gives one
review per chat.
Comments are kept, redacted, for customers only: candidates' text is never stored.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, or_, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import Caller
from core.orm import Conversation, ConversationOutcome, Feedback, FeedbackKind
from services.redaction import aredact

# Outcomes the user's own answer may replace; escalated and blocked are set by the system.
_USER_OUTCOMES = (ConversationOutcome.RESOLVED_CONFIRMED, ConversationOutcome.UNRESOLVED)


async def rate_answer(
    session: AsyncSession,
    caller: Caller,
    conversation_id: UUID,
    turn_id: UUID,
    helpful: bool,
    comment: str | None,
) -> None:
    comment_redacted = (await aredact(comment))[:1000] if comment and caller.is_customer else None
    statement = insert(Feedback).values(
        conversation_id=conversation_id,
        turn_id=turn_id,
        kind=FeedbackKind.ANSWER,
        rating=1 if helpful else -1,
        comment_redacted=comment_redacted,
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["turn_id"],
            index_where=text("kind = 'answer'"),
            set_={
                "rating": statement.excluded.rating,
                "comment_redacted": statement.excluded.comment_redacted,
                "created_at": text("now()"),
            },
        )
    )


async def record_resolution(session: AsyncSession, conversation_id: UUID, resolved: bool) -> bool:
    """False if this conversation was already answered (that first answer is kept)."""
    recorded = await session.scalar(
        insert(Feedback)
        .values(
            conversation_id=conversation_id,
            kind=FeedbackKind.RESOLVED,
            rating=1 if resolved else -1,
        )
        .on_conflict_do_nothing(
            index_elements=["conversation_id"], index_where=text("kind = 'resolved'")
        )
        .returning(Feedback.id)
    )
    if recorded is None:
        return False
    outcome = ConversationOutcome.RESOLVED_CONFIRMED if resolved else ConversationOutcome.UNRESOLVED
    await session.execute(
        update(Conversation)
        .where(
            Conversation.id == conversation_id,
            or_(Conversation.outcome.is_(None), Conversation.outcome.in_(_USER_OUTCOMES)),
        )
        .values(outcome=outcome)
    )
    # The review closes the chat: further messages get 409 and the user starts a new one.
    await session.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.ended_at.is_(None))
        .values(ended_at=func.now())
    )
    return True

"""Erasure of one user's data on request (DPDP Act / GDPR).

Deletes the user's conversations (and with them messages, turns, resume events, attachments,
feedback), their security events, their rate-limit counters, tool-call arguments from their
conversations, their stored screenshots, and their in-memory community context on this
process. Handoff tickets already in HubSpot are not touched: the support team erases those.
Model-call rows stay for cost reporting: they hold no text and lose their link to the
conversation.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.orm import (
    Attachment,
    Conversation,
    LlmCall,
    Message,
    QuestionAnalysis,
    RateLimitWindow,
    SecurityEvent,
    ToolCall,
)
from services import screenshots
from services.chat import COMMUNITY_CONTEXT


async def erase_user(
    session_factory: async_sessionmaker[AsyncSession], user_hash: str
) -> dict[str, int]:
    own = select(Conversation.id).where(Conversation.user_hash == user_hash)
    async with session_factory() as session, session.begin():
        conversation_ids = (await session.scalars(own)).all()
        screenshot_keys = (
            await session.scalars(
                select(Attachment.storage_key)
                .join(Message, Message.id == Attachment.message_id)
                .where(Message.conversation_id.in_(own))
            )
        ).all()
        # Files first: if this fails the rows remain, so a retried erasure finds them again.
        await screenshots.delete_objects(list(screenshot_keys))
        tools = await session.execute(
            delete(ToolCall).where(
                ToolCall.llm_call_id.in_(select(LlmCall.id).where(LlmCall.conversation_id.in_(own)))
            )
        )
        conversations = await session.execute(
            delete(Conversation).where(Conversation.user_hash == user_hash)
        )
        events = await session.execute(
            delete(SecurityEvent).where(SecurityEvent.user_hash == user_hash)
        )
        windows = await session.execute(
            delete(RateLimitWindow).where(RateLimitWindow.key.like(f"%:user:{user_hash}:%"))
        )
        if conversation_ids:  # themes may draw on this user's questions; the next run rewrites them
            await session.execute(delete(QuestionAnalysis))
    # shortcut: only this process's memory; other replicas' copies expire within the context TTL.
    for conversation_id in conversation_ids:
        await COMMUNITY_CONTEXT.forget(conversation_id)
    return {
        "conversations": conversations.rowcount,
        "screenshots": len(screenshot_keys),
        "tool_calls": tools.rowcount,
        "security_events": events.rowcount,
        "rate_limit_windows": windows.rowcount,
    }

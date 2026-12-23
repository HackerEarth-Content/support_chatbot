"""Erasure of one user's data on request (DPDP Act / GDPR).

A "user" is one anonymous session. Deletes its conversations (and with them messages, turns,
resume events, feedback), its security events, its rate-limit counters, saved job results and
tool-call arguments from its conversations. Handoff tickets already in HubSpot are not touched: the
support team erases those.
Model-call rows stay for cost reporting: they hold no text and lose their link to the
conversation.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.orm import (
    Conversation,
    Job,
    LlmCall,
    QuestionAnalysis,
    RateLimitWindow,
    SecurityEvent,
    ToolCall,
)


async def erase_user(
    session_factory: async_sessionmaker[AsyncSession], user_hash: str
) -> dict[str, int]:
    own = select(Conversation.id).where(Conversation.user_hash == user_hash)
    async with session_factory() as session, session.begin():
        conversation_ids = (await session.scalars(own)).all()
        tools = await session.execute(
            delete(ToolCall).where(
                ToolCall.llm_call_id.in_(select(LlmCall.id).where(LlmCall.conversation_id.in_(own)))
            )
        )
        await session.execute(delete(Job).where(Job.owner.in_([str(i) for i in conversation_ids])))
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
    return {
        "conversations": conversations.rowcount,
        "tool_calls": tools.rowcount,
        "security_events": events.rowcount,
        "rate_limit_windows": windows.rowcount,
    }

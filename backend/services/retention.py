"""Retention: delete what we no longer need. Run by the scheduler.

- turn_events (resume buffers) after TURN_EVENT_RETENTION_HOURS
- screenshots (stored file and row) once past delete_after (SCREENSHOT_RETENTION_DAYS)
- customer transcript messages after TRANSCRIPT_RETENTION_DAYS (conversation metadata,
  llm_calls and security events stay for metrics and abuse handling; they hold no message text)
- conversation metadata (cascading to anything left under it) and model/tool call rows after
  METADATA_RETENTION_DAYS; security events after SECURITY_EVENT_RETENTION_DAYS
- rate-limit windows after two days
- turns still "running" long after any reply could take (a crashed replica) are marked failed,
  which also frees their conversation for new messages
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import settings
from core.orm import (
    Attachment,
    Conversation,
    LlmCall,
    Message,
    RateLimitWindow,
    SecurityEvent,
    Turn,
    TurnEvent,
    TurnStatus,
)
from services import screenshots

STALE_TURN_MINUTES = 15
_RATE_WINDOW_KEEP = timedelta(days=2)


async def purge_expired(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    async with session_factory() as session, session.begin():
        expired_screenshots = (
            await session.execute(
                select(Attachment.id, Attachment.storage_key).where(
                    Attachment.delete_after < func.now()
                )
            )
        ).all()
        # Files first: if this fails the rows remain, so tomorrow's run retries them.
        await screenshots.delete_objects([key for _, key in expired_screenshots])
        await session.execute(
            delete(Attachment).where(Attachment.id.in_([id_ for id_, _ in expired_screenshots]))
        )
        events = await session.execute(
            delete(TurnEvent).where(
                TurnEvent.created_at
                < func.now() - timedelta(hours=settings.TURN_EVENT_RETENTION_HOURS)
            )
        )
        messages = await session.execute(
            delete(Message).where(
                Message.created_at < func.now() - timedelta(days=settings.TRANSCRIPT_RETENTION_DAYS)
            )
        )
        metadata_cutoff = func.now() - timedelta(days=settings.METADATA_RETENTION_DAYS)
        conversations = await session.execute(
            delete(Conversation).where(Conversation.started_at < metadata_cutoff)
        )
        llm_calls = await session.execute(
            delete(LlmCall).where(LlmCall.created_at < metadata_cutoff)
        )
        security_events = await session.execute(
            delete(SecurityEvent).where(
                SecurityEvent.created_at
                < func.now() - timedelta(days=settings.SECURITY_EVENT_RETENTION_DAYS)
            )
        )
        windows = await session.execute(
            delete(RateLimitWindow).where(
                RateLimitWindow.window_start
                < datetime.now(UTC).replace(tzinfo=None) - _RATE_WINDOW_KEEP
            )
        )
        stale = await session.execute(
            update(Turn)
            .where(
                Turn.status == TurnStatus.RUNNING,
                Turn.created_at < func.now() - timedelta(minutes=STALE_TURN_MINUTES),
            )
            .values(status=TurnStatus.FAILED, finished_at=func.now())
        )
    return {
        "turn_events": events.rowcount,
        "screenshots": len(expired_screenshots),
        "messages": messages.rowcount,
        "conversations": conversations.rowcount,
        "llm_calls": llm_calls.rowcount,
        "security_events": security_events.rowcount,
        "rate_limit_windows": windows.rowcount,
        "stale_turns": stale.rowcount,
    }

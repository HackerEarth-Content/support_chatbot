"""Retention: delete what we no longer need. Run by the scheduler.

- turn_events (resume buffers) after TURN_EVENT_RETENTION_HOURS
- transcript messages, conversation and handoff summaries and feedback comments after
  TRANSCRIPT_RETENTION_DAYS (conversation metadata, llm_calls and security events stay for
  metrics and abuse handling)
- conversation metadata (cascading to anything left under it) and model/tool call rows after
  METADATA_RETENTION_DAYS; security events after SECURITY_EVENT_RETENTION_DAYS
- rate-limit windows after two days, finished or abandoned jobs after one
- turns still "running" long after any reply could take (a crashed replica) are marked failed,
  which also frees their conversation for new messages
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import settings
from core.orm import (
    Conversation,
    Feedback,
    Job,
    LlmCall,
    Message,
    RateLimitWindow,
    SecurityEvent,
    Turn,
    TurnEvent,
    TurnStatus,
)

STALE_TURN_MINUTES = 15
_RATE_WINDOW_KEEP = timedelta(days=2)
_JOB_KEEP = timedelta(days=1)


async def purge_expired(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    async with session_factory() as session, session.begin():
        events = await session.execute(
            delete(TurnEvent).where(
                TurnEvent.created_at
                < func.now() - timedelta(hours=settings.TURN_EVENT_RETENTION_HOURS)
            )
        )
        text_cutoff = func.now() - timedelta(days=settings.TRANSCRIPT_RETENTION_DAYS)
        messages = await session.execute(delete(Message).where(Message.created_at < text_cutoff))
        await session.execute(
            update(Conversation)
            .where(Conversation.started_at < text_cutoff)
            .values(history_summary=None, handoff_summary=None)
        )
        await session.execute(
            update(Feedback).where(Feedback.created_at < text_cutoff).values(comment_redacted=None)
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
        jobs = await session.execute(delete(Job).where(Job.created_at < func.now() - _JOB_KEEP))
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
        "messages": messages.rowcount,
        "conversations": conversations.rowcount,
        "llm_calls": llm_calls.rowcount,
        "security_events": security_events.rowcount,
        "rate_limit_windows": windows.rowcount,
        "jobs": jobs.rowcount,
        "stale_turns": stale.rowcount,
    }

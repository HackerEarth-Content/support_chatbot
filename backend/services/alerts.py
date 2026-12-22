"""Alerts for severity-1 security events and LLM spend spikes. Run by the scheduler.

Each alert goes to ALERT_WEBHOOK_URL (Slack-compatible) and to the error log. Alerts carry ids,
categories and amounts only, never message text. Safe with several replicas: severity-1 events
are claimed with SKIP LOCKED, spend alerts once per window through rate_limit_windows.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import settings
from core.orm import LlmCall, RateLimitWindow, SecurityEvent
from services import runtime_settings

logger = structlog.get_logger(__name__)

Sender = Callable[[str], Awaitable[None]]
_MAX_LISTED = 10


async def send_alert(text: str) -> None:
    """Raises on delivery failure, so the caller keeps the alert pending."""
    logger.error("alert", text=text)
    if settings.ALERT_WEBHOOK_URL:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(settings.ALERT_WEBHOOK_URL, json={"text": text})
            response.raise_for_status()


async def alert_severe_security_events(
    session_factory: async_sessionmaker[AsyncSession], send: Sender = send_alert
) -> int:
    """One message for all severity-1 events not yet alerted. Returns how many it covered."""
    async with session_factory() as session, session.begin():
        events = (
            await session.scalars(
                select(SecurityEvent)
                .where(SecurityEvent.severity == 1, SecurityEvent.alerted_at.is_(None))
                .order_by(SecurityEvent.id)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if not events:
            return 0
        lines = [
            f"- #{e.id} {e.category}, {e.action_taken}, conversation {e.conversation_id}, "
            f"user {e.user_hash[:12]}, {e.created_at:%Y-%m-%d %H:%M} UTC"
            for e in events[:_MAX_LISTED]
        ]
        if len(events) > _MAX_LISTED:
            lines.append(f"- and {len(events) - _MAX_LISTED} more")
        await send(
            f"Support assistant: {len(events)} severity-1 security event(s)\n" + "\n".join(lines)
        )
        now = datetime.now(UTC)
        for event in events:  # only after a successful send; a failure rolls back and retries
            event.alerted_at = now
    return len(events)


async def _cost(session: AsyncSession, since: datetime, until: datetime) -> Decimal:
    total = await session.scalar(
        select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(
            LlmCall.created_at >= since, LlmCall.created_at < until
        )
    )
    return Decimal(total)


async def claim(session: AsyncSession, key: str, window_start: datetime) -> bool:
    """True for the first caller per key and window: the alert is sent at most once."""
    claimed = await session.scalar(
        insert(RateLimitWindow)
        .values(key=key, window_start=window_start, count=1)
        .on_conflict_do_nothing()
        .returning(RateLimitWindow.key)
    )
    return claimed is not None


async def alert_spend(
    session_factory: async_sessionmaker[AsyncSession], send: Sender = send_alert
) -> list[str]:
    """Checks the last hour against the 7-day hourly average, and today against the daily cap."""
    now = datetime.now(UTC)
    hour_start = now.replace(
        minute=0, second=0, microsecond=0, tzinfo=None
    )  # window keys: naive UTC
    day_start = hour_start.replace(hour=0)
    sent = []
    async with session_factory() as session, session.begin():
        await runtime_settings.refresh(session)
        spike_floor = Decimal(str(runtime_settings.get("SPEND_SPIKE_MIN_USD")))
        spike_factor = Decimal(str(runtime_settings.get("SPEND_SPIKE_MULTIPLIER")))
        daily_alert = runtime_settings.get("DAILY_SPEND_ALERT_USD")
        last_hour = await _cost(session, now - timedelta(hours=1), now)
        baseline = await _cost(session, now - timedelta(days=7, hours=1), now - timedelta(hours=1))
        hourly_average = baseline / 168
        if (
            last_hour > spike_floor
            and last_hour > hourly_average * spike_factor
            and await claim(session, "alert:spend_spike", hour_start)
        ):
            await send(
                f"Support assistant: LLM spend spike, ${last_hour:.2f} in the last hour "
                f"(7-day hourly average ${hourly_average:.2f})"
            )
            sent.append("spend_spike")
        if daily_alert:
            today = await _cost(session, day_start.replace(tzinfo=UTC), now)
            if today > Decimal(str(daily_alert)) and await claim(
                session, "alert:daily_spend", day_start
            ):
                await send(
                    f"Support assistant: LLM spend today ${today:.2f} passed the "
                    f"${daily_alert:.2f} daily alert level"
                )
                sent.append("daily_spend")
    return sent

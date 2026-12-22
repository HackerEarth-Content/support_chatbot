"""Kill switch and daily spend cap: whether the bot may call a model right now.

An admin sets the mode (PUT /v1/admin/mode): normal, search_only (no model calls; the user
gets help-centre search links and a pointer to support) or off (a pointer to support only).
Independently, once today's (UTC) model spend reaches the daily spend cap (an env default an
admin can override, services/runtime_settings.py) the bot switches itself to search_only until
midnight UTC. Each process re-reads both every _CACHE_SECONDS, so
a switch reaches every replica within that time without a deploy.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.orm import LlmCall, ServiceMode, ServiceModeSetting
from services import runtime_settings

logger = structlog.get_logger(__name__)

_CACHE_SECONDS = 10.0


@dataclass(frozen=True)
class ModeState:
    mode: ServiceMode
    cause: str | None  # "kill_switch" (an admin), "spend_cap", or None in normal mode
    spent_today_usd: float
    reason: str | None = None  # the admin's note


_cached: tuple[float, ModeState] | None = None


async def _spent_today(session: AsyncSession) -> Decimal:
    since = text("date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'")
    spent = await session.scalar(
        select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(LlmCall.created_at >= since)
    )
    return Decimal(spent)


async def read_state(session: AsyncSession) -> ModeState:
    row = await session.get(ServiceModeSetting, 1)
    spent = await _spent_today(session)
    if row is not None and row.mode != ServiceMode.NORMAL:
        return ModeState(ServiceMode(row.mode), "kill_switch", float(spent), row.reason)
    await runtime_settings.refresh(session)
    cap = runtime_settings.get("DAILY_SPEND_CAP_USD")
    if cap and spent >= Decimal(str(cap)):
        return ModeState(ServiceMode.SEARCH_ONLY, "spend_cap", float(spent))
    return ModeState(ServiceMode.NORMAL, None, float(spent), row.reason if row else None)


async def current_state(session_factory: async_sessionmaker[AsyncSession]) -> ModeState:
    """Cached for _CACHE_SECONDS per process; checked before every turn."""
    global _cached
    now = time.monotonic()
    if _cached is None or now - _cached[0] > _CACHE_SECONDS:
        async with session_factory() as session:
            state = await read_state(session)
        previous = _cached[1] if _cached else None
        if state.cause == "spend_cap" and (previous is None or previous.cause != "spend_cap"):
            logger.error("daily_spend_cap_reached", spent_usd=state.spent_today_usd)
        _cached = (now, state)
    return _cached[1]


def forget_cached_state() -> None:
    """After an admin change, so this process applies it at once."""
    global _cached
    _cached = None


async def set_mode(session: AsyncSession, mode: ServiceMode, reason: str | None) -> None:
    statement = insert(ServiceModeSetting).values(id=1, mode=mode, reason=reason)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["id"],
            set_={"mode": mode, "reason": reason, "updated_at": func.now()},
        )
    )
    logger.warning("service_mode_set", mode=mode)
    forget_cached_state()

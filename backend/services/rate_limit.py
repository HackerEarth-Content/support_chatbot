"""Request rate limits for the chat API.

Fixed windows counted in Postgres, so every replica shares them. Each request increments every
window that applies (user, IP, global) in one statement; over any limit is a 429 with
Retry-After. The first rejection in a window records a `flooding` security event, so an attacker
cannot turn rejections into a stream of writes. Keys hold HMAC hashes only, never raw ids or IPs.

This protects LLM spend and the database; volumetric attacks must also be stopped at the edge
(load balancer / WAF limits per IP).
shortcut: fixed windows allow up to 2x a limit across a window boundary;
use sliding windows if that matters.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException, status
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.auth import Caller, get_caller, get_ip_hash
from core.database import db_manager
from core.orm import RateLimitWindow, SecurityAction, SecurityCategory, SecurityEvent

logger = structlog.get_logger(__name__)

MINUTE, HOUR, DAY = 60, 3600, 86400


@dataclass(frozen=True)
class Limit:
    scope: str  # user | ip | global
    max_requests: int
    window_seconds: int


# Per-IP limits stay generous: a campus hiring drive puts hundreds of candidates behind one IP.
LIMITS: dict[str, tuple[Limit, ...]] = {
    # New anonymous sessions: what stops one network minting sessions to dodge per-user limits.
    "session": (
        Limit("ip", 60, MINUTE),
        Limit("ip", 600, HOUR),
        Limit("global", 1200, MINUTE),
    ),
    "message": (
        Limit("user", 5, MINUTE),
        Limit("user", 30, HOUR),
        Limit("user", 100, DAY),
        Limit("ip", 120, MINUTE),
        Limit("ip", 1500, HOUR),
        Limit("global", 1200, MINUTE),  # caps total LLM spend rate
    ),
    "conversation": (Limit("user", 3, MINUTE), Limit("user", 20, DAY), Limit("ip", 60, MINUTE)),
    # thumbs and "did this solve your issue?"
    "feedback": (Limit("user", 20, MINUTE), Limit("ip", 300, MINUTE)),
    "draft": (  # each handoff note is a model call
        Limit("user", 3, MINUTE),
        Limit("user", 10, DAY),
        Limit("ip", 60, MINUTE),
        Limit("global", 120, MINUTE),
    ),
    "read": (Limit("user", 30, MINUTE), Limit("ip", 300, MINUTE)),  # transcripts, stream resumes
}


def _window_keys(
    action: str, caller: Caller | None, ip_hash: str, now: float
) -> list[tuple[Limit, dict]]:
    identities = {"user": caller and caller.user_hash, "ip": ip_hash, "global": "all"}
    rows = []
    for limit in LIMITS[action]:
        start = now - now % limit.window_seconds
        key = f"{action}:{limit.scope}:{identities[limit.scope]}:{limit.window_seconds}"
        rows.append(
            (
                limit,
                {
                    "key": key[:128],
                    "window_start": datetime.fromtimestamp(start, UTC).replace(tzinfo=None),
                    "count": 1,
                },
            )
        )
    return rows


async def check_rate_limit(
    session_factory: async_sessionmaker[AsyncSession],
    action: str,
    caller: Caller | None,
    ip_hash: str,
) -> None:
    """Counts this request; raises 429 if any window is over its limit."""
    now = time.time()
    rows = _window_keys(action, caller, ip_hash, now)
    if not rows:
        return
    # Narrowest window first, stopping at the first one exceeded: a rejected request must not
    # use up quota that others share (a campus IP, everyone).
    async with session_factory() as session, session.begin():
        counts, exceeded = {}, []
        for scope in ("user", "ip", "global"):
            group = [(limit, row) for limit, row in rows if limit.scope == scope]
            if not group or exceeded:
                continue
            statement = insert(RateLimitWindow).values([row for _, row in group])
            statement = statement.on_conflict_do_update(
                index_elements=["key", "window_start"], set_={"count": RateLimitWindow.count + 1}
            ).returning(RateLimitWindow.key, RateLimitWindow.count)
            counts |= dict((await session.execute(statement)).all())
            exceeded = [(lim, row) for lim, row in group if counts[row["key"]] > lim.max_requests]
        if not exceeded:
            return
        newly = [limit for limit, row in exceeded if counts[row["key"]] == limit.max_requests + 1]
        if newly and caller:  # a session flood has no user yet: the log line below is it
            session.add(
                SecurityEvent(
                    user_hash=caller.user_hash,
                    ip_hash=ip_hash,
                    category=SecurityCategory.FLOODING,
                    severity=3,
                    action_taken=SecurityAction.RATE_LIMITED,
                    excerpt_redacted=", ".join(
                        f"{action} {lim.scope} {lim.max_requests}/{lim.window_seconds}s"
                        for lim in newly
                    ),
                )
            )
        if newly:
            logger.warning("rate_limited", action=action, scopes=[lim.scope for lim in newly])
    retry_after = max(limit.window_seconds - now % limit.window_seconds for limit, _ in exceeded)
    raise HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Too many requests. Please wait and try again.",
        headers={"Retry-After": str(math.ceil(retry_after))},
    )


def rate_limited(action: str):
    """Dependency: authenticates first (no DB work for bad tokens), then counts the request."""

    async def dependency(
        caller: Annotated[Caller, Depends(get_caller)],
        ip_hash: Annotated[str, Depends(get_ip_hash)],
    ) -> Caller:
        await check_rate_limit(db_manager.session_factory, action, caller, ip_hash)
        return caller

    return dependency

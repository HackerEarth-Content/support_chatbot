"""Logs every request whose response took longer than the server-time budget to start."""

from __future__ import annotations

import time

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = structlog.get_logger(__name__)

BUDGET_MS = 250


class SlowRequestMiddleware:
    """Times up to the response headers, so a long stream isn't counted as a slow request."""

    def __init__(self, app: ASGIApp, budget_ms: int = BUDGET_MS) -> None:
        self.app = app
        self.budget_ms = budget_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = time.perf_counter()

        async def timed_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed_ms = round((time.perf_counter() - started) * 1000)
                if elapsed_ms > self.budget_ms:
                    route = scope.get("route")  # the template, so ids aren't logged
                    logger.warning(
                        "slow_request",
                        method=scope["method"],
                        route=getattr(route, "path", "unmatched"),
                        status=message["status"],
                        elapsed_ms=elapsed_ms,
                    )
            await send(message)

        await self.app(scope, receive, timed_send)

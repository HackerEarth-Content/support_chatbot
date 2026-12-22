"""Retry policy for calls to external HTTP APIs (HubSpot): transport errors, 429 and 5xx."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import httpx

MAX_ATTEMPTS = 6
_BACKOFF_SECONDS = 5
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

type Sleep = Callable[[float], Awaitable[None]]


async def request_json(
    http_client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    sleep: Sleep = asyncio.sleep,
    **request_options,
) -> dict:
    """Send the request, retrying with linear backoff; other 4xx errors raise immediately."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        is_last_attempt = attempt == MAX_ATTEMPTS
        try:
            response = await http_client.request(method, url, **request_options)
        except httpx.TransportError:
            if is_last_attempt:
                raise
        else:
            if is_last_attempt or response.status_code not in _RETRYABLE_STATUS_CODES:
                response.raise_for_status()
                return response.json()
        await sleep(_BACKOFF_SECONDS * attempt)
    raise AssertionError("unreachable: the last attempt returns or raises")

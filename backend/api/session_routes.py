"""Anonymous chat sessions. There are no accounts, so a bot check (Cloudflare Turnstile) and
per-IP limits are what stop sessions being minted in bulk to dodge the per-user limits.

GET  /v1/session  -> {turnstile_site_key}  null = no bot check (development)
POST /v1/session  {turnstile_token?} -> {token}
"""

from __future__ import annotations

import time
import uuid
from typing import Annotated

import httpx
import jwt
import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from core.auth import get_ip_hash
from core.config import settings
from core.database import db_manager
from services.rate_limit import check_rate_limit

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/v1/session", tags=["session"])

# A widget tab keeps its token, and so its conversation, for this long.
SESSION_SECONDS = 24 * 3600
_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_VERIFY_TIMEOUT_SECONDS = 5


class SessionIn(BaseModel):
    turnstile_token: str | None = Field(default=None, max_length=2048)


def _require_configured() -> None:
    """Production never issues a session without the bot check."""
    check_missing = not (settings.TURNSTILE_SECRET_KEY and settings.TURNSTILE_SITE_KEY)
    if not settings.CHAT_JWT_SECRET or not settings.IDENTITY_HASH_KEY:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chat is not configured")
    if settings.ENVIRONMENT == "production" and check_missing:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chat is not configured")


async def passes_bot_check(token: str, http: httpx.AsyncClient | None = None) -> bool:
    """Fails closed: 503 when Cloudflare cannot be asked."""
    try:
        async with http or httpx.AsyncClient(timeout=_VERIFY_TIMEOUT_SECONDS) as client:
            response = await client.post(
                _VERIFY_URL, data={"secret": settings.TURNSTILE_SECRET_KEY, "response": token}
            )
            response.raise_for_status()
            return response.json().get("success") is True
    except (httpx.HTTPError, ValueError):
        logger.warning("turnstile_unavailable", exc_info=True)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Please retry in a moment",
            headers={"Retry-After": "10"},
        ) from None


@router.get("")
async def session_config() -> dict[str, str | None]:
    _require_configured()
    checked = settings.TURNSTILE_SECRET_KEY and settings.TURNSTILE_SITE_KEY
    return {"turnstile_site_key": settings.TURNSTILE_SITE_KEY if checked else None}


@router.post("")
async def create_session(
    body: SessionIn, ip_hash: Annotated[str, Depends(get_ip_hash)]
) -> dict[str, str]:
    _require_configured()
    await check_rate_limit(db_manager.session_factory, "session", None, ip_hash)
    checked = settings.TURNSTILE_SECRET_KEY and settings.TURNSTILE_SITE_KEY
    if checked and not (body.turnstile_token and await passes_bot_check(body.turnstile_token)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Could not confirm you are a person")
    claims = {"sub": str(uuid.uuid4()), "exp": int(time.time()) + SESSION_SECONDS}
    return {"token": jwt.encode(claims, settings.CHAT_JWT_SECRET, algorithm="HS256")}

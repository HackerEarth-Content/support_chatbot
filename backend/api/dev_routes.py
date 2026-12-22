"""Development only: a test chat token, so the widget demo works without the platform.

Answers 404 unless ENVIRONMENT is "development". In staging and production the platform signs
chat tokens; this route never does.
"""

from __future__ import annotations

import time
import uuid

import jwt
from fastapi import APIRouter, HTTPException, status

from core.config import settings

router = APIRouter(prefix="/v1/dev", tags=["development"])

_TOKEN_LIFETIME_SECONDS = 3600


@router.post("/chat-token")
async def create_chat_token() -> dict[str, str]:
    if settings.ENVIRONMENT != "development" or not settings.CHAT_JWT_SECRET:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    claims = {
        "sub": f"dev-{uuid.uuid4()}",
        "persona": "community",  # the widget demo is the candidate bot
        "channel": "community_page",
        "exp": int(time.time()) + _TOKEN_LIFETIME_SECONDS,
    }
    return {"token": jwt.encode(claims, settings.CHAT_JWT_SECRET, algorithm="HS256")}

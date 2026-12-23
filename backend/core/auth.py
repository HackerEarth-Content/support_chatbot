"""Caller identity for the chat API: an anonymous session, a short-lived HS256 JWT issued by
POST /v1/session. There are no accounts: every caller is a candidate.

    sub   random session id. Stored only as an HMAC.
    exp   expiry (required)
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from core.config import settings

_bearer = HTTPBearer(auto_error=False)
_ALGORITHM = "HS256"


@dataclass(frozen=True)
class Caller:
    user_hash: str


def identity_hash(value: str, key: str) -> str:
    """Keyed, so a stored hash cannot be matched against a guessed user id or IP address."""
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def caller_from_token(token: str, secret: str, hash_key: str) -> Caller:
    """Raises ValueError for any token that is invalid, expired or breaks the contract."""
    try:
        claims = jwt.decode(
            token, secret, algorithms=[_ALGORITHM], options={"require": ["exp", "sub"]}
        )
    except jwt.PyJWTError as error:
        raise ValueError("invalid token") from error
    return Caller(user_hash=identity_hash(f"user:{claims['sub']}", hash_key))


async def get_caller(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Caller:
    if not settings.CHAT_JWT_SECRET or not settings.IDENTITY_HASH_KEY:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chat is not configured")
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    try:
        return caller_from_token(
            credentials.credentials, settings.CHAT_JWT_SECRET, settings.IDENTITY_HASH_KEY
        )
    except ValueError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from None


def get_ip_hash(request: Request) -> str:
    """The client address as uvicorn resolved it. Behind a load balancer, uvicorn must trust it
    (--forwarded-allow-ips) or every user shares the proxy's address."""
    host = request.client.host if request.client else "unknown"
    return identity_hash(f"ip:{host}", settings.IDENTITY_HASH_KEY)

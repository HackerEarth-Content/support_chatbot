"""Caller identity for the chat API: a short-lived HS256 JWT signed by the widget's backend.

Identity, persona and tenant come only from this token, never from the request body or the model.
Token contract (to confirm with the platform team):

    sub        stable user id (community: the logged-in HackerEarth account; anonymous visitors
               need a CAPTCHA-backed session id). Stored only as an HMAC.
    persona    "recruiter" | "admin" | "community"
    channel    "platform" | "community_page"
    tenant_id  customer company id; required for recruiter/admin, absent for community
    email      optional, customers only: where support replies to a handoff ticket
    exp        expiry (required)
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from core.config import settings
from core.orm import Channel, Persona

_bearer = HTTPBearer(auto_error=False)
_ALGORITHM = "HS256"


_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}")


@dataclass(frozen=True)
class Caller:
    user_hash: str
    persona: Persona
    channel: Channel
    tenant_id: str | None
    # Optional, signed by the platform: goes to HubSpot on a handoff ticket (so support can
    # reply), never stored or logged.
    email: str | None = field(default=None, repr=False)

    @property
    def is_customer(self) -> bool:
        """Logged-in customers get stored transcripts and resumable replies; community users
        (candidates) do not."""
        return self.persona != Persona.COMMUNITY


def identity_hash(value: str, key: str) -> str:
    """Keyed, so a stored hash cannot be matched against a guessed user id or IP address."""
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def caller_from_token(token: str, secret: str, hash_key: str) -> Caller:
    """Raises ValueError for any token that is invalid, expired or breaks the contract."""
    try:
        claims = jwt.decode(
            token, secret, algorithms=[_ALGORITHM], options={"require": ["exp", "sub"]}
        )
        persona = Persona(claims["persona"])
        channel = Channel(claims["channel"])
    except (jwt.PyJWTError, KeyError, ValueError) as error:
        raise ValueError("invalid token") from error
    tenant_id = claims.get("tenant_id") or None
    if (persona == Persona.COMMUNITY) != (tenant_id is None):
        raise ValueError("tenant_id is required for customers and not allowed for community")
    user_hash = identity_hash(f"user:{claims['sub']}", hash_key)
    email = claims.get("email")
    if email is not None and not (isinstance(email, str) and _EMAIL.fullmatch(email)):
        raise ValueError("email claim is not an email address")
    return Caller(
        user_hash=user_hash, persona=persona, channel=channel, tenant_id=tenant_id, email=email
    )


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

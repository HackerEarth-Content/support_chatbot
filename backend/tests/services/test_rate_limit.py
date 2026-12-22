"""Tests for the shared request rate limits."""

import contextlib

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from core.auth import Caller
from core.orm import Channel, Persona, RateLimitWindow, SecurityEvent
from services.rate_limit import LIMITS, check_rate_limit

_CANDIDATE = Caller(
    user_hash="d" * 64, persona=Persona.COMMUNITY, channel=Channel.COMMUNITY_PAGE, tenant_id=None
)


async def test_candidate_is_limited_per_minute_with_one_security_event(session_factory):
    per_minute = next(
        limit.max_requests
        for limit in LIMITS["message"]["community"]
        if limit.scope == "user" and limit.window_seconds == 60
    )
    for _ in range(per_minute):
        await check_rate_limit(session_factory, "message", _CANDIDATE, "e" * 64)

    for _ in range(3):  # repeated rejections must not each write an event
        with pytest.raises(HTTPException) as rejected:
            await check_rate_limit(session_factory, "message", _CANDIDATE, "e" * 64)
        assert rejected.value.status_code == 429
        assert 0 < int(rejected.value.headers["Retry-After"]) <= 60

    async with session_factory() as session:
        events = (
            await session.scalars(
                select(SecurityEvent).where(SecurityEvent.user_hash == _CANDIDATE.user_hash)
            )
        ).all()
    assert [(e.category, e.action_taken, e.severity) for e in events] == [
        ("flooding", "rate_limited", 3)
    ]


def test_candidate_limits_are_stricter_than_customer_limits():
    def per_minute(audience):
        return next(
            limit.max_requests
            for limit in LIMITS["message"][audience]
            if limit.scope == "user" and limit.window_seconds == 60
        )

    assert per_minute("community") < per_minute("customer")


async def test_rejected_requests_do_not_use_up_the_shared_quota(session_factory):
    flooder = Caller("9" * 64, Persona.COMMUNITY, Channel.COMMUNITY_PAGE, None)
    for _ in range(10):
        with contextlib.suppress(HTTPException):
            await check_rate_limit(session_factory, "draft", flooder, "8" * 64)

    async with session_factory() as session:
        count = await session.scalar(
            select(RateLimitWindow.count).where(RateLimitWindow.key == "draft:global:all:60")
        )

    assert count <= 3  # only the requests within the flooder's own per-minute limit


async def test_a_rejected_customer_does_not_use_up_their_companys_quota(session_factory):
    customer = Caller("7" * 64, Persona.RECRUITER, Channel.PLATFORM, "acme")
    for _ in range(20):
        with contextlib.suppress(HTTPException):
            await check_rate_limit(session_factory, "message", customer, "6" * 64)

    async with session_factory() as session:
        counts = dict(
            (
                await session.execute(
                    select(RateLimitWindow.key, RateLimitWindow.count).where(
                        RateLimitWindow.key.in_(
                            ["message:tenant:acme:86400", f"message:ip:{'6' * 64}:60"]
                        )
                    )
                )
            ).all()
        )

    assert counts == {"message:tenant:acme:86400": 15, f"message:ip:{'6' * 64}:60": 15}

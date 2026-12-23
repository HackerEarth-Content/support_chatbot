"""Anonymous sessions: the token they issue, and the bot check in front of it."""

from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from api import session_routes
from core.auth import caller_from_token
from core.config import settings


@pytest.fixture(autouse=True)
def _configured(monkeypatch):
    for name, value in {
        "ENVIRONMENT": "development",
        "CHAT_JWT_SECRET": "test-secret-at-least-32-bytes-long-000",
        "IDENTITY_HASH_KEY": "hash-key",
        "TURNSTILE_SITE_KEY": "",
        "TURNSTILE_SECRET_KEY": "",
    }.items():
        monkeypatch.setattr(settings, name, value)

    async def no_limit(*_):
        pass

    monkeypatch.setattr(session_routes, "check_rate_limit", no_limit)
    monkeypatch.setattr(session_routes, "db_manager", SimpleNamespace(session_factory=None))


async def _create(turnstile_token=None):
    body = session_routes.SessionIn(turnstile_token=turnstile_token)
    return await session_routes.create_session(body, "ip-hash")


async def test_each_session_is_a_different_caller():
    tokens = [(await _create())["token"] for _ in range(2)]

    first, second = (
        caller_from_token(t, settings.CHAT_JWT_SECRET, settings.IDENTITY_HASH_KEY) for t in tokens
    )
    assert first.user_hash != second.user_hash


async def test_production_issues_nothing_without_the_bot_check(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    for request in (_create(), session_routes.session_config()):
        with pytest.raises(HTTPException) as refused:
            await request
        assert refused.value.status_code == 503


async def test_a_configured_bot_check_must_pass(monkeypatch):
    monkeypatch.setattr(settings, "TURNSTILE_SITE_KEY", "site")
    monkeypatch.setattr(settings, "TURNSTILE_SECRET_KEY", "secret")

    async def check(token):
        return token == "person"

    monkeypatch.setattr(session_routes, "passes_bot_check", check)

    for attempt in (None, "robot"):
        with pytest.raises(HTTPException) as refused:
            await _create(attempt)
        assert refused.value.status_code == 403
    assert (await _create("person"))["token"]
    assert await session_routes.session_config() == {"turnstile_site_key": "site"}


def _cloudflare(status: int, body: dict) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body))
    )


async def test_bot_check_reads_cloudflares_verdict_and_fails_closed_on_an_outage():
    assert await session_routes.passes_bot_check("t", _cloudflare(200, {"success": True}))
    assert not await session_routes.passes_bot_check("t", _cloudflare(200, {"success": False}))
    with pytest.raises(HTTPException) as outage:
        await session_routes.passes_bot_check("t", _cloudflare(500, {}))
    assert outage.value.status_code == 503

"""Tests for the HubSpot KB client: paging, cursor decoding and retry policy."""

import asyncio

import httpx
import pytest

from core.config import settings
from core.http_retry import MAX_ATTEMPTS
from kb_pipeline.client import _BASE_URL, HubSpotKnowledgeBaseClient


async def _no_sleep(seconds: float) -> None:
    return None


def _client_with(handler) -> HubSpotKnowledgeBaseClient:
    http_client = httpx.AsyncClient(base_url=_BASE_URL, transport=httpx.MockTransport(handler))
    return HubSpotKnowledgeBaseClient(http_client=http_client, sleep=_no_sleep)


async def _collect(records) -> list[dict]:
    return [record async for record in records]


def test_follows_encoded_cursor_and_sends_auth():
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        if "after" not in request.url.params:
            first_page = {"results": [{"id": "1"}], "paging": {"next": {"after": "Mg%3D%3D"}}}
            return httpx.Response(200, json=first_page)
        return httpx.Response(200, json={"results": [{"id": "2"}]})

    articles = asyncio.run(_collect(_client_with(handler).iter_articles(category_id="7")))

    assert [article["id"] for article in articles] == ["1", "2"]
    assert requests_seen[0].url.params["categoryId"] == "7"
    assert requests_seen[0].headers["Authorization"] == f"Bearer {settings.HUBSPOT_SERVICE_KEY}"
    assert requests_seen[1].url.params["after"] == "Mg=="  # decoded once, not double-encoded


def test_retries_transient_failures_then_succeeds():
    outcomes = iter(
        [
            httpx.ConnectError("connection reset"),
            httpx.Response(503),
            httpx.Response(200, json={"results": []}),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    assert asyncio.run(_client_with(handler).list_categories()) == []


def test_gives_up_after_max_attempts():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        return httpx.Response(429)

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(_client_with(handler).list_categories())
    assert len(attempts) == MAX_ATTEMPTS


def test_does_not_retry_client_errors():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        return httpx.Response(401)

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(_client_with(handler).list_categories())
    assert len(attempts) == 1

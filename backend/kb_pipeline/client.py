"""Async read-only client for the HubSpot Knowledge Base API (articles and categories).

Verified against the live portal on 2026-12-14:
- Articles carry no categoryId. Filtering the article list by `categoryId` is the only way to
  learn an article's category (see kb_pipeline.pipeline.map_articles_to_categories).
- Paging cursors come back URL-encoded. httpx encodes query params itself, so cursors are
  decoded before being sent again.
"""

from __future__ import annotations

import asyncio
import urllib.parse
from collections.abc import AsyncIterator
from types import TracebackType

import httpx

from core.config import settings
from core.http_retry import Sleep, request_json

_BASE_URL = "https://api.hubapi.com/cms/knowledge-base/2027-03-beta/"
_PAGE_SIZE = 100
_REQUEST_TIMEOUT_SECONDS = 60


class HubSpotKnowledgeBaseClient:
    """Use as `async with HubSpotKnowledgeBaseClient() as client:` so the connection pool closes."""

    def __init__(
        self,
        http_client: httpx.AsyncClient | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._http_client = http_client or httpx.AsyncClient(
            base_url=_BASE_URL, timeout=_REQUEST_TIMEOUT_SECONDS
        )
        self._http_client.headers["Authorization"] = f"Bearer {settings.HUBSPOT_SERVICE_KEY}"
        self._sleep = sleep

    async def __aenter__(self) -> HubSpotKnowledgeBaseClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http_client.aclose()

    async def list_categories(self) -> list[dict]:
        return [category async for category in self._iterate_pages("categories", {})]

    def iter_articles(
        self, *, include_body: bool = True, category_id: str | None = None
    ) -> AsyncIterator[dict]:
        query_params = {"includeBody": "true" if include_body else "false"}
        if category_id:
            query_params["categoryId"] = category_id
        return self._iterate_pages("articles", query_params)

    async def _iterate_pages(self, path: str, query_params: dict) -> AsyncIterator[dict]:
        cursor: str | None = None
        while True:
            page_params = {"limit": _PAGE_SIZE, **query_params}
            if cursor:
                page_params["after"] = cursor
            page = await self._get_json(path, page_params)
            for record in page["results"]:
                yield record

            next_page = (page.get("paging") or {}).get("next") or {}
            encoded_cursor = next_page.get("after")
            if not encoded_cursor:
                return
            cursor = urllib.parse.unquote(encoded_cursor)

    async def _get_json(self, path: str, query_params: dict) -> dict:
        return await request_json(
            self._http_client, "GET", path, params=query_params, sleep=self._sleep
        )

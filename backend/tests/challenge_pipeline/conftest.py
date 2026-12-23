"""A fake hackerearth.com (redirects, the ContextCon page, the events feed) and a fake Claude that
replays a real extraction of that page, saved on 2026-12-17 in fixtures/."""

import copy
import html
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

_FIXTURES = Path(__file__).parent / "fixtures"
CONTEXTCON_PAGE = (_FIXTURES / "contextcon_page.md").read_text()
CONTEXTCON_EXTRACTION = json.loads((_FIXTURES / "contextcon_extraction.json").read_text())
LP_URL = "https://www.hackerearth.com/lp/challenges/contextcon"
OLD_URL = "https://www.hackerearth.com/challenges/hackathon/contextcon-remember-everything/"
FEED = {
    "response": [
        {
            "title": "ContextCon: Remember Everything",
            "url": OLD_URL,
            "status": "ONGOING",
            "time": "05:30 AM PST (Canada/Pacific)",
            "start_utc_tz": "2026-11-07 13:30:00+00:00",
            "end_utc_tz": "2027-01-17 17:30:00+00:00",
        }
    ]
}


class FakeSite:
    """Serves the pages through httpx.MockTransport; tests change `page_text` or `status`."""

    def __init__(self) -> None:
        self.page_text = CONTEXTCON_PAGE
        self.status = 200
        self.feed = FEED
        self.requests: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(path)
        redirects = {
            "/challenges/hackathon/contextcon-remember-everything": OLD_URL,
            "/challenges/hackathon/contextcon-remember-everything/": LP_URL,
            # The real site sends /lp/ links with a slash to http:// without it.
            "/lp/challenges/contextcon/": "http://www.hackerearth.com/lp/challenges/contextcon",
            "/lp/challenges/offsite": "https://evil.example/steal",
        }
        if path in redirects:
            return httpx.Response(301, headers={"location": redirects[path]})
        if path == "/lp/challenges/contextcon":
            body = f"<html><body><p>{html.escape(self.page_text)}</p></body></html>"
            return httpx.Response(self.status, text=body, headers={"content-type": "text/html"})
        if path == "/chrome-extension/events/":
            return httpx.Response(200, json=self.feed)
        return httpx.Response(404, text="not found", headers={"content-type": "text/html"})


@pytest.fixture
def site():
    return FakeSite()


@pytest.fixture
async def http_client(site):
    async with httpx.AsyncClient(transport=httpx.MockTransport(site.handle)) as client:
        yield client


class FakeClaude:
    """messages.create returns `extraction` as the structured output, and counts the calls."""

    def __init__(self) -> None:
        self.extraction = copy.deepcopy(CONTEXTCON_EXTRACTION)
        self.calls = 0
        self.messages = self

    async def create(self, **request):
        self.calls += 1
        text = json.dumps(self.extraction)
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=text)],
            model="claude-test",
            usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 1, "output_tokens": 1}),
        )


@pytest.fixture
def claude():
    return FakeClaude()

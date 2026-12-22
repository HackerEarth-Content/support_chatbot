"""Fetching challenge pages and the hackerearth.com events feed.

Only https://www.hackerearth.com challenge pages are fetched, and every redirect hop is checked
against the same rule, so a submitted link can never steer the server to another host.
Verified 2026-12-17: /challenges/hackathon/<slug>/ redirects to /lp/challenges/<slug>, which is
server-rendered; the /challenges/ listing is rendered by JavaScript, but the events feed below
returns the live events as JSON. The site's slash rules differ by path (/lp/... drops a trailing
slash, /challenges/... adds one), so links are fetched exactly as the server redirects, and only
the matching key (normalise_url) ignores the slash.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from kb_pipeline.sections import html_to_markdown

ALLOWED_HOST = "www.hackerearth.com"
EVENTS_FEED_URL = "https://www.hackerearth.com/chrome-extension/events/"
_CHALLENGE_PATH = re.compile(r"^/(?:challenges/[a-z0-9-]+/[a-z0-9-]+|lp/challenges/[a-z0-9-]+)$")
_REDIRECT_PATH = re.compile(r"^/[\w./-]*$")
_MAX_REDIRECTS = 5
_MAX_PAGE_BYTES = 5_000_000
_TIMEOUT_SECONDS = 20
_USER_AGENT = "HackerEarthSupportBot/1.0 (+https://www.hackerearth.com/support/)"


class ChallengeUrlError(ValueError):
    """The link is not a hackerearth.com challenge page; the message says why."""


class FetchError(Exception):
    """The page could not be fetched; status_code is set for HTTP errors."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def fetchable_url(url: str) -> str:
    """The link as https://www.hackerearth.com/..., path kept exactly, fragment dropped.
    Raises ChallengeUrlError for any other host, port, scheme or embedded credentials."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if host == "hackerearth.com":
        host = ALLOWED_HOST
    if parts.scheme not in ("http", "https") or host != ALLOWED_HOST or parts.port:
        raise ChallengeUrlError("Only www.hackerearth.com links can be added")
    if parts.username or parts.password:
        raise ChallengeUrlError("Links with credentials are not allowed")
    query = f"?{parts.query}" if parts.query else ""
    return f"https://{ALLOWED_HOST}{parts.path or '/'}{query}"


def normalise_url(url: str) -> str:
    """The matching key: https://www.hackerearth.com/<path> lower-case, with no trailing slash,
    query or fragment, so every spelling of a link maps to one key."""
    path = urlsplit(fetchable_url(url)).path.lower().rstrip("/")
    return f"https://{ALLOWED_HOST}{path}"


def challenge_url(url: str) -> str:
    """The matching key, if the link names one challenge page (not the /challenges/ listing)."""
    normalised = normalise_url(url)
    if not _CHALLENGE_PATH.match(urlsplit(normalised).path):
        raise ChallengeUrlError(
            "Give one challenge's page, e.g. https://www.hackerearth.com/lp/challenges/<name> "
            "or https://www.hackerearth.com/challenges/hackathon/<name>/"
        )
    return normalised


@dataclass(frozen=True)
class FetchedPage:
    final_url: str  # exactly where the redirects ended (fetch this next time)
    page_text: str  # Markdown of the whole page


@dataclass(frozen=True)
class FeedEvent:
    title: str
    url: str  # matching key (normalise_url)
    status: str  # ONGOING, UPCOMING, ...
    starts_at: datetime | None
    ends_at: datetime | None
    timezone: str | None = None  # the IANA zone the event list shows times in


_FEED_ZONE = re.compile(r"\(([A-Za-z]+(?:/[A-Za-z_+-]+)+)\)")  # "05:30 AM PST (Canada/Pacific)"


def _feed_zone(time_text: object) -> str | None:
    match = _FEED_ZONE.search(str(time_text or ""))
    if not match:
        return None
    try:
        ZoneInfo(match.group(1))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return match.group(1)


def new_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=_TIMEOUT_SECONDS, follow_redirects=False, headers={"User-Agent": _USER_AGENT}
    )


async def _get(http_client: httpx.AsyncClient, url: str) -> tuple[str, httpx.Response, bytes]:
    """(final url, response, body), following redirects on the allowed host only."""
    try:
        current = fetchable_url(url)
    except ChallengeUrlError as error:
        raise FetchError(str(error)) from None
    for _ in range(_MAX_REDIRECTS + 1):
        try:
            async with http_client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if not location.startswith("http") and not _REDIRECT_PATH.match(location):
                        raise FetchError(f"Unexpected redirect to {location[:200]}")
                    current = fetchable_url(urljoin(current, location))
                    continue
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > _MAX_PAGE_BYTES:
                        raise FetchError("Page is larger than 5 MB")
                return current, response, bytes(body)
        except ChallengeUrlError:
            raise FetchError("Redirected away from www.hackerearth.com") from None
        except httpx.HTTPError as error:
            raise FetchError(f"Could not reach the page: {type(error).__name__}") from None
    raise FetchError("Too many redirects")


async def fetch_page(http_client: httpx.AsyncClient, url: str) -> FetchedPage:
    final_url, response, body = await _get(http_client, url)
    if response.status_code != httpx.codes.OK:
        raise FetchError(f"The page answered HTTP {response.status_code}", response.status_code)
    if "html" not in response.headers.get("content-type", ""):
        raise FetchError("The page is not HTML")
    page_text = html_to_markdown(body.decode(response.encoding or "utf-8", errors="replace"))
    if not page_text.strip():
        raise FetchError("The page has no text")
    return FetchedPage(final_url=final_url, page_text=page_text)


async def resolve_url(http_client: httpx.AsyncClient, url: str) -> str:
    """The matching key of where a link finally lands (to match feed links to challenges)."""
    final_url, _, _ = await _get(http_client, url)
    return normalise_url(final_url)


def _feed_time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


async def fetch_feed(http_client: httpx.AsyncClient) -> list[FeedEvent]:
    """Live and upcoming events on hackerearth.com; entries that fail to parse are skipped."""
    response = await http_client.get(EVENTS_FEED_URL)
    response.raise_for_status()
    events = []
    for entry in response.json().get("response", []):
        try:
            url = challenge_url(entry["url"])
        except (KeyError, TypeError, ChallengeUrlError):
            continue
        events.append(
            FeedEvent(
                title=str(entry.get("title") or url),
                url=url,
                status=str(entry.get("status") or ""),
                starts_at=_feed_time(entry.get("start_utc_tz")),
                ends_at=_feed_time(entry.get("end_utc_tz")),
                timezone=_feed_zone(entry.get("time")),
            )
        )
    return events

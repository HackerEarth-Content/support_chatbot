"""Fetching challenge pages and the hackerearth.com events feed.

The daily sync fetches only https://www.hackerearth.com, checked on every redirect hop. A link an
admin adds by hand may also be any public https page; private and internal addresses are refused,
and the connection goes to the address that was checked.
Verified 2026-12-17: /challenges/hackathon/<slug>/ redirects to /lp/challenges/<slug>, which is
server-rendered; the /challenges/ listing is rendered by JavaScript, but the events feed below
returns the live events as JSON. The site's slash rules differ by path (/lp/... drops a trailing
slash, /challenges/... adds one), so links are fetched exactly as the server redirects, and only
the matching key (normalise_url) ignores the slash.
"""

from __future__ import annotations

import asyncio
import re
import socket
from dataclasses import dataclass
from datetime import datetime
from ipaddress import ip_address
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from challenge_pipeline.next_page import next_event_text
from kb_pipeline.sections import html_to_markdown

ALLOWED_HOST = "www.hackerearth.com"
EVENTS_FEED_URL = "https://www.hackerearth.com/chrome-extension/events/"
_CHALLENGE_PATH = re.compile(
    r"^/(?:(?:community/)?challenges/[a-z0-9-]+/[a-z0-9_-]+|lp/challenges/[a-z0-9_-]+)$"
)
_REDIRECT_PATH = re.compile(r"^/[\w./-]*$")
_MAX_REDIRECTS = 5
_MAX_PAGE_BYTES = 5_000_000
_TIMEOUT_SECONDS = 20  # per read
_TOTAL_SECONDS = 60  # one page, redirects included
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


def is_hackerearth(url: str) -> bool:
    return (urlsplit(url.strip()).hostname or "").lower() in (ALLOWED_HOST, "hackerearth.com")


def external_url(url: str) -> str:
    """A link on another website, as https://host/path?query. Raises ChallengeUrlError."""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname or parts.port:
        raise ChallengeUrlError("Links on other websites must start with https://")
    if parts.username or parts.password:
        raise ChallengeUrlError("Links with credentials are not allowed")
    return urlunsplit(("https", parts.hostname, parts.path or "/", parts.query, ""))


def link_key(url: str) -> str:
    """The matching key for any stored link."""
    return normalise_url(url) if is_hackerearth(url) else external_url(url).rstrip("/")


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


async def _resolve_host(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def _pinned(url: str) -> tuple[str, dict, dict]:
    """(url, headers, extensions) that connect to a checked public address, so a second DNS
    answer cannot redirect the request inside our network."""
    parts = urlsplit(url)
    try:
        addresses = [ip_address(found) for found in await _resolve_host(parts.hostname)]
    except (OSError, ValueError):
        raise FetchError("Could not reach the page: unknown host") from None
    if not addresses or not all(address.is_global for address in addresses):
        raise FetchError("That address is not a public website")
    address = min(addresses, key=lambda found: found.version)  # IPv4 first
    netloc = f"[{address}]" if address.version == 6 else str(address)
    return (
        urlunsplit(parts._replace(netloc=netloc)),
        {"Host": parts.hostname},
        {"sni_hostname": parts.hostname},
    )


async def _follow(
    http_client: httpx.AsyncClient, url: str, any_host: bool = False
) -> tuple[str, httpx.Response, bytes]:
    """(final url, response, body). Redirects stay on hackerearth.com unless any_host."""

    def checked(link: str) -> str:
        return external_url(link) if any_host and not is_hackerearth(link) else fetchable_url(link)

    try:
        current = checked(url)
    except ChallengeUrlError as error:
        raise FetchError(str(error)) from None
    for _ in range(_MAX_REDIRECTS + 1):
        try:
            target, headers, extensions = current, None, None
            if not is_hackerearth(current):
                target, headers, extensions = await _pinned(current)
                headers["Accept-Encoding"] = "identity"
            async with http_client.stream(
                "GET", target, headers=headers, extensions=extensions
            ) as response:
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if (
                        is_hackerearth(current)
                        and not location.startswith("http")
                        and not _REDIRECT_PATH.match(location)
                    ):
                        raise FetchError(f"Unexpected redirect to {location[:200]}")
                    current = checked(urljoin(current, location))
                    continue
                encoding = response.headers.get("content-encoding", "identity")
                if headers and encoding != "identity":  # a tiny download could unpack to gigabytes
                    raise FetchError("The page is compressed although we asked it not to be")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > _MAX_PAGE_BYTES:
                        raise FetchError("Page is larger than 5 MB")
                return current, response, bytes(body)
        except ChallengeUrlError:
            raise FetchError("Its page is on another website: add it by hand") from None
        except httpx.HTTPError as error:
            raise FetchError(f"Could not reach the page: {type(error).__name__}") from None
    raise FetchError("Too many redirects")


async def _get(
    http_client: httpx.AsyncClient, url: str, any_host: bool = False
) -> tuple[str, httpx.Response, bytes]:
    try:
        async with asyncio.timeout(_TOTAL_SECONDS):
            return await _follow(http_client, url, any_host)
    except TimeoutError:
        raise FetchError("The page took too long to download") from None


async def fetch_page(
    http_client: httpx.AsyncClient, url: str, any_host: bool = False
) -> FetchedPage:
    final_url, response, body = await _get(http_client, url, any_host)
    if response.status_code != httpx.codes.OK:
        raise FetchError(f"The page answered HTTP {response.status_code}", response.status_code)
    if "html" not in response.headers.get("content-type", ""):
        raise FetchError("The page is not HTML")
    html = body.decode(response.encoding or "utf-8", errors="replace")
    # Pages under /community/ draw themselves in the browser: read their embedded event record.
    page_text = next_event_text(html) or html_to_markdown(html)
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

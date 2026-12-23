"""Tests for challenge link rules and fetching through the fake hackerearth.com."""

import asyncio
import json

import httpx
import pytest

from challenge_pipeline import fetching
from challenge_pipeline.fetching import (
    ChallengeUrlError,
    FetchError,
    challenge_url,
    fetch_feed,
    fetch_page,
    resolve_url,
)
from challenge_pipeline.next_page import next_event_text
from tests.challenge_pipeline.conftest import LP_URL

OLD_KEY = "https://www.hackerearth.com/challenges/hackathon/contextcon-remember-everything"


@pytest.mark.parametrize(
    ("link", "key"),
    [
        (LP_URL, LP_URL),
        ("HTTP://hackerearth.com/LP/challenges/contextcon/?ref=mail#faq", LP_URL),
        (OLD_KEY + "/", OLD_KEY),
        (
            "https://www.hackerearth.com/community/challenges/competitive/a-_-2026/",
            "https://www.hackerearth.com/community/challenges/competitive/a-_-2026",
        ),
    ],
)
def test_every_spelling_of_a_link_has_one_key(link, key):
    assert challenge_url(link) == key


@pytest.mark.parametrize(
    "link",
    [
        "https://www.hackerearth.com/challenges/",  # the listing, not one event
        "https://evil.example/lp/challenges/contextcon",
        "https://www.hackerearth.com.evil.example/lp/challenges/contextcon",
        "https://user:secret@www.hackerearth.com/lp/challenges/contextcon",
        "https://www.hackerearth.com:8443/lp/challenges/contextcon",
        "javascript:alert(1)",
    ],
)
def test_links_that_are_not_one_challenge_page_are_refused(link):
    with pytest.raises(ChallengeUrlError):
        challenge_url(link)


async def test_old_links_follow_redirects_to_the_landing_page(http_client):
    page = await fetch_page(http_client, OLD_KEY)

    assert page.final_url == LP_URL
    assert "Submissions due" in page.page_text


async def test_a_slash_redirect_back_to_http_still_lands_on_https(http_client):
    page = await fetch_page(http_client, LP_URL + "/")

    assert page.final_url == LP_URL


async def test_a_redirect_to_another_host_is_never_followed(http_client, site):
    with pytest.raises(FetchError, match=r"another website"):
        await fetch_page(http_client, "https://www.hackerearth.com/lp/challenges/offsite")
    assert all("steal" not in path for path in site.requests)


async def test_a_missing_page_reports_its_status(http_client):
    with pytest.raises(FetchError) as raised:
        await fetch_page(http_client, "https://www.hackerearth.com/lp/challenges/gone")
    assert raised.value.status_code == 404


async def test_feed_events_carry_their_key_and_time_zone(http_client):
    [event] = await fetch_feed(http_client)

    assert event.url == OLD_KEY
    assert event.timezone == "Canada/Pacific"
    assert event.ends_at.isoformat() == "2027-01-17T17:30:00+00:00"
    assert await resolve_url(http_client, event.url) == LP_URL


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"])
async def test_a_link_to_an_internal_address_is_never_requested(monkeypatch, address):
    async def resolve(host):
        return [address]

    def handle(request):
        raise AssertionError("must not be requested")

    monkeypatch.setattr(fetching, "_resolve_host", resolve)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(FetchError, match="not a public website"):
            await fetch_page(client, "https://events.example.org/hack", any_host=True)


async def test_a_hand_added_external_page_is_fetched_from_the_checked_address(monkeypatch):
    async def resolve(host):
        return ["93.184.216.34"]

    def handle(request):
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "events.example.org"
        return httpx.Response(200, text="<p>Hack</p>", headers={"content-type": "text/html"})

    monkeypatch.setattr(fetching, "_resolve_host", resolve)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        page = await fetch_page(client, "https://events.example.org/hack", any_host=True)

    assert page.final_url == "https://events.example.org/hack"


async def test_a_compressed_reply_from_another_website_is_refused(monkeypatch):
    async def resolve(host):
        return ["93.184.216.34"]

    def handle(request):
        assert request.headers["accept-encoding"] == "identity"
        headers = {"content-type": "text/html", "content-encoding": "gzip"}
        return httpx.Response(200, stream=httpx.ByteStream(b"x"), headers=headers)

    monkeypatch.setattr(fetching, "_resolve_host", resolve)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(FetchError, match="compressed"):
            await fetch_page(client, "https://events.example.org/hack", any_host=True)


async def test_a_page_that_never_finishes_is_given_up(monkeypatch):
    async def handle(request):
        await asyncio.sleep(5)

    monkeypatch.setattr(fetching, "_TOTAL_SECONDS", 0.05)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(FetchError, match="too long"):
            await fetch_page(client, LP_URL)


def test_an_event_page_drawn_in_the_browser_is_read_from_its_data():
    faq = "<p>Is it free? Yes.</p>"
    payload = (
        f'58:T{len(faq):x},{faq}47:{{"initialEventData":{{"title":"Demo Hack","faq":"$58"}}}}\n'
    )
    html = f"<script>self.__next_f.push([1,{json.dumps(payload)}])</script>"

    text = next_event_text(html)

    assert "# Demo Hack" in text
    assert "Is it free? Yes." in text
    assert next_event_text("<p>An ordinary page</p>") is None

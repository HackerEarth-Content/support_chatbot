"""Tests for challenge link rules and fetching through the fake hackerearth.com."""

import pytest

from challenge_pipeline.fetching import (
    ChallengeUrlError,
    FetchError,
    challenge_url,
    fetch_feed,
    fetch_page,
    resolve_url,
)
from tests.challenge_pipeline.conftest import LP_URL

OLD_KEY = "https://www.hackerearth.com/challenges/hackathon/contextcon-remember-everything"


@pytest.mark.parametrize(
    ("link", "key"),
    [
        (LP_URL, LP_URL),
        ("HTTP://hackerearth.com/LP/challenges/contextcon/?ref=mail#faq", LP_URL),
        (OLD_KEY + "/", OLD_KEY),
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
    with pytest.raises(FetchError, match=r"away from www\.hackerearth\.com"):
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

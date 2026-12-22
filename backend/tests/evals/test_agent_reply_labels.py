"""Tests for labelling golden questions from help-centre links in agents' replies."""

import json

import httpx

from evals.agent_reply_labels import (
    fetch_outgoing_email_bodies,
    linked_article_ids,
    normalise_url,
    resolve_canonical_urls,
)
from evals.golden_set import _HUBSPOT_BASE_URL


async def _no_sleep(seconds: float) -> None:
    return None


def test_linked_article_ids_normalises_and_ignores_unknown_links():
    article_id_by_url = {normalise_url("https://help.hackerearth.com/candidate-snapshots"): "11"}
    bodies = [
        '<a href="https://HELP.hackerearth.com/candidate-snapshots/?utm=x">here</a>.',
        "Also see https://help.hackerearth.com/candidate-snapshots. and "
        "https://help.hackerearth.com/hc/en-us/articles/123-old",
    ]

    assert linked_article_ids(bodies, article_id_by_url) == ["11"]


async def test_fetch_outgoing_email_bodies_keeps_only_agent_emails():
    def handler(request: httpx.Request) -> httpx.Response:
        if "associations" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"from": {"id": "t1"}, "to": [{"toObjectId": 1}, {"toObjectId": 2}]}
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "1",
                        "properties": {
                            "hs_email_direction": "INCOMING_EMAIL",
                            "hs_email_text": "user",
                        },
                    },
                    {
                        "id": "2",
                        "properties": {"hs_email_direction": "EMAIL", "hs_email_html": "agent"},
                    },
                ]
            },
        )

    async with httpx.AsyncClient(
        base_url=_HUBSPOT_BASE_URL, transport=httpx.MockTransport(handler)
    ) as http_client:
        bodies = await fetch_outgoing_email_bodies(http_client, ["t1"], sleep=_no_sleep)

    assert bodies == {"t1": ["agent"]}
    assert json.dumps(bodies)  # plain data, safe to keep in memory only


async def test_resolve_canonical_urls_maps_old_links_and_skips_tracking_links():
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        assert "authorization" not in request.headers  # public site: never send the HubSpot key
        return httpx.Response(
            200, text='<link rel="canonical" href="https://help.hackerearth.com/canceling-invites">'
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as help_centre_client:
        aliases = await resolve_canonical_urls(
            help_centre_client,
            {
                "help.hackerearth.com/hc/en-us/articles/1-canceling-invites",
                "help.hackerearth.com/_hcms/analytics/search/conversion",
            },
        )

    assert aliases == {
        "help.hackerearth.com/hc/en-us/articles/1-canceling-invites": (
            "help.hackerearth.com/canceling-invites"
        )
    }
    assert requested == ["/hc/en-us/articles/1-canceling-invites"]

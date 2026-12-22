"""Label the recruiter golden set from support agents' replies: the help-centre articles an agent
linked while resolving a ticket are that question's expected articles.

Offline evaluation tooling. Run from backend/ with `uv run python -m evals.agent_reply_labels`
after evals.golden_set. Needs the HubSpot `sales-email-read` scope. Only outgoing emails are read;
their text is scanned for help-centre links and never stored.

These are article-level, human-made labels. Questions whose replies link nothing keep empty
labels and are left to the Claude-assisted labelling step.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
from collections import defaultdict
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from core.config import settings
from core.database import db_manager
from core.http_retry import Sleep, request_json
from core.orm import KnowledgeBaseArticle, KnowledgeBaseSnapshot
from evals.golden_set import (
    _HUBSPOT_BASE_URL,
    _HUBSPOT_BATCH_SIZE,
    _REQUEST_TIMEOUT_SECONDS,
    write_jsonl,
)

_GOLDEN_SET_PATH = settings.DATA_DIR / "golden_set" / "recruiter_questions.jsonl"
_HELP_CENTRE_LINK = re.compile(r"https?://help\.hackerearth\.com/[^\s\"'<>)\]]*", re.IGNORECASE)
_OUTGOING_DIRECTIONS = frozenset({"EMAIL", "FORWARDED_EMAIL"})  # INCOMING_EMAIL is the user's
# Old help-centre URLs (/hc/en-us/articles/<id>-slug) still serve the article, with a canonical
# link to its current URL; tracking links like /_hcms/... are not articles.
_CANONICAL_LINK = re.compile(r'<link rel="canonical" href="([^"]+)"', re.IGNORECASE)
_NOT_AN_ARTICLE = re.compile(r"/_hcms/")


def normalise_url(url: str) -> str:
    parts = urlsplit(url.strip().rstrip(".,;:"))
    return f"{parts.netloc.lower()}{parts.path.rstrip('/').lower()}"


def linked_article_ids(email_bodies: list[str], article_id_by_url: dict[str, str]) -> list[str]:
    """Articles linked in the bodies, in first-seen order; unknown links are ignored."""
    article_ids = []
    for body in email_bodies:
        for link in _HELP_CENTRE_LINK.findall(body):
            article_id = article_id_by_url.get(normalise_url(link))
            if article_id and article_id not in article_ids:
                article_ids.append(article_id)
    return article_ids


async def resolve_canonical_urls(
    help_centre_client: httpx.AsyncClient, normalised_urls: set[str]
) -> dict[str, str]:
    """{old normalised url: canonical normalised url} for pages that declare a canonical link."""
    aliases = {}
    for url in sorted(normalised_urls):
        if _NOT_AN_ARTICLE.search(url):
            continue
        response = await help_centre_client.get(f"https://{url}")
        if response.is_success and (canonical := _CANONICAL_LINK.search(response.text)):
            aliases[url] = normalise_url(canonical.group(1))
    return aliases


async def fetch_outgoing_email_bodies(
    http_client: httpx.AsyncClient, ticket_ids: list[str], sleep: Sleep = asyncio.sleep
) -> dict[str, list[str]]:
    """{ticket_id: [body of each outgoing email]} via ticket→email associations."""
    email_ids_by_ticket: dict[str, list[str]] = defaultdict(list)
    for batch in itertools.batched(ticket_ids, _HUBSPOT_BATCH_SIZE, strict=False):
        response = await request_json(
            http_client,
            "POST",
            "crm/v4/associations/tickets/emails/batch/read",
            json={"inputs": [{"id": ticket_id} for ticket_id in batch]},
            sleep=sleep,
        )
        for association in response["results"]:
            email_ids_by_ticket[association["from"]["id"]] += [
                str(target["toObjectId"]) for target in association["to"]
            ]

    unique_email_ids = sorted({eid for ids in email_ids_by_ticket.values() for eid in ids})
    body_by_email: dict[str, str] = {}
    for batch in itertools.batched(unique_email_ids, _HUBSPOT_BATCH_SIZE, strict=False):
        response = await request_json(
            http_client,
            "POST",
            "crm/v3/objects/emails/batch/read",
            json={
                "properties": ["hs_email_direction", "hs_email_html", "hs_email_text"],
                "inputs": [{"id": email_id} for email_id in batch],
            },
            sleep=sleep,
        )
        for email in response["results"]:
            properties = email["properties"]
            if properties.get("hs_email_direction") in _OUTGOING_DIRECTIONS:
                body_by_email[email["id"]] = (properties.get("hs_email_html") or "") + (
                    properties.get("hs_email_text") or ""
                )

    return {
        ticket_id: [body_by_email[eid] for eid in email_ids if eid in body_by_email]
        for ticket_id, email_ids in email_ids_by_ticket.items()
    }


async def _load_article_id_by_url() -> dict[str, str]:
    await db_manager.initialize()
    try:
        async with db_manager.session_factory() as session:
            rows = await session.execute(
                select(KnowledgeBaseArticle.url, KnowledgeBaseArticle.article_id)
                .join(KnowledgeBaseSnapshot)
                .where(KnowledgeBaseSnapshot.is_active)
            )
            return {normalise_url(url): article_id for url, article_id in rows}
    finally:
        await db_manager.close()


async def label_from_agent_replies() -> dict:
    questions = [json.loads(line) for line in _GOLDEN_SET_PATH.read_text().splitlines()]
    article_id_by_url = await _load_article_id_by_url()
    async with httpx.AsyncClient(
        base_url=_HUBSPOT_BASE_URL,
        timeout=_REQUEST_TIMEOUT_SECONDS,
        headers={"Authorization": f"Bearer {settings.HUBSPOT_SERVICE_KEY}"},
    ) as http_client:
        bodies_by_ticket = await fetch_outgoing_email_bodies(
            http_client, [question["ticket_id"] for question in questions]
        )

    all_links = {
        normalise_url(link)
        for bodies in bodies_by_ticket.values()
        for body in bodies
        for link in _HELP_CENTRE_LINK.findall(body)
    }
    # No auth header here: this client only reads the public help centre.
    async with httpx.AsyncClient(
        timeout=_REQUEST_TIMEOUT_SECONDS, follow_redirects=True
    ) as help_centre_client:
        aliases = await resolve_canonical_urls(
            help_centre_client, all_links - article_id_by_url.keys()
        )
    article_id_by_url |= {
        old: article_id_by_url[canonical]
        for old, canonical in aliases.items()
        if canonical in article_id_by_url
    }

    links_seen = links_unmatched = 0
    for question in questions:
        bodies = bodies_by_ticket.get(question["ticket_id"], [])
        links = {normalise_url(link) for body in bodies for link in _HELP_CENTRE_LINK.findall(body)}
        links_seen += len(links)
        links_unmatched += len(links - article_id_by_url.keys())
        if article_ids := linked_article_ids(bodies, article_id_by_url):
            question["expected_article_ids"] = article_ids
            question["label_source"] = "agent_reply"
    write_jsonl(_GOLDEN_SET_PATH, questions)
    return {
        "questions": len(questions),
        "with_outgoing_replies": sum(bool(bodies) for bodies in bodies_by_ticket.values()),
        "labelled": sum(question.get("label_source") == "agent_reply" for question in questions),
        "distinct_links": links_seen,
        "links_not_in_current_kb": links_unmatched,
    }


if __name__ == "__main__":  # offline tool; never imported or run by the API
    print(json.dumps(asyncio.run(label_from_agent_replies()), indent=2))

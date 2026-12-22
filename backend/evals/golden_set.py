"""Build the recruiter golden set: real questions from resolved B2B-customer tickets, redacted.

Offline evaluation tooling: not part of the API and excluded from the Docker image. Run from
backend/ with `uv run python -m evals.golden_set`.

1. Ticket metadata comes from Ticket Hub's Postgres (read-only role, DATABASE_URL_READONLY):
   actionable, closed email/chat tickets tagged with a customer company.
2. That tag also covers candidates writing about a company's test, so a ticket counts as a
   recruiter's only when its HubSpot contacts write from a company domain (no free-mail,
   academic or HackerEarth addresses). Needs the `tickets` and `crm.objects.contacts.read`
   scopes. Emails are used for this check only and never stored.
3. Recruiter tickets are sampled per category, their descriptions (`content`, usually the first
   message) fetched, redacted and written to DATA_DIR/golden_set/recruiter_questions.jsonl.
   Labelling `expected_section_ids` is a separate step.
"""

from __future__ import annotations

import asyncio
import html
import itertools
import json
import random
import re
from collections import defaultdict
from operator import itemgetter
from pathlib import Path

import httpx
import psycopg
from psycopg.rows import dict_row

from core.config import settings
from core.http_retry import Sleep, request_json
from services.redaction import redact

_SAMPLE_SIZE = 200
_SAMPLING_SEED = 20261214  # fixed so the same tickets are drawn on every run
_MIN_STRATUM_SIZE = 5  # smaller categories are noise for a 200-question set
_MIN_PER_STRATUM = 2
_MIN_QUESTION_CHARACTERS = 20
_HUBSPOT_BASE_URL = "https://api.hubapi.com/"
_HUBSPOT_BATCH_SIZE = 100  # HubSpot batch-read limit
_REQUEST_TIMEOUT_SECONDS = 60

_ELIGIBLE_TICKETS_SQL = """
    SELECT ticket_id, subject, primary_category, sub_category, module, resolution_bucket,
           source_type
    FROM tickets
    WHERE actionable
      AND closed_at IS NOT NULL
      AND primary_category IS NOT NULL
      -- Flagged actionable but carry no usable question (seen in the 2026-12-14 sample).
      AND primary_category NOT IN ('Not Actionable', 'No Information Received', 'Spam')
      AND source_type IN ('EMAIL', 'CHAT')
      AND customer_name IS NOT NULL
"""

_FREE_MAIL_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "outlook.com",
        "outlook.in", "hotmail.com", "live.com", "msn.com", "icloud.com", "me.com", "aol.com",
        "rediffmail.com", "protonmail.com", "proton.me", "zohomail.in", "zohomail.com",
        "yandex.com", "gmx.com", "mail.com",
    }
)  # fmt: skip
_ACADEMIC_DOMAIN = re.compile(r"(?:^|\.)(?:edu|ac)(?:\.[a-z]{2})?$|college|universit|institute")
_INTERNAL_DOMAIN = "hackerearth.com"

_HTML_TAG = re.compile(r"<[^>]+>")
_BLANK_RUNS = re.compile(r"[ \t]+|\n{3,}")
# Where the user's own text ends: a quoted earlier email or a mailing-list footer.
_QUOTED_OR_FOOTER = re.compile(
    r"(?im)^[ \t]*(?:on .{5,160}wrote:|from:|-+ ?original message|>|to unsubscribe)"
)


async def load_eligible_tickets(readonly_database_url: str) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(
        readonly_database_url,
        prepare_threshold=None,
        options="-c default_transaction_read_only=on",
        row_factory=dict_row,
    ) as connection:
        cursor = await connection.execute(_ELIGIBLE_TICKETS_SQL)
        return await cursor.fetchall()


def email_domain_kind(email: str) -> str:
    """ "company", "personal", "academic", "internal" or "unknown"."""
    domain = email.rpartition("@")[2].strip().lower()
    if not domain:
        return "unknown"
    if domain == _INTERNAL_DOMAIN or domain.endswith(f".{_INTERNAL_DOMAIN}"):
        return "internal"
    if domain in _FREE_MAIL_DOMAINS:
        return "personal"
    if _ACADEMIC_DOMAIN.search(domain):
        return "academic"
    return "company"


def is_recruiter_ticket(contact_emails: list[str]) -> bool:
    kinds = {email_domain_kind(email) for email in contact_emails}
    return "company" in kinds and not kinds & {"personal", "academic"}


async def fetch_contact_emails_by_ticket(
    http_client: httpx.AsyncClient, ticket_ids: list[str], sleep: Sleep = asyncio.sleep
) -> dict[str, list[str]]:
    """{ticket_id: [contact email, ...]} via the ticket→contact associations."""
    contact_ids_by_ticket: dict[str, list[str]] = {}
    for batch in itertools.batched(ticket_ids, _HUBSPOT_BATCH_SIZE, strict=False):
        response = await request_json(
            http_client,
            "POST",
            "crm/v4/associations/tickets/contacts/batch/read",
            json={"inputs": [{"id": ticket_id} for ticket_id in batch]},
            sleep=sleep,
        )
        for association in response["results"]:
            contact_ids_by_ticket[association["from"]["id"]] = [
                str(target["toObjectId"]) for target in association["to"]
            ]

    unique_contact_ids = sorted({cid for ids in contact_ids_by_ticket.values() for cid in ids})
    email_by_contact: dict[str, str] = {}
    for batch in itertools.batched(unique_contact_ids, _HUBSPOT_BATCH_SIZE, strict=False):
        response = await request_json(
            http_client,
            "POST",
            "crm/v3/objects/contacts/batch/read",
            json={"properties": ["email"], "inputs": [{"id": cid} for cid in batch]},
            sleep=sleep,
        )
        for contact in response["results"]:
            if email := contact["properties"].get("email"):
                email_by_contact[contact["id"]] = email

    return {
        ticket_id: [email_by_contact[cid] for cid in contact_ids if cid in email_by_contact]
        for ticket_id, contact_ids in contact_ids_by_ticket.items()
    }


def stratified_sample(tickets: list[dict], sample_size: int, seed: int) -> list[dict]:
    """Proportional per category, at least _MIN_PER_STRATUM each; tiny categories skipped."""
    tickets_by_stratum: dict[str, list[dict]] = defaultdict(list)
    for ticket in tickets:
        tickets_by_stratum[ticket["primary_category"]].append(ticket)

    random_generator = random.Random(seed)
    sample = []
    for stratum in sorted(tickets_by_stratum):
        members = sorted(tickets_by_stratum[stratum], key=itemgetter("ticket_id"))
        if len(members) < _MIN_STRATUM_SIZE:
            continue
        quota = max(_MIN_PER_STRATUM, round(sample_size * len(members) / len(tickets)))
        sample.extend(random_generator.sample(members, min(quota, len(members))))
    return sample


async def fetch_ticket_contents(
    http_client: httpx.AsyncClient, ticket_ids: list[str], sleep: Sleep = asyncio.sleep
) -> dict[str, str]:
    """{ticket_id: content} via HubSpot batch read; tickets without content are omitted."""
    contents = {}
    for batch in itertools.batched(ticket_ids, _HUBSPOT_BATCH_SIZE, strict=False):
        response = await request_json(
            http_client,
            "POST",
            "crm/v3/objects/tickets/batch/read",
            json={"properties": ["content"], "inputs": [{"id": ticket_id} for ticket_id in batch]},
            sleep=sleep,
        )
        for ticket in response["results"]:
            if content := ticket["properties"].get("content"):
                contents[ticket["id"]] = content
    return contents


def html_to_text(content: str) -> str:
    # shortcut: tag stripping only; enough for ticket bodies, not for KB articles.
    text = html.unescape(_HTML_TAG.sub(" ", content.replace("<br>", "\n")))
    return _BLANK_RUNS.sub(lambda match: "\n\n" if "\n" in match.group() else " ", text).strip()


def first_message_only(text: str) -> str:
    quoted_or_footer = _QUOTED_OR_FOOTER.search(text)
    return text[: quoted_or_footer.start()].strip() if quoted_or_footer else text


def to_golden_question(ticket: dict, content: str) -> dict | None:
    question = redact(first_message_only(html_to_text(content)))
    if len(question) < _MIN_QUESTION_CHARACTERS:
        return None
    return {
        "ticket_id": ticket["ticket_id"],
        "question": question,
        "subject": redact(ticket["subject"] or ""),
        "category": ticket["primary_category"],
        "sub_category": ticket["sub_category"],
        "module": ticket["module"],
        "audience": "recruiter",
        "channel": ticket["source_type"].lower(),
        # Frontline-resolved tickets are ones the bot should answer; the rest it should hand off.
        "expected_behaviour": "answer" if ticket["resolution_bucket"] == "Support" else "escalate",
        "expected_section_ids": [],  # filled in by labelling
    }


def write_jsonl(path: Path, records: list[dict]) -> None:
    """Write to a temporary file, then rename: a failed run never leaves a partial set."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".partial")
    temporary_path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)
    )
    temporary_path.replace(path)


async def build_golden_set() -> dict:
    if not settings.DATABASE_URL_READONLY:
        raise RuntimeError("DATABASE_URL_READONLY is not set in backend/.env")

    customer_tickets = await load_eligible_tickets(settings.DATABASE_URL_READONLY)
    async with httpx.AsyncClient(
        base_url=_HUBSPOT_BASE_URL,
        timeout=_REQUEST_TIMEOUT_SECONDS,
        headers={"Authorization": f"Bearer {settings.HUBSPOT_SERVICE_KEY}"},
    ) as http_client:
        emails_by_ticket = await fetch_contact_emails_by_ticket(
            http_client, [ticket["ticket_id"] for ticket in customer_tickets]
        )
        recruiter_tickets = [
            ticket
            for ticket in customer_tickets
            if is_recruiter_ticket(emails_by_ticket.get(ticket["ticket_id"], []))
        ]
        sampled_tickets = stratified_sample(recruiter_tickets, _SAMPLE_SIZE, _SAMPLING_SEED)
        contents = await fetch_ticket_contents(
            http_client, [ticket["ticket_id"] for ticket in sampled_tickets]
        )

    questions = [
        question
        for ticket in sampled_tickets
        if (content := contents.get(ticket["ticket_id"]))
        and (question := to_golden_question(ticket, content))
    ]
    output_path = settings.DATA_DIR / "golden_set" / "recruiter_questions.jsonl"
    write_jsonl(output_path, questions)
    return {
        "customer_tagged_tickets": len(customer_tickets),
        "recruiter_tickets": len(recruiter_tickets),
        "sampled": len(sampled_tickets),
        "with_content": len(contents),
        "questions_written": len(questions),
        "to_escalate": sum(question["expected_behaviour"] == "escalate" for question in questions),
        "output": str(output_path),
    }


if __name__ == "__main__":  # offline tool; never imported or run by the API
    print(json.dumps(asyncio.run(build_golden_set()), indent=2))

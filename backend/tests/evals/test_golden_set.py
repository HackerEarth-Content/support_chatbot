"""Tests for recruiter golden-set building: recruiter filter, sampling, fetch, cleaning."""

import json

import httpx

from evals.golden_set import (
    _HUBSPOT_BASE_URL,
    email_domain_kind,
    fetch_contact_emails_by_ticket,
    fetch_ticket_contents,
    first_message_only,
    html_to_text,
    is_recruiter_ticket,
    stratified_sample,
    to_golden_question,
)


def _ticket(ticket_id: int, category: str) -> dict:
    return {
        "ticket_id": str(ticket_id),
        "subject": "Cannot start test",
        "primary_category": category,
        "sub_category": None,
        "module": "Assessment",
        "resolution_bucket": "Support",
        "source_type": "EMAIL",
    }


async def _no_sleep(seconds: float) -> None:
    return None


def test_stratified_sample_is_proportional_deterministic_and_skips_tiny_strata():
    tickets = (
        [_ticket(index, "Test Access") for index in range(80)]
        + [_ticket(100 + index, "Invites") for index in range(20)]
        + [_ticket(200 + index, "Rare") for index in range(4)]
    )

    sample = stratified_sample(tickets, sample_size=10, seed=1)

    categories = [ticket["primary_category"] for ticket in sample]
    assert categories.count("Test Access") == 8
    assert categories.count("Invites") == 2
    assert "Rare" not in categories
    assert sample == stratified_sample(tickets, sample_size=10, seed=1)


async def test_fetch_ticket_contents_batches_and_skips_empty_content():
    request_sizes = []

    def handler(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["inputs"]
        request_sizes.append(len(inputs))
        results = [
            {"id": item["id"], "properties": {"content": "" if item["id"] == "0" else "Help"}}
            for item in inputs
        ]
        return httpx.Response(200, json={"results": results})

    async with httpx.AsyncClient(
        base_url=_HUBSPOT_BASE_URL, transport=httpx.MockTransport(handler)
    ) as http_client:
        contents = await fetch_ticket_contents(
            http_client, [str(index) for index in range(150)], sleep=_no_sleep
        )

    assert request_sizes == [100, 50]
    assert len(contents) == 149
    assert "0" not in contents


def test_html_to_text_strips_tags_and_entities():
    assert html_to_text("<p>Can&#39;t log in</p><br><div>Please   help</div>") == (
        "Can't log in \n Please help"
    )


def test_to_golden_question_redacts_and_drops_empty_questions():
    ticket = _ticket(1, "Test Access") | {"resolution_bucket": "Engineering"}

    question = to_golden_question(ticket, "My login priya@example.com fails on the test page")

    assert question["question"] == "My login <EMAIL> fails on the test page"
    assert question["expected_behaviour"] == "escalate"
    assert question["audience"] == "recruiter"
    assert to_golden_question(ticket, "<p>thanks</p>") is None


def test_first_message_only_drops_quoted_thread_and_footer():
    text = "I cannot submit my code.\n\nOn Tue, 6 Oct 2026, 6:33 am Support wrote:\n> earlier reply"

    assert first_message_only(text) == "I cannot submit my code."
    assert first_message_only("Help please\nTo unsubscribe from this group") == "Help please"


def test_email_domain_kind_and_recruiter_rule():
    assert email_domain_kind("hr@acme.io") == "company"
    assert email_domain_kind("someone@Gmail.com") == "personal"
    assert email_domain_kind("student@iitb.ac.in") == "academic"
    assert email_domain_kind("tpo@abc-college.org") == "academic"
    assert email_domain_kind("agent@hackerearth.com") == "internal"
    assert is_recruiter_ticket(["hr@acme.io", "agent@hackerearth.com"])
    assert not is_recruiter_ticket(["hr@acme.io", "candidate@gmail.com"])  # mixed: unsure, skip
    assert not is_recruiter_ticket(["agent@hackerearth.com"])
    assert not is_recruiter_ticket([])


async def test_fetch_contact_emails_by_ticket_joins_associations_and_contacts():
    def handler(request: httpx.Request) -> httpx.Response:
        if "associations" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"from": {"id": "t1"}, "to": [{"toObjectId": 11}, {"toObjectId": 12}]},
                        {"from": {"id": "t2"}, "to": [{"toObjectId": 11}]},
                    ]
                },
            )
        requested = [item["id"] for item in json.loads(request.content)["inputs"]]
        assert requested == ["11", "12"]  # each contact read once
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id": "11", "properties": {"email": "hr@acme.io"}},
                    {"id": "12", "properties": {"email": None}},
                ]
            },
        )

    async with httpx.AsyncClient(
        base_url=_HUBSPOT_BASE_URL, transport=httpx.MockTransport(handler)
    ) as http_client:
        emails = await fetch_contact_emails_by_ticket(http_client, ["t1", "t2"], sleep=_no_sleep)

    assert emails == {"t1": ["hr@acme.io"], "t2": ["hr@acme.io"]}

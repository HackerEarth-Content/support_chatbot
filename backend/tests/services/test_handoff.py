"""A confirmed handoff becomes one HubSpot ticket, linked to the customer's contact."""

import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from core.auth import Caller
from core.config import settings
from core.orm import Channel, Conversation, Handoff, HandoffTrigger, Message, Persona, ServiceMode
from services import handoff, service_mode

_CALLER = Caller("e" * 64, Persona.RECRUITER, Channel.PLATFORM, "acme", email="ravi@acme.com")


async def _conversation(session_factory):
    async with session_factory() as session, session.begin():
        conversation = Conversation(
            persona=Persona.RECRUITER,
            channel=Channel.PLATFORM,
            tenant_id="acme",
            user_hash="e" * 64,
            prompt_version="test",
        )
        session.add(conversation)
        await session.flush()
        session.add(
            Message(conversation_id=conversation.id, role="user", text_redacted="Invites bounce")
        )
    return conversation


def _hubspot(requests, ticket_status=201):
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append((request.url.path, json.loads(request.content)))
        if request.url.path.endswith("/contacts/search"):
            return httpx.Response(200, json={"results": [{"id": "901"}]})
        return httpx.Response(ticket_status, json={"id": "5551"})

    return httpx.AsyncClient(base_url="https://hubspot.test", transport=httpx.MockTransport(handle))


@pytest.fixture(autouse=True)
def _tickets_key(monkeypatch):
    monkeypatch.setattr(settings, "HUBSPOT_TICKETS_KEY", "test-key")


async def test_confirmed_handoff_creates_one_linked_ticket(session_factory):
    conversation = await _conversation(session_factory)
    requests = []
    summary = "Invites bounce for acme. Call me on +91 98450 12345."

    first = await handoff.create_ticket(
        session_factory, conversation.id, _CALLER, summary, _hubspot(requests)
    )
    again = await handoff.create_ticket(
        session_factory, conversation.id, _CALLER, summary, _hubspot(requests)
    )

    assert first == ("5551", True) and again == ("5551", False)
    assert [path for path, _ in requests] == [
        "/crm/v3/objects/contacts/search",
        "/crm/v3/objects/tickets",
    ]  # nothing sent the second time
    ticket = requests[1][1]
    assert ticket["associations"][0]["to"] == {"id": "901"}
    assert "user: Invites bounce" in ticket["properties"]["content"]
    async with session_factory() as session:
        stored = await session.get(Conversation, conversation.id)
    assert stored.handoff_ticket_id == "5551"
    assert "98450" not in stored.handoff_summary  # the stored copy is redacted


async def test_failed_ticket_is_reported_and_can_be_retried(session_factory):
    conversation = await _conversation(session_factory)
    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(
            session_factory, conversation.id, _CALLER, "Help", _hubspot([], ticket_status=500)
        )
    async with session_factory() as session:
        assert (await session.get(Conversation, conversation.id)).handoff_ticket_id is None


async def test_handoff_needs_the_tickets_key(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "HUBSPOT_TICKETS_KEY", "")
    conversation = await _conversation(session_factory)
    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(session_factory, conversation.id, _CALLER, "Help")


@pytest.mark.parametrize(
    "text",
    [
        "Can I talk to a human?",
        "please connect me with your support team",
        "I want to raise a ticket",
        "Is there a real person I can speak to",
        "escalate this to someone",
    ],
)
def test_requests_for_a_person_are_caught(text):
    assert handoff.asks_for_person(text)


@pytest.mark.parametrize(
    "text",
    [
        "How do I reset my password?",
        "When does the hackathon end?",
        "Can my team have 5 people?",
        "The support article about webcams didn't help",
    ],
)
def test_ordinary_questions_are_left_to_the_bot(text):
    assert not handoff.asks_for_person(text)


def test_the_rule_needs_either_a_request_for_a_person_or_a_staff_only_action():
    assert handoff.rule_trigger(True, "ok") == "asked_for_human"
    assert handoff.rule_trigger(False, "account_specific") == "action_request"
    assert handoff.rule_trigger(False, "ok") is None
    assert handoff.rule_trigger(False, None) is None  # guard down: the bot answers as before


_CANDIDATE = Caller("c" * 64, Persona.COMMUNITY, Channel.COMMUNITY_PAGE, None)


async def _candidate_conversation(session_factory):
    async with session_factory() as session, session.begin():
        conversation = Conversation(
            persona=Persona.COMMUNITY,
            channel=Channel.COMMUNITY_PAGE,
            user_hash="c" * 64,
            prompt_version="test",
        )
        session.add(conversation)
    return conversation


async def _handoff_rows(session_factory):
    async with session_factory() as session:
        return (await session.scalars(select(Handoff).order_by(Handoff.id))).all()


async def test_a_candidate_ticket_carries_their_reply_address_and_stores_no_text(session_factory):
    conversation = await _candidate_conversation(session_factory)
    await handoff.record_offer(
        session_factory,
        conversation_id=conversation.id,
        turn_id=None,
        persona=Persona.COMMUNITY,
        trigger=HandoffTrigger.ACTION_REQUEST,
        topic="test_access",
        challenge_id=None,
    )
    await handoff.mark_drafted(session_factory, conversation.id, _CANDIDATE)
    requests = []

    def no_contact(request: httpx.Request) -> httpx.Response:
        requests.append((request.url.path, json.loads(request.content)))
        if request.url.path.endswith("/contacts/search"):
            return httpx.Response(200, json={"results": []})
        return httpx.Response(201, json={"id": "7001"})

    hubspot = httpx.AsyncClient(
        base_url="https://h.test", transport=httpx.MockTransport(no_contact)
    )
    transcript = handoff.community_transcript(
        [("user", "Please extend my test", []), ("assistant", handoff.HANDOFF_REPLY, [])]
    )

    ticket = await handoff.create_ticket(
        session_factory,
        conversation.id,
        _CANDIDATE,
        "Candidate needs more time on their test.",
        hubspot,
        transcript=transcript,
        contact_email="asha@example.com",
    )

    assert ticket == ("7001", True)
    content = requests[-1][1]["properties"]["content"]
    assert content.startswith(
        "Candidate chat handoff. Reply to: asha@example.com (typed by the user, not verified)."
    )
    # A typed address never looks up or links a CRM contact.
    assert [path for path, _ in requests] == ["/crm/v3/objects/tickets"]
    assert "associations" not in requests[-1][1]
    assert "user: Please extend my test" in content
    async with session_factory() as session:
        stored = await session.get(Conversation, conversation.id)
    assert stored.handoff_ticket_id == "7001" and stored.handoff_summary is None
    [row] = await _handoff_rows(session_factory)
    assert (row.trigger, row.status, row.ticket_id) == ("action_request", "ticket_created", "7001")
    assert row.drafted_at is not None


async def test_a_press_of_the_button_is_counted_and_a_failure_is_recorded(session_factory):
    conversation = await _candidate_conversation(session_factory)

    await handoff.mark_drafted(session_factory, conversation.id, _CANDIDATE)
    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(
            session_factory,
            conversation.id,
            _CANDIDATE,
            "Help",
            _hubspot([], ticket_status=500),
            transcript="",
            contact_email="asha@example.com",
        )

    [row] = await _handoff_rows(session_factory)
    assert (row.trigger, row.status, row.ticket_id) == ("user_button", "failed", None)


async def test_the_report_counts_offers_forms_and_tickets(session_factory):
    conversation = await _candidate_conversation(session_factory)
    for trigger in (HandoffTrigger.NO_ANSWER, HandoffTrigger.ASKED_FOR_HUMAN):
        await handoff.record_offer(
            session_factory,
            conversation_id=conversation.id,
            turn_id=None,
            persona=Persona.COMMUNITY,
            trigger=trigger,
            topic="contests_events",
            challenge_id=None,
        )
    await handoff.create_ticket(
        session_factory,
        conversation.id,
        _CANDIDATE,
        "Help",
        _hubspot([]),
        transcript="",
        contact_email="asha@example.com",
    )

    async with session_factory() as session:
        report = await handoff.report(session, days=7)

    assert (report["offered"], report["tickets"], report["conversations"]) == (2, 1, 1)
    assert report["ticket_rate_pct"] == 100.0
    by_trigger = {group["trigger"]: group for group in report["by_trigger"]}
    assert by_trigger["asked_for_human"]["tickets"] == 1  # the newest open offer got the ticket
    assert by_trigger["no_answer"]["tickets"] == 0
    assert report["by_topic"][0] == {
        "topic": "contests_events",
        "offered": 2,
        "drafted": 1,
        "tickets": 1,
        "failed": 0,
    }
    assert report["recent"][0]["status"] == "ticket_created"


async def test_sending_without_hubspot_configured_counts_as_a_failed_ticket(
    session_factory, monkeypatch
):
    monkeypatch.setattr(settings, "HUBSPOT_TICKETS_KEY", "")
    conversation = await _candidate_conversation(session_factory)

    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(
            session_factory, conversation.id, _CANDIDATE, "Help", contact_email="a@b.co"
        )

    [row] = await _handoff_rows(session_factory)
    assert row.status == "failed"


async def test_no_note_is_drafted_by_the_model_when_the_kill_switch_is_on(
    session_factory, monkeypatch
):
    async def off(_):
        return SimpleNamespace(mode=ServiceMode.OFF)

    monkeypatch.setattr(service_mode, "current_state", off)
    client = None  # any model call would fail on this

    note = await handoff.draft_summary(
        session_factory, client, uuid4(), _CANDIDATE, transcript="user: help"
    )

    assert note is None

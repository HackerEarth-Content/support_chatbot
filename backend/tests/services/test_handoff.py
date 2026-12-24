"""A confirmed handoff becomes one HubSpot ticket."""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from email_validator import EmailNotValidError
from sqlalchemy import select

from core.auth import Caller
from core.config import settings
from core.orm import Conversation, Handoff, HandoffTrigger, Message, ServiceMode
from services import handoff, service_mode
from services.erasure import erase_user

_CALLER = Caller("e" * 64)
_EMAIL = "asha@example.com"


async def _conversation(session_factory):
    async with session_factory() as session, session.begin():
        conversation = Conversation(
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
        return httpx.Response(ticket_status, json={"id": "5551"})

    return httpx.AsyncClient(base_url="https://hubspot.test", transport=httpx.MockTransport(handle))


@pytest.fixture(autouse=True)
def _tickets_key(monkeypatch):
    monkeypatch.setattr(settings, "HUBSPOT_TICKETS_WRITE_KEY", "test-key")


async def test_confirmed_handoff_creates_one_ticket(session_factory):
    conversation = await _conversation(session_factory)
    requests = []

    async def send():
        return await handoff.create_ticket(
            session_factory,
            conversation.id,
            _CALLER,
            _hubspot(requests),
            contact_email=_EMAIL,
            test_reference="Juspay Round 2",
            details="The link says expired",
        )

    assert await send() == ("5551", True) and await send() == ("5551", False)
    # one request: nothing sent the second time, and a typed address looks up no CRM contact
    assert [path for path, _ in requests] == ["/crm/v3/objects/tickets"]
    ticket = requests[0][1]
    assert "associations" not in ticket
    assert ticket["properties"]["hs_pipeline"] == settings.SUPPORT_PIPELINE_ID
    content = ticket["properties"]["content"]
    assert content.startswith(
        f"Candidate chat handoff. Reply to: {_EMAIL} (typed by the user, not verified)."
    )
    assert "Test or event: Juspay Round 2" in content and "user: Invites bounce" in content
    assert ticket["properties"]["subject"].endswith("Juspay Round 2 - The link says expired")
    async with session_factory() as session:
        stored = await session.get(Conversation, conversation.id)
    assert stored.handoff_ticket_id == "5551"
    assert stored.ended_at is not None and stored.outcome == "escalated"


@pytest.mark.parametrize("status", [200, 500])
async def test_the_note_is_added_to_the_ticket_and_stored_redacted(
    session_factory, monkeypatch, status
):
    async def note(*_):
        return "Needs:\n- Call +91 98450 12345"

    monkeypatch.setattr(handoff, "draft_summary", note)
    conversation = await _conversation(session_factory)
    requests = []

    await handoff.add_note(  # a failed update is logged, not raised: the ticket stands
        session_factory,
        None,
        conversation.id,
        _CALLER,
        "5551",
        handoff.ticket_intro(_EMAIL),
        _hubspot(requests, ticket_status=status),
    )

    [(path, body)] = requests
    content = body["properties"]["content"]
    assert path == "/crm/v3/objects/tickets/5551"
    assert _EMAIL in content and "Needs:" in content and "user: Invites bounce" in content
    async with session_factory() as session:
        stored = await session.get(Conversation, conversation.id)
    assert "98450" not in stored.handoff_summary


async def test_failed_ticket_is_reported_and_can_be_retried(session_factory):
    conversation = await _conversation(session_factory)
    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(
            session_factory,
            conversation.id,
            _CALLER,
            _hubspot([], ticket_status=500),
            contact_email=_EMAIL,
        )
    async with session_factory() as session:
        assert (await session.get(Conversation, conversation.id)).handoff_ticket_id is None


async def test_handoff_needs_the_tickets_key(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "HUBSPOT_TICKETS_WRITE_KEY", "")
    conversation = await _conversation(session_factory)
    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(session_factory, conversation.id, _CALLER, contact_email=_EMAIL)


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


async def _empty_conversation(session_factory):
    async with session_factory() as session, session.begin():
        conversation = Conversation(user_hash="e" * 64, prompt_version="test")
        session.add(conversation)
    return conversation


async def _handoff_rows(session_factory):
    async with session_factory() as session:
        return (await session.scalars(select(Handoff).order_by(Handoff.id))).all()


async def test_the_funnel_row_follows_an_offer_to_its_ticket(session_factory):
    conversation = await _empty_conversation(session_factory)
    await handoff.record_offer(
        session_factory,
        conversation_id=conversation.id,
        turn_id=None,
        trigger=HandoffTrigger.ACTION_REQUEST,
        topic="test_access",
        challenge_id=None,
    )
    await handoff.mark_drafted(session_factory, conversation.id, _CALLER)

    await handoff.create_ticket(
        session_factory, conversation.id, _CALLER, _hubspot([]), contact_email=_EMAIL
    )

    [row] = await _handoff_rows(session_factory)
    assert (row.trigger, row.status, row.ticket_id) == ("action_request", "ticket_created", "5551")
    assert row.drafted_at is not None


async def test_a_press_of_the_button_is_counted_and_a_failure_is_recorded(session_factory):
    conversation = await _empty_conversation(session_factory)

    await handoff.mark_drafted(session_factory, conversation.id, _CALLER)
    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(
            session_factory,
            conversation.id,
            _CALLER,
            _hubspot([], ticket_status=500),
            contact_email=_EMAIL,
        )

    [row] = await _handoff_rows(session_factory)
    assert (row.trigger, row.status, row.ticket_id) == ("user_button", "failed", None)


async def test_the_report_counts_offers_forms_and_tickets(session_factory):
    conversation = await _empty_conversation(session_factory)
    for trigger in (HandoffTrigger.NO_ANSWER, HandoffTrigger.ASKED_FOR_HUMAN):
        await handoff.record_offer(
            session_factory,
            conversation_id=conversation.id,
            turn_id=None,
            trigger=trigger,
            topic="contests_events",
            challenge_id=None,
        )
    await handoff.create_ticket(
        session_factory,
        conversation.id,
        _CALLER,
        _hubspot([]),
        contact_email=_EMAIL,
    )

    async with session_factory() as session:
        report = await handoff.report(session, days=7)

    assert (report["offered"], report["tickets"], report["conversations"]) == (2, 1, 1)
    assert report["ticket_rate_pct"] == 100.0
    by_trigger = {group["trigger"]: group for group in report["by_trigger"]}
    assert by_trigger["asked_for_human"]["tickets"] == 1  # the newest open offer got the ticket
    assert by_trigger["no_answer"]["tickets"] == 0
    # Split by why: the person asked (needs staff) or the bot had no answer.
    assert {g["topic"] for g in report["about_staff"]} == {"contests_events"}
    assert (
        sum(g["offered"] for g in report["about_unanswered"] + report["about_staff"])
        == report["offered"]
    )


async def test_sending_without_hubspot_configured_counts_as_a_failed_ticket(
    session_factory, monkeypatch
):
    monkeypatch.setattr(settings, "HUBSPOT_TICKETS_WRITE_KEY", "")
    conversation = await _empty_conversation(session_factory)

    with pytest.raises(handoff.HandoffUnavailableError):
        await handoff.create_ticket(
            session_factory, conversation.id, _CALLER, contact_email="a@b.co"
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

    note = await handoff.draft_summary(session_factory, client, uuid4(), _CALLER)

    assert note is None


def _flaky_hubspot(paths, tickets, create_status):
    """Creates the ticket even when it answers with an error, as a timed-out request can."""

    def handle(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/search"):
            results = [{"id": "7", "properties": {"content": content}} for content in tickets]
            return httpx.Response(200, json={"results": results})
        if create_status < 400 or create_status >= 500:
            tickets.append(json.loads(request.content)["properties"]["content"])
        return httpx.Response(create_status, json={"id": "7"})

    return httpx.AsyncClient(base_url="https://hubspot.test", transport=httpx.MockTransport(handle))


async def _send(session_factory, conversation, http):
    return await handoff.create_ticket(
        session_factory, conversation.id, _CALLER, http, contact_email=_EMAIL
    )


async def _end_claim(session_factory, conversation):
    async with session_factory() as session, session.begin():
        stored = await session.get(Conversation, conversation.id)
        stored.handoff_claimed_until = None


async def test_an_unconfirmed_ticket_is_found_instead_of_created_again(session_factory):
    conversation = await _conversation(session_factory)
    paths, tickets = [], []
    with pytest.raises(handoff.HandoffUnavailableError):
        await _send(session_factory, conversation, _flaky_hubspot(paths, tickets, 500))
    with pytest.raises(handoff.HandoffInProgressError):  # too soon to be searchable
        await _send(session_factory, conversation, _flaky_hubspot(paths, tickets, 201))
    await _end_claim(session_factory, conversation)

    result = await _send(session_factory, conversation, _flaky_hubspot(paths, tickets, 201))

    assert result == ("7", True) and len(tickets) == 1
    assert paths == ["/crm/v3/objects/tickets", "/crm/v3/objects/tickets/search"]


async def test_a_refused_ticket_is_retried_at_once(session_factory):
    conversation = await _conversation(session_factory)
    paths, tickets = [], []
    with pytest.raises(handoff.HandoffUnavailableError):
        await _send(session_factory, conversation, _flaky_hubspot(paths, tickets, 400))

    await _send(session_factory, conversation, _flaky_hubspot(paths, tickets, 201))

    assert paths == ["/crm/v3/objects/tickets"] * 2


async def test_a_slow_hubspot_is_given_up_on_and_checked_before_the_next_create(
    session_factory, monkeypatch
):
    monkeypatch.setattr(handoff, "_TICKET_SECONDS", 0.05)
    conversation = await _conversation(session_factory)

    async def slow(request):
        await asyncio.sleep(5)

    http = httpx.AsyncClient(base_url="https://hubspot.test", transport=httpx.MockTransport(slow))
    with pytest.raises(handoff.HandoffUnavailableError):
        await _send(session_factory, conversation, http)

    async with session_factory() as session:
        stored = await session.get(Conversation, conversation.id)
    assert stored.handoff_unconfirmed_since is not None


async def test_no_ticket_is_created_without_a_pipeline(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "SUPPORT_PIPELINE_ID", "")
    conversation = await _conversation(session_factory)
    requests = []

    with pytest.raises(handoff.HandoffUnavailableError):
        await _send(session_factory, conversation, _hubspot(requests))

    assert requests == []


@pytest.mark.parametrize("status", [201, 500])
async def test_data_erased_while_hubspot_answers_leaves_nothing_behind(session_factory, status):
    conversation = await _conversation(session_factory)

    async def erase_then_answer(request):
        await erase_user(session_factory, _CALLER.user_hash)
        return httpx.Response(status, json={"id": "9"})

    http = httpx.AsyncClient(
        base_url="https://hubspot.test", transport=httpx.MockTransport(erase_then_answer)
    )
    if status == 201:
        assert await _send(session_factory, conversation, http) == ("9", False)
    else:
        with pytest.raises(handoff.HandoffUnavailableError):
            await _send(session_factory, conversation, http)

    assert await _handoff_rows(session_factory) == []


@pytest.mark.parametrize("deliverable", [True, False])
async def test_an_address_must_be_able_to_receive_mail(monkeypatch, deliverable):
    def check(address, **options):
        assert options["check_deliverability"]
        if not deliverable:
            raise EmailNotValidError("no mail server")

    monkeypatch.setattr(handoff, "validate_email", check)

    assert await handoff.can_receive_mail("asha@gmial.test") is deliverable


async def test_the_note_is_written_from_the_form_without_the_email(session_factory, monkeypatch):
    seen = []

    async def haiku(*args):
        seen.append(args[5])
        return None

    async def normal(_):
        return SimpleNamespace(mode=ServiceMode.NORMAL)

    monkeypatch.setattr(handoff, "ask_haiku", haiku)
    monkeypatch.setattr(service_mode, "current_state", normal)
    conversation = await _conversation(session_factory)
    intro = handoff.ticket_intro(_EMAIL, "Demo test", "The link says expired")

    await handoff.add_note(session_factory, None, conversation.id, _CALLER, "1", intro)

    assert "The link says expired" in seen[0] and _EMAIL not in seen[0]

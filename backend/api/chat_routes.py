"""Chat API for the support widget.

POST /v1/conversations                            start a conversation           -> 201
GET  /v1/conversations/banners                    notices to show above the chat
GET  /v1/conversations/{id}/messages              transcript (customers only)
POST /v1/conversations/{id}/messages              send a message {text, screenshot?}; reply
                                                  streams as SSE
GET  /v1/conversations/{id}/turns/{turn_id}/events
                                                  resume a dropped reply (customers only),
                                                  from the Last-Event-ID header or ?after=
PUT  /v1/conversations/{id}/turns/{turn_id}/feedback   thumbs on a reply {rating, comment?} -> 204
PUT  /v1/conversations/{id}/resolution            "Did this solve your issue?" {resolved}  -> 204
POST /v1/conversations/{id}/handoff/draft         note for the support agent, to confirm
                                                  -> {summary, email_required}
POST /v1/conversations/{id}/handoff               HubSpot ticket from the confirmed note
                                                  {summary, contact_email if required}
                                                  -> 201 {ticket_id}; again -> 200, same ticket

SSE events (each with an `id`): metadata {conversation_id, turn_id, resumable},
status {tool}, text {delta}, sources [...], done {message_id, flags}, error {message};
": keep-alive" comments every 15 s. The widget must use a fetch-based SSE client (e.g.
@microsoft/fetch-event-source), because native EventSource cannot POST or send a bearer token.

Every route: bearer token (core/auth.py), then a rate limit (services/rate_limit.py). A
conversation is visible only to the user who started it; others get 404.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from anthropic import AsyncAnthropic
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import Caller
from core.config import settings
from core.database import db_manager, get_session
from core.orm import Message, Turn, TurnStatus
from services import chat, feedback, handoff, ops, runtime_settings, screenshots, turn_stream
from services.kb_view import KnowledgeBaseView, get_knowledge_base_view
from services.rate_limit import rate_limited
from services.turn_stream import follow_turn, start_turn_stream

router = APIRouter(prefix="/v1/conversations", tags=["chat"])

MAX_MESSAGE_CHARACTERS = 2000
_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class ConversationCreated(BaseModel):
    id: UUID
    resumable: bool  # false for community users: no transcript, no resume


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)
    # Optional PNG, JPEG or WebP, base64; at most SCREENSHOT_MAX_BYTES once decoded.
    screenshot: str | None = Field(default=None, max_length=7_000_000)
    # IANA zone from the browser (e.g. "Asia/Kolkata"), so the bot can say what "now" is for them.
    timezone: str | None = Field(default=None, max_length=64)
    # The page the widget is open on; only matched against tracked event links, never fetched.
    page_url: str | None = Field(default=None, max_length=2048)

    @field_validator("timezone")
    @classmethod
    def drop_unknown_timezone(cls, timezone: str | None) -> str | None:
        """An unknown zone is dropped, not rejected: the reply still works, in UTC."""
        if not timezone:
            return None
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):  # ValueError: malformed keys like "../x"
            return None
        return timezone

    @field_validator("text")
    @classmethod
    def strip_control_characters(cls, text: str) -> str:
        cleaned = "".join(c for c in text if c in "\n\t" or c.isprintable()).strip()
        if not cleaned:
            raise ValueError("message is empty")
        return cleaned


class MessageOut(BaseModel):
    id: int
    role: str
    text: str
    cited_article_ids: list[str]
    created_at: datetime


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def _require_view(session: AsyncSession) -> KnowledgeBaseView:
    view = await get_knowledge_base_view(session)
    if view is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Knowledge base not ready")
    return view


def _require_client(request: Request) -> AsyncAnthropic:
    client = getattr(request.app.state, "anthropic", None)
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chat is not configured")
    return client


def _require_customer(caller: Caller) -> None:
    if not caller.is_customer:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not available for community users")


async def _own_conversation(session: AsyncSession, conversation_id: UUID, caller: Caller):
    conversation = await chat.get_own_conversation(session, conversation_id, caller)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return conversation


class AnswerFeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=1000)  # kept for customers only


class ResolutionIn(BaseModel):
    resolved: bool  # "Did this solve your issue?"


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_conversation(
    caller: Annotated[Caller, Depends(rate_limited("conversation"))], session: SessionDep
) -> ConversationCreated:
    view = await _require_view(session)
    conversation = await chat.create_conversation(session, caller, view.snapshot_id)
    await session.commit()
    return ConversationCreated(id=conversation.id, resumable=caller.is_customer)


class BannerOut(BaseModel):
    id: int
    body: str


@router.get("/banners")
async def list_banners(
    caller: Annotated[Caller, Depends(rate_limited("read"))], session: SessionDep
) -> list[BannerOut]:
    """Pinned notices the support team chose to show every user; independent of the model, so
    they also appear in search-only and off mode."""
    notices = await ops.active_banners(session, caller.persona)
    return [BannerOut(id=n.id, body=n.body) for n in notices]


@router.get("/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID,
    caller: Annotated[Caller, Depends(rate_limited("read"))],
    session: SessionDep,
) -> list[MessageOut]:
    _require_customer(caller)
    await _own_conversation(session, conversation_id, caller)
    rows = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.id)
    )
    return [
        MessageOut(
            id=row.id,
            role=row.role,
            text=row.text_redacted,
            cited_article_ids=row.cited_article_ids,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post("/{conversation_id}/messages")
async def send_message(
    conversation_id: UUID,
    message: MessageIn,
    caller: Annotated[Caller, Depends(rate_limited("message"))],
    session: SessionDep,
    request: Request,
) -> StreamingResponse:
    client = _require_client(request)
    conversation = await _own_conversation(session, conversation_id, caller)
    screenshot = None
    if message.screenshot:
        try:
            screenshot = await asyncio.to_thread(screenshots.decode, message.screenshot)
        except screenshots.InvalidScreenshotError as error:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    if conversation.ended_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conversation has ended")
    await runtime_settings.refresh(session)
    if await chat.count_user_turns(session, conversation_id) >= runtime_settings.get(
        "MAX_USER_TURNS_PER_CONVERSATION"
    ):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Conversation turn limit reached")
    with turn_stream.admission(settings.MAX_RUNNING_TURNS_PER_PROCESS) as admitted:
        if not admitted:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Too many replies running, please retry",
                headers={"Retry-After": "5"},
            )
        view = await _require_view(session)
        turn = await chat.start_turn(session, conversation, caller, message.timezone)
        await session.commit()
        factory = db_manager.session_factory
        start_turn_stream(
            factory,
            turn.id,
            conversation.id,
            chat.run_turn(
                factory,
                client,
                view,
                conversation,
                caller,
                message.text,
                turn.id,
                screenshot,
                user_timezone=message.timezone,
                page_url=message.page_url,
            ),
            resumable=caller.is_customer,
        )
    return StreamingResponse(
        follow_turn(factory, turn.id, cancel_on_disconnect=not caller.is_customer),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.get("/{conversation_id}/turns/{turn_id}/events")
async def resume_turn(
    conversation_id: UUID,
    turn_id: UUID,
    caller: Annotated[Caller, Depends(rate_limited("read"))],
    session: SessionDep,
    last_event_id: Annotated[str | None, Header()] = None,
    after: Annotated[int | None, Query(ge=0)] = None,
) -> StreamingResponse:
    _require_customer(caller)
    await _own_conversation(session, conversation_id, caller)
    turn = await session.scalar(
        select(Turn).where(Turn.id == turn_id, Turn.conversation_id == conversation_id)
    )
    if turn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    if after is None:
        after = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
    return StreamingResponse(
        follow_turn(db_manager.session_factory, turn_id, after),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.put("/{conversation_id}/turns/{turn_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def rate_reply(
    conversation_id: UUID,
    turn_id: UUID,
    body: AnswerFeedbackIn,
    caller: Annotated[Caller, Depends(rate_limited("feedback"))],
    session: SessionDep,
) -> None:
    """Thumbs up/down on one reply; sending again replaces the earlier rating."""
    await _own_conversation(session, conversation_id, caller)
    turn_status = await session.scalar(
        select(Turn.status).where(Turn.id == turn_id, Turn.conversation_id == conversation_id)
    )
    if turn_status is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    if turn_status == TurnStatus.RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Reply still running")
    await feedback.rate_answer(
        session, caller, conversation_id, turn_id, body.rating == "up", body.comment
    )
    await session.commit()


@router.put("/{conversation_id}/resolution", status_code=status.HTTP_204_NO_CONTENT)
async def record_resolution(
    conversation_id: UUID,
    body: ResolutionIn,
    caller: Annotated[Caller, Depends(rate_limited("feedback"))],
    session: SessionDep,
) -> None:
    """The user's answer to "Did this solve your issue?": the only source of the resolved rate.
    One answer per conversation; a second one is refused (409) and the first stands."""
    await _own_conversation(session, conversation_id, caller)
    if not await feedback.record_resolution(session, conversation_id, body.resolved):
        raise HTTPException(status.HTTP_409_CONFLICT, "This conversation was already reviewed")
    await session.commit()


# --- Handoff to a human (services/handoff.py) -------------------------------------------------


class HandoffDraft(BaseModel):
    summary: str | None  # None: the user writes their own
    # True when the sign-in token carries no email: the form must ask where support can reply.
    email_required: bool


class HandoffIn(BaseModel):
    summary: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)  # as confirmed
    # Only used when the token has no email; goes to the ticket, never stored here.
    contact_email: EmailStr | None = None


class HandoffOut(BaseModel):
    ticket_id: str


async def _candidate_transcript(conversation_id: UUID, caller) -> str | None:
    """Candidates' recent turns (kept in memory only); None for customers (read from the DB)."""
    if caller.is_customer:
        return None
    return handoff.community_transcript(await chat.COMMUNITY_CONTEXT.get(conversation_id))


@router.post("/{conversation_id}/handoff/draft")
async def draft_handoff(
    conversation_id: UUID,
    caller: Annotated[Caller, Depends(rate_limited("feedback"))],
    session: SessionDep,
    request: Request,
) -> HandoffDraft:
    """A note for the support agent, for the user to check before anything is sent."""
    client = _require_client(request)
    await _own_conversation(session, conversation_id, caller)
    await session.close()  # the model call can take seconds; don't hold a pool connection
    await handoff.mark_drafted(db_manager.session_factory, conversation_id, caller)
    summary = await handoff.draft_summary(
        db_manager.session_factory,
        client,
        conversation_id,
        caller,
        transcript=await _candidate_transcript(conversation_id, caller),
    )
    return HandoffDraft(summary=summary, email_required=caller.email is None)


@router.post("/{conversation_id}/handoff", status_code=status.HTTP_201_CREATED)
async def confirm_handoff(
    conversation_id: UUID,
    body: HandoffIn,
    caller: Annotated[Caller, Depends(rate_limited("feedback"))],
    session: SessionDep,
    response: Response,
) -> HandoffOut:
    """Creates the HubSpot ticket from the confirmed note. Repeating it returns the same ticket
    (200)."""
    await _own_conversation(session, conversation_id, caller)
    await session.close()
    if caller.email is None and body.contact_email is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Give an email so the support team can reply"
        )
    try:
        ticket_id, created = await handoff.create_ticket(
            db_manager.session_factory,
            conversation_id,
            caller,
            body.summary,
            transcript=await _candidate_transcript(conversation_id, caller),
            contact_email=body.contact_email,
        )
    except handoff.HandoffUnavailableError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Could not reach the support team, please retry or contact HackerEarth support",
            headers={"Retry-After": "30"},
        ) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return HandoffOut(ticket_id=ticket_id)

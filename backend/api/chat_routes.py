"""Chat API for the support widget.

POST /v1/conversations                            start a conversation           -> 201
GET  /v1/conversations/banners                    notices to show above the chat
GET  /v1/conversations/{id}/messages              transcript
POST /v1/conversations/{id}/messages              send a message {text, screenshot?}; reply
                                                  streams as SSE
GET  /v1/conversations/{id}/turns/{turn_id}/events
                                                  resume a dropped reply,
                                                  from the Last-Event-ID header or ?after=
PUT  /v1/conversations/{id}/turns/{turn_id}/feedback   thumbs on a reply {rating, comment?} -> 204
PUT  /v1/conversations/{id}/resolution            "Did this solve your issue?" {resolved}  -> 204
POST /v1/conversations/{id}/handoff/form          the user opened the form    -> {test_reference}
POST /v1/conversations/{id}/handoff               HubSpot ticket {contact_email, test_reference?,
                                                  details?}
                                                  -> 201 {ticket_id}; again -> 200, same ticket
GET  /v1/conversations/{id}/jobs/{job_id}         sending answers 202 {job_id} when slow; poll here

SSE events (each with an `id`): metadata {conversation_id, turn_id},
status {tool}, text {delta}, sources [...], done {message_id, flags}, error {message};
": keep-alive" comments every 15 s. The widget must use a fetch-based SSE client (e.g.
@microsoft/fetch-event-source), because native EventSource cannot POST or send a bearer token.

Every route: bearer session token (POST /v1/session), then a rate limit (services/rate_limit.py). A
conversation is visible only to the user who started it; others get 404.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from anthropic import AsyncAnthropic
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import Caller
from core.config import settings
from core.database import db_manager, get_session
from core.orm import Message, Turn, TurnStatus
from services import (
    background,
    chat,
    feedback,
    handoff,
    ops,
    runtime_settings,
    screenshots,
    turn_stream,
)
from services.kb_view import KnowledgeBaseView, get_knowledge_base_view
from services.rate_limit import rate_limited
from services.turn_stream import follow_turn, start_turn_stream

router = APIRouter(prefix="/v1/conversations", tags=["chat"])

MAX_MESSAGE_CHARACTERS = 2000
MIN_DETAILS_CHARACTERS = 10  # asked only when there is no chat to send
_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class ConversationCreated(BaseModel):
    id: UUID


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARACTERS)
    # Optional PNG, JPEG or WebP, base64; at most SCREENSHOT_MAX_BYTES once decoded.
    screenshot: str | None = Field(default=None, max_length=7_000_000)
    # IANA zone from the browser (e.g. "Asia/Kolkata"), so the bot can say what "now" is for them.
    timezone: str | None = Field(default=None, max_length=64)
    # The page the widget is open on; only matched against tracked event links, never fetched.
    page_url: str | None = Field(default=None, max_length=2048)
    # Made by the client per message; resending it follows the first reply.
    client_message_id: UUID | None = None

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


def _follow(turn_id: UUID, after: int = 0) -> StreamingResponse:
    return StreamingResponse(
        follow_turn(db_manager.session_factory, turn_id, after),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


def _require_client(request: Request) -> AsyncAnthropic:
    client = getattr(request.app.state, "anthropic", None)
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chat is not configured")
    return client


async def _own_conversation(session: AsyncSession, conversation_id: UUID, caller: Caller):
    conversation = await chat.get_own_conversation(session, conversation_id, caller)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return conversation


class AnswerFeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=1000)


class ResolutionIn(BaseModel):
    resolved: bool  # "Did this solve your issue?"


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_conversation(
    caller: Annotated[Caller, Depends(rate_limited("conversation"))], session: SessionDep
) -> ConversationCreated:
    view = await _require_view(session)
    conversation = await chat.create_conversation(session, caller, view.snapshot_id)
    await session.commit()
    return ConversationCreated(id=conversation.id)


class BannerOut(BaseModel):
    id: int
    body: str


@router.get("/banners")
async def list_banners(
    caller: Annotated[Caller, Depends(rate_limited("read"))], session: SessionDep
) -> list[BannerOut]:
    """Pinned notices the support team chose to show every user; independent of the model, so
    they also appear in search-only and off mode."""
    notices = await ops.active_banners(session)
    return [BannerOut(id=n.id, body=n.body) for n in notices]


@router.get("/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID,
    caller: Annotated[Caller, Depends(rate_limited("read"))],
    session: SessionDep,
) -> list[MessageOut]:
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
    # Before the limits below: the first send may be what used the last of them.
    if sent := await chat.find_turn(session, conversation_id, message.client_message_id):
        return _follow(sent)
    screenshot = None
    await runtime_settings.refresh(session)
    if message.screenshot:
        if not runtime_settings.enabled("SCREENSHOTS_ENABLED"):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Screenshots are switched off, please describe the problem instead",
            )
        if await chat.count_images(session, conversation_id) >= runtime_settings.get(
            "MAX_IMAGES_PER_CONVERSATION"
        ):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Image limit reached")
        try:
            screenshot = await asyncio.to_thread(screenshots.decode, message.screenshot)
        except screenshots.InvalidScreenshotError as error:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    if conversation.ended_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conversation has ended")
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
        turn_id, created = await chat.start_turn(
            session, conversation, caller, message.timezone, message.client_message_id
        )
        await session.commit()
        if not created:
            return _follow(turn_id)
        factory = db_manager.session_factory
        start_turn_stream(
            factory,
            turn_id,
            conversation.id,
            chat.run_turn(
                factory,
                client,
                view,
                conversation,
                caller,
                message.text,
                turn_id,
                screenshot,
                user_timezone=message.timezone,
                page_url=message.page_url,
            ),
        )
    return _follow(turn_id)


@router.get("/{conversation_id}/turns/{turn_id}/events")
async def resume_turn(
    conversation_id: UUID,
    turn_id: UUID,
    caller: Annotated[Caller, Depends(rate_limited("read"))],
    session: SessionDep,
    last_event_id: Annotated[str | None, Header()] = None,
    after: Annotated[int | None, Query(ge=0)] = None,
) -> StreamingResponse:
    await _own_conversation(session, conversation_id, caller)
    turn = await session.scalar(
        select(Turn).where(Turn.id == turn_id, Turn.conversation_id == conversation_id)
    )
    if turn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    if after is None:
        after = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
    return _follow(turn_id, after)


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


class HandoffForm(BaseModel):
    test_reference: str  # the event the chat was about, to fill the form in; "" if unknown


class HandoffIn(BaseModel):
    # Where support replies. This and the fields below go to the ticket, never stored here.
    contact_email: EmailStr
    test_reference: str = Field("", max_length=300)  # test or event name, or test link
    details: str = Field("", max_length=500)


class HandoffOut(BaseModel):
    ticket_id: str


async def _require_details(session: AsyncSession, conversation_id: UUID, details: str) -> None:
    """Without a chat, what the candidate typed is all support gets."""
    if len(details.strip()) >= MIN_DETAILS_CHARACTERS:
        return
    query = select(Message.id).where(Message.conversation_id == conversation_id).limit(1)
    if await session.scalar(query) is None:
        # 400, not 422: the widget reads 422 as a refused email address.
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Describe what went wrong in at least {MIN_DETAILS_CHARACTERS} characters",
        )


async def _require_handoff(session: AsyncSession) -> None:
    await runtime_settings.refresh(session)
    if not runtime_settings.enabled("HANDOFF_ENABLED"):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Sending to support from the chat is off, please contact HackerEarth support",
        )


@router.post("/{conversation_id}/handoff/form", response_model=HandoffForm)
async def open_handoff_form(
    conversation_id: UUID,
    caller: Annotated[Caller, Depends(rate_limited("feedback"))],
    session: SessionDep,
) -> HandoffForm:
    """Records that the user opened the form. No model call: the note is written after Send."""
    await _require_handoff(session)
    await _own_conversation(session, conversation_id, caller)
    await session.close()
    factory = db_manager.session_factory
    return HandoffForm(test_reference=await handoff.mark_drafted(factory, conversation_id, caller))


@router.post(
    "/{conversation_id}/handoff", status_code=status.HTTP_201_CREATED, response_model=HandoffOut
)
async def confirm_handoff(
    conversation_id: UUID,
    body: HandoffIn,
    caller: Annotated[Caller, Depends(rate_limited("draft"))],  # it calls a model
    session: SessionDep,
    request: Request,
) -> Any:
    """Creates the HubSpot ticket, then adds the agent's note to it in the background.
    Repeating it returns the same ticket (200)."""
    client = _require_client(request)
    await _require_handoff(session)
    await _own_conversation(session, conversation_id, caller)
    await _require_details(session, conversation_id, body.details)
    await session.close()
    factory = db_manager.session_factory

    async def work() -> JSONResponse:
        if not await handoff.can_receive_mail(body.contact_email):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "This email address cannot receive mail"
            )
        try:
            ticket_id, created = await handoff.create_ticket(
                factory,
                conversation_id,
                caller,
                contact_email=body.contact_email,
                test_reference=body.test_reference.strip(),
                details=body.details.strip(),
            )
        except handoff.HandoffUnavailableError:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Could not reach the support team, please retry or contact HackerEarth support",
                headers={"Retry-After": "30"},
            ) from None
        if created:
            intro = handoff.ticket_intro(
                body.contact_email, body.test_reference.strip(), body.details.strip()
            )
            background.spawn(
                lambda: handoff.add_note(factory, client, conversation_id, caller, ticket_id, intro)
            )
        return JSONResponse(
            {"ticket_id": ticket_id},
            status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    return await background.run(str(conversation_id), work, key="ticket")


@router.get("/{conversation_id}/jobs/{job_id}")
async def get_job(
    conversation_id: UUID,
    job_id: str,
    caller: Annotated[Caller, Depends(rate_limited("read"))],
    session: SessionDep,
) -> Any:
    await _own_conversation(session, conversation_id, caller)
    await session.close()
    return await background.poll(str(conversation_id), job_id)

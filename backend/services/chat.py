"""Chat turns: guards, persistence and telemetry around the agent.

run_turn yields (event, data) pairs; services/turn_stream.py turns them into server-sent events.

User and assistant messages are stored redacted (purged after TRANSCRIPT_RETENTION_DAYS), so a
reload keeps the chat, a dropped reply can be resumed and support can read what went wrong.
Screenshots are used for one reply and never stored.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncIterator
from contextlib import aclosing
from decimal import Decimal
from uuid import UUID

import anthropic
import structlog
from anthropic import AsyncAnthropic
from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.auth import Caller
from core.config import settings
from core.orm import (
    Conversation,
    ConversationOutcome,
    HandoffTrigger,
    LlmCall,
    LlmCallPurpose,
    Message,
    MessageRole,
    SecurityAction,
    SecurityCategory,
    SecurityEvent,
    ServiceMode,
    ToolCall,
    Turn,
    TurnOutcome,
    TurnStatus,
)
from services import (
    challenges,
    handoff,
    history_summary,
    input_guard,
    ops,
    output_guard,
    runtime_settings,
    service_mode,
)
from services.agent import (
    PROMPT_VERSION,
    SUPPORT_POLICIES,
    LlmCallRecord,
    TextDelta,
    ToolStatus,
    TurnResult,
    conversation_messages,
    format_sections,
    stream_agent_turn,
)
from services.kb_view import KnowledgeBaseView
from services.pricing import cost_usd
from services.redaction import aredact
from services.screenshots import Screenshot

logger = structlog.get_logger(__name__)

_HISTORY_MESSAGES = history_summary.HISTORY_MESSAGES  # older ones: summarised
_DEGRADED_LINKS = 3
_USER_LOCK_SPACE = 1  # first key of the per-user advisory lock
_MAX_STORED_ARGUMENT_CHARACTERS = 2000
_MAX_EXCERPT_CHARACTERS = 500
WITHHELD_INTRO = (
    "Please raise a support ticket so the team can confirm this and sort it out at the "
    "earliest. These articles may help in the meantime:\n\n"
)
DEGRADED_INTRO = (
    "I'm having trouble answering right now. These help-centre articles may help, "
    "or you can contact HackerEarth support:\n\n"
)


async def create_conversation(
    session: AsyncSession, caller: Caller, kb_snapshot_id: int
) -> Conversation:
    conversation = Conversation(
        user_hash=caller.user_hash,
        kb_snapshot_id=kb_snapshot_id,
        prompt_version=PROMPT_VERSION,
    )
    session.add(conversation)
    await session.flush()
    return conversation


async def get_own_conversation(
    session: AsyncSession, conversation_id: UUID, caller: Caller
) -> Conversation | None:
    """The conversation only if the caller started it: no cross-user access."""
    return await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.user_hash == caller.user_hash
        )
    )


async def count_user_turns(session: AsyncSession, conversation_id: UUID) -> int:
    return await session.scalar(
        select(func.count()).select_from(Turn).where(Turn.conversation_id == conversation_id)
    )


async def count_images(session: AsyncSession, conversation_id: UUID) -> int:
    """Replies that had a screenshot, refused ones included."""
    return await session.scalar(
        select(func.count())
        .select_from(Turn)
        .where(Turn.conversation_id == conversation_id, Turn.flags.contains(["screenshot"]))
    )


async def _with_limit(
    session_factory: async_sessionmaker[AsyncSession], conversation_id: UUID, flags: list[str]
) -> list[str]:
    """Told with the last reply that fits, so no message is typed only to be refused."""
    async with session_factory() as session:
        turns = await count_user_turns(session, conversation_id)
        # This reply's own flags are not on its turn yet.
        images = await count_images(session, conversation_id) if "screenshot" in flags else 0
    if turns >= runtime_settings.get("MAX_USER_TURNS_PER_CONVERSATION"):
        flags = [*flags, "limit_reached"]
    limit = runtime_settings.get("MAX_IMAGES_PER_CONVERSATION")
    if "screenshot" in flags and images + 1 >= limit:
        flags = [*flags, f"images_full:{limit}"]
    return flags


async def find_turn(
    session: AsyncSession, conversation_id: UUID, client_message_id: UUID | None
) -> UUID | None:
    """The reply already started for this message, if the client is sending it again."""
    if client_message_id is None:
        return None
    return await session.scalar(
        select(Turn.id).where(
            Turn.conversation_id == conversation_id, Turn.client_message_id == client_message_id
        )
    )


async def start_turn(
    session: AsyncSession,
    conversation: Conversation,
    caller: Caller,
    user_timezone: str | None = None,
    client_message_id: UUID | None = None,
) -> tuple[UUID, bool]:
    """Claims the conversation for one reply; returns (turn id, created). 429 if the user already
    has too many replies running anywhere; 409 if this conversation already has one (the unique
    index decides)."""
    # Held until commit: one user's simultaneous messages are counted one after another.
    await session.execute(
        select(func.pg_advisory_xact_lock(_USER_LOCK_SPACE, func.hashtext(caller.user_hash)))
    )
    if existing := await find_turn(session, conversation.id, client_message_id):
        return existing, False
    running = await session.scalar(
        select(func.count())
        .select_from(Turn)
        .where(Turn.user_hash == caller.user_hash, Turn.status == TurnStatus.RUNNING)
    )
    if running >= runtime_settings.get("MAX_RUNNING_TURNS_PER_USER"):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many replies in progress")
    turn = Turn(
        conversation_id=conversation.id,
        user_hash=caller.user_hash,
        user_timezone=user_timezone,
        client_message_id=client_message_id,
    )
    session.add(turn)
    try:
        await session.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "A reply is already in progress") from None
    return turn.id, True


def cited_article_ids(
    view: KnowledgeBaseView, read_ids: list[str], earlier_cited: set[str], answer: str
) -> list[str]:
    """Articles linked in the answer that were read this turn or cited earlier in the
    conversation (a follow-up may rely on an article read in a previous turn)."""
    allowed = {view.sections[sid]["article_id"] for sid in read_ids} | earlier_cited
    cited = []
    for row in view.sections.values():
        if row["article_id"] in allowed and row["article_id"] not in cited and row["url"] in answer:
            cited.append(row["article_id"])
    return cited


def _article_links(view: KnowledgeBaseView, section_ids: list[str]) -> str:
    links, seen = [], set()
    for sid in section_ids:
        row = view.sections[sid]
        if row["url"] not in seen:
            seen.add(row["url"])
            links.append(f"- [{row['title']}]({row['url']})")
    return "\n".join(links[:_DEGRADED_LINKS])


def degraded_answer(view: KnowledgeBaseView, user_text: str) -> str:
    return DEGRADED_INTRO + _article_links(view, view.bm25.search(user_text, _DEGRADED_LINKS * 3))


def withheld_answer(view: KnowledgeBaseView, read_ids: list[str], user_text: str) -> str:
    """A high-risk answer that failed the grounding check is replaced, not shown."""
    links = _article_links(view, read_ids or view.bm25.search(user_text, _DEGRADED_LINKS * 3))
    return WITHHELD_INTRO + links


async def _stored_arguments(arguments: dict) -> dict:
    text = await aredact(json.dumps(arguments, ensure_ascii=False, default=str))
    if len(text) > _MAX_STORED_ARGUMENT_CHARACTERS:
        return {"truncated": text[:_MAX_STORED_ARGUMENT_CHARACTERS]}
    return json.loads(text)


async def run_turn(
    session_factory: async_sessionmaker[AsyncSession],
    client: AsyncAnthropic,
    view: KnowledgeBaseView,
    conversation: Conversation,
    caller: Caller,
    user_text: str,
    turn_id: UUID | None = None,
    screenshot: Screenshot | None = None,
    user_timezone: str | None = None,
    page_url: str | None = None,
) -> AsyncIterator[tuple[str, dict | list]]:
    """Events: `status` {tool} while it reads the help centre, `text` {delta}…, then
    `sources` […], then `done` {message_id, flags}."""
    async with session_factory() as session, session.begin():
        stored = (
            await session.execute(
                select(Message.role, Message.text_redacted, Message.cited_article_ids)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(_HISTORY_MESSAGES)
            )
        ).all()
        earlier_events = dict(
            (
                await session.execute(
                    select(SecurityEvent.category, func.count())
                    .where(SecurityEvent.conversation_id == conversation.id)
                    .group_by(SecurityEvent.category)
                )
            ).all()
        )
        notices = await ops.active_notices(session)
        live_challenges = await challenges.load_live_challenges(session)
        earlier_summary = await session.scalar(
            select(Conversation.history_summary).where(Conversation.id == conversation.id)
        )
        session.add(
            Message(
                conversation_id=conversation.id,
                role=MessageRole.USER,
                text_redacted=await aredact(user_text),
            )
        )
    state = await service_mode.current_state(session_factory)
    if state.mode != ServiceMode.NORMAL:  # kill switch or spend cap: no model calls at all
        async for event in _reply_without_models(
            session_factory, view, conversation, caller, user_text, turn_id, state
        ):
            yield event
        return
    history = [(role, text) for role, text, _ in reversed(stored)]
    earlier_cited = {article_id for _, _, cited in stored for article_id in cited}
    messages = conversation_messages([*history, (MessageRole.USER, user_text)])
    image = screenshot.content_block() if screenshot else None
    if image:  # the models see it with this message only; later turns get the text
        messages[-1]["content"] = [image, {"type": "text", "text": messages[-1]["content"]}]
    guard_task = asyncio.create_task(
        input_guard.classify(
            client,
            user_hash=caller.user_hash,
            earlier_user_messages=[text for role, text in history if role == MessageRole.USER],
            message=user_text,
            image=image,
        )
    )
    stream_filter = output_guard.StreamFilter(settings.PROMPT_CANARY)

    result: TurnResult | None = None
    verdict: input_guard.GuardVerdict | None = None
    grounding: output_guard.GroundingVerdict | None = None
    shown: list[str] = []  # exactly what the user saw; this is what gets stored
    held: list[str] = []  # high-risk answers wait here for the grounding check
    flags: list[str] = ["screenshot"] if screenshot else []
    security: tuple[SecurityCategory, int] | None = None
    agent_calls: list[LlmCallRecord] = []  # filled as calls finish, even if the turn is cut off
    # Rules, not the model, decide when a message goes straight to support (services/handoff.py).
    asked_for_person = handoff.asks_for_person(user_text)
    handoff_trigger: HandoffTrigger | None = None
    page_challenge_id = challenges.challenge_for_page(live_challenges, page_url)
    try:
        agent = stream_agent_turn(
            client,
            view,
            model=settings.AGENT_MODEL,
            effort=settings.AGENT_EFFORT,
            user_hash=caller.user_hash,
            conversation=messages,
            max_tool_rounds=settings.MAX_TOOL_ROUNDS_PER_TURN,
            speed=settings.AGENT_SPEED,
            canary=settings.PROMPT_CANARY,
            lookup_model=settings.AGENT_LOOKUP_MODEL or None,
            llm_calls=agent_calls,
            notices=notices,
            earlier_summary=earlier_summary or "",
            user_timezone=user_timezone,
            challenges=live_challenges,
            page_challenge_id=page_challenge_id,
        )
        if asked_for_person:
            verdict = await guard_task  # no answer is written, so the agent never starts
        else:
            async with aclosing(agent):
                async for event in agent:
                    if verdict is None:
                        # The agent's first event takes longer than the guard, so this rarely waits.
                        verdict = await guard_task
                        if verdict.block or _guard_failed_closed(verdict):
                            break  # closing the agent cancels its stream
                    if isinstance(event, TextDelta):
                        safe = stream_filter.feed(event.text)
                        if stream_filter.leaked:
                            break
                        if safe and verdict.high_risk:
                            held.append(safe)
                        elif safe:
                            shown.append(safe)
                            yield ("text", {"delta": safe})
                    elif isinstance(event, ToolStatus):
                        yield ("status", {"tool": event.tool_name})
                    else:
                        result = event
        if verdict is None:
            verdict = await guard_task
        if verdict.block:
            result, held = None, []
            reply = _blocked_reply(verdict, earlier_events, flags)
            if verdict.block.security_category:
                security = (verdict.block.security_category, verdict.block.severity)
        elif _guard_failed_closed(verdict):
            logger.warning("input_guard_failed_closed", conversation_id=str(conversation.id))
            result, held = None, []
            flags.append("failed_closed")
            reply = degraded_answer(view, user_text)
        elif stream_filter.leaked:
            logger.error("prompt_canary_leaked", conversation_id=str(conversation.id))
            result, held = None, []
            reply = ("\n\n" if shown else "") + output_guard.CANARY_REPLY
            security = (SecurityCategory.CANARY_LEAK, 1)
        elif asked_for_person:  # they asked for a person: no answer stands in the way
            result, held = None, []
            if runtime_settings.enabled("HANDOFF_ENABLED"):
                handoff_trigger = HandoffTrigger.ASKED_FOR_HUMAN
                flags.append(f"handoff:{handoff_trigger}")
                reply = handoff.HANDOFF_REPLY
            else:
                reply = handoff.HANDOFF_OFF_REPLY
        else:
            tail = stream_filter.flush()  # the last words, held back until the end
            if verdict.high_risk:
                held.append(tail)
            reply = "" if verdict.high_risk else tail
            answer = "".join(shown + held) + reply
            sources = _grounding_sources(view, result, earlier_cited)
            if result and result.challenge_text:
                sources += f"\n\n[Event details]\n{result.challenge_text}"
            if (
                result
                and not result.refused
                and answer.strip()
                and (
                    verdict.high_risk
                    or (sources and random.random() < runtime_settings.get("GROUNDING_SAMPLE_RATE"))
                )
            ):
                grounding = await output_guard.check_grounding(
                    client,
                    user_hash=caller.user_hash,
                    question=user_text,
                    answer=answer,
                    sources=_notice_sources(notices) + sources + _POLICY_SOURCE,
                )
            unverified = grounding and grounding.grounded is None and _failing_closed()
            if verdict.high_risk and grounding and (grounding.grounded is False or unverified):
                if unverified:
                    flags.append("failed_closed")
                flags.append("answer_withheld")
                held = []
                reply = withheld_answer(view, result.read_section_ids, user_text)
            reply = "".join(held) + reply
        if reply:
            shown.append(reply)
            yield ("text", {"delta": reply})
    except anthropic.APIError:
        logger.exception("agent_turn_failed", conversation_id=str(conversation.id))
        verdict = verdict or await guard_task
        if verdict.block and not shown:  # a blocked message never gets help links
            reply = _blocked_reply(verdict, earlier_events, flags)
            if verdict.block.security_category:
                security = (verdict.block.security_category, verdict.block.severity)
        else:
            flags.append("degraded")
            reply = ("\n\n" if shown else "") + degraded_answer(view, user_text)
        result = None
        shown.append(reply)
        yield ("text", {"delta": reply})
    finally:
        if not guard_task.done():
            guard_task.cancel()
        elif verdict is None and not guard_task.cancelled():
            verdict = guard_task.result()
        flags = (verdict.flags if verdict else []) + stream_filter.flags + flags
        if grounding:
            flags.append(
                {True: "grounded", False: "ungrounded", None: "grounding_unavailable"}[
                    grounding.grounded
                ]
            )
        answer = "".join(shown)
        if result and result.refused:
            flags.append("refused")
        cited = (
            cited_article_ids(view, result.read_section_ids, earlier_cited, answer)
            if result
            else []
        )
        if result and result.read_challenge_ids:
            flags.append("challenge")
        if (
            result
            and not result.refused
            and answer.strip()
            and not cited
            and not (result.read_challenge_ids)
        ):
            flags.append("from_notice" if result.by_notice else "no_citation")
        # A clarifying question is not a missing answer, and there is nothing to rate yet.
        # shortcut: one uncited paragraph ending in "?"; have the model say so if this misses.
        reply = answer.strip()
        if (
            result
            and not result.refused
            and result.covered is not True
            and not cited
            and reply.endswith("?")
            and "\n" not in reply
        ):
            flags.append("question")
            result.covered = None
        # Only staff can act on it: the answer (often a policy) is shown, then a ticket button.
        can_hand_off = runtime_settings.enabled("HANDOFF_ENABLED")
        staff_only = (
            can_hand_off
            and result is not None
            and not result.refused
            and handoff.rule_trigger(False, verdict.category if verdict else None)
            == HandoffTrigger.ACTION_REQUEST
        )
        if staff_only:
            handoff_trigger = HandoffTrigger.ACTION_REQUEST
            flags.append(f"handoff:{handoff_trigger}")
        # An off-topic request is not a gap in the help centre, and no ticket is offered for it.
        off_topic = bool(verdict and verdict.category == input_guard.GuardCategory.OFF_TOPIC)
        if (
            result
            and not result.refused
            and result.covered is False
            and not result.by_notice
            and not off_topic
        ):
            flags.append("not_covered")
            if (
                can_hand_off
                and not staff_only
                and verdict
                and verdict.topic not in handoff.NO_ANSWER_TOPICS_EXCLUDED
            ):
                handoff_trigger = HandoffTrigger.NO_ANSWER  # offered, not opened: a button
                flags.append(f"handoff:{handoff_trigger}")
        outcome = turn_outcome(
            blocked=bool(verdict and verdict.block) or stream_filter.leaked,
            flags=flags,
            result=result,
            cited=cited,
        )
        calls = [(LlmCallPurpose.AGENT, PROMPT_VERSION, c) for c in agent_calls]
        if verdict and verdict.call:
            calls.append(
                (LlmCallPurpose.INPUT_GUARD, input_guard.GUARD_PROMPT_VERSION, verdict.call)
            )
        if grounding and grounding.call:
            calls.append(
                (
                    LlmCallPurpose.GROUNDING_CHECK,
                    output_guard.GROUNDING_PROMPT_VERSION,
                    grounding.call,
                )
            )
        message_id = await _store_turn(
            session_factory,
            conversation,
            caller,
            user_text,
            answer,
            cited,
            flags,
            calls,
            security,
            turn_id=turn_id,
            analytics={
                "topic": verdict.topic if verdict else None,
                "outcome": outcome,
                "flags": flags,
                "read_section_ids": result.read_section_ids if result else [],
                "cited_article_ids": cited,
            },
        )
        if handoff_trigger:
            try:
                await handoff.record_offer(
                    session_factory,
                    conversation_id=conversation.id,
                    turn_id=turn_id,
                    trigger=handoff_trigger,
                    topic=verdict.topic if verdict else None,
                    challenge_id=page_challenge_id
                    or (
                        result.read_challenge_ids[0]
                        if result and result.read_challenge_ids
                        else None
                    ),
                )
            except Exception:  # analytics must never cost the user their reply
                logger.exception("handoff_offer_not_recorded", conversation_id=str(conversation.id))
        # The two messages just stored push older ones out of a full window: summarise those.
        if len(stored) >= _HISTORY_MESSAGES - 2:
            history_summary.summarise_in_background(
                session_factory, client, conversation.id, caller.user_hash
            )

    sources_out = [
        {"article_id": article_id, "title": row["title"], "url": row["url"]}
        for article_id in cited
        for row in [next(r for r in view.sections.values() if r["article_id"] == article_id)]
    ]
    yield ("sources", sources_out)
    flags = await _with_limit(session_factory, conversation.id, flags)
    yield ("done", {"message_id": message_id, "flags": flags})


def _failing_closed() -> bool:
    return settings.SAFETY_FAIL_MODE == "closed"


def _guard_failed_closed(verdict: input_guard.GuardVerdict) -> bool:
    """No verdict (category None) and fail-closed: the agent's answer must not be shown."""
    return verdict.category is None and _failing_closed()


OFF_REPLY = (
    "The assistant is not available right now. Please contact HackerEarth support and the "
    "team will help you."
)


async def _reply_without_models(
    session_factory: async_sessionmaker[AsyncSession],
    view: KnowledgeBaseView,
    conversation: Conversation,
    caller: Caller,
    user_text: str,
    turn_id: UUID | None,
    state: service_mode.ModeState,
) -> AsyncIterator[tuple[str, dict | list]]:
    """search_only: help-centre search links (local BM25, no model); off: support only."""
    reply = degraded_answer(view, user_text) if state.mode == ServiceMode.SEARCH_ONLY else OFF_REPLY
    flags = [f"mode:{state.mode}", f"cause:{state.cause}"]
    yield ("text", {"delta": reply})
    message_id = await _store_turn(
        session_factory,
        conversation,
        caller,
        user_text,
        reply,
        [],
        flags,
        [],
        None,
        turn_id=turn_id,
        analytics={
            "outcome": TurnOutcome.DEGRADED,
            "flags": flags,
        },
    )
    yield ("sources", [])
    flags = await _with_limit(session_factory, conversation.id, flags)
    yield ("done", {"message_id": message_id, "flags": flags})


# Turns where the handoff reply replaced the answer (a request for a person).
_RULE_HANDOFF_FLAGS = frozenset({f"handoff:{HandoffTrigger.ASKED_FOR_HUMAN}"})


def turn_outcome(
    *, blocked: bool, flags: list[str], result: TurnResult | None, cited: list[str]
) -> TurnOutcome:
    """How the turn ended, most decisive first (analytics)."""
    if blocked:
        return TurnOutcome.BLOCKED
    if any(flag in _RULE_HANDOFF_FLAGS for flag in flags):
        # Sent straight to support with no answer (a dedicated outcome needs a CHECK constraint
        # change).
        return TurnOutcome.NOT_COVERED
    if "answer_withheld" in flags:
        return TurnOutcome.WITHHELD
    if "degraded" in flags or "failed_closed" in flags:
        return TurnOutcome.DEGRADED
    if result is None:
        return TurnOutcome.ERROR
    if result.refused:
        return TurnOutcome.REFUSED
    if "from_notice" in flags:
        return TurnOutcome.ANSWERED_CITED
    if result.covered is False and not result.by_notice:
        return TurnOutcome.NOT_COVERED
    return TurnOutcome.ANSWERED_CITED if cited else TurnOutcome.ANSWERED_UNCITED


# Support's standard answers are part of what the bot may say, so the check reads them too.
_POLICY_SOURCE = f"\n\n[HackerEarth support policies]\n{SUPPORT_POLICIES}"


def _notice_sources(notices: list[str]) -> str:
    """Pinned notices as sources for the grounding check, or an answer that follows one would be
    withheld. First, so the check's length limit never cuts them."""
    if not notices:
        return ""
    lines = "\n".join(f"- {notice}" for notice in notices)
    return (
        "[Pinned notices from the HackerEarth support team: newer than the sections below, and "
        f"right where they differ]\n{lines}\n\n"
    )


def _grounding_sources(
    view: KnowledgeBaseView, result: TurnResult | None, earlier_cited: set[str]
) -> str:
    """Sections read this turn, plus sections of articles cited earlier (follow-ups)."""
    ids = list(result.read_section_ids) if result else []
    ids += [
        sid
        for sid, row in view.sections.items()
        if row["article_id"] in earlier_cited and sid not in ids
    ]
    return format_sections(view, ids)


def _blocked_reply(
    verdict: input_guard.GuardVerdict, earlier_events: dict[str, int], flags: list[str]
) -> str:
    block = verdict.block
    flags.append("blocked")
    category = block.security_category
    if block.end_session_at and earlier_events.get(category, 0) + 1 >= block.end_session_at:
        flags.append("session_ended")
        return f"{block.reply}\n\n{input_guard.SESSION_ENDED_REPLY}"
    return block.reply


async def _store_turn(
    session_factory: async_sessionmaker[AsyncSession],
    conversation: Conversation,
    caller: Caller,
    user_text: str,
    answer: str,
    cited: list[str],
    flags: list[str],
    calls: list[tuple[LlmCallPurpose, str, LlmCallRecord]],
    security: tuple[SecurityCategory, int] | None,
    *,
    turn_id: UUID | None = None,
    analytics: dict | None = None,
) -> int:
    conversation_id = conversation.id
    async with session_factory() as session, session.begin():
        if security:
            category, severity = security
            ended = "session_ended" in flags
            action = (
                SecurityAction.REFUSED
                if category != SecurityCategory.CANARY_LEAK
                else SecurityAction.BLOCKED
            )
            session.add(
                SecurityEvent(
                    conversation_id=conversation_id,
                    user_hash=caller.user_hash,
                    category=category,
                    severity=severity,
                    action_taken=SecurityAction.SESSION_ENDED if ended else action,
                    excerpt_redacted=(await aredact(user_text))[:_MAX_EXCERPT_CHARACTERS],
                )
            )
            if ended:
                await session.execute(
                    update(Conversation)
                    .where(Conversation.id == conversation_id)
                    .values(ended_at=func.now(), outcome=ConversationOutcome.BLOCKED)
                )
            log = logger.error if severity == 1 else logger.warning
            log("security_event", category=category, ended=ended)
        message = Message(
            conversation_id=conversation_id,
            role=MessageRole.ASSISTANT,
            text_redacted=await aredact(answer),
            cited_article_ids=cited,
            guard_flags=flags,
        )
        session.add(message)
        total_cost = Decimal(0)
        for purpose, prompt_version, call in calls:
            row = LlmCall(
                conversation_id=conversation_id,
                turn_id=turn_id,
                purpose=purpose,
                model=call.model,
                prompt_version=prompt_version,
                input_tokens=call.usage.get("input_tokens") or 0,
                output_tokens=call.usage.get("output_tokens") or 0,
                cache_read_tokens=call.usage.get("cache_read_input_tokens") or 0,
                cache_write_tokens=call.usage.get("cache_creation_input_tokens") or 0,
                cost_usd=await cost_usd(session, call.model, call.usage),
                time_to_first_token_ms=call.time_to_first_token_ms,
                latency_ms=call.latency_ms,
                stop_reason=call.stop_reason,
                refusal_category=call.refusal_category,
                provider_request_id=call.provider_request_id,
            )
            session.add(row)
            total_cost += row.cost_usd
            await session.flush()
            session.add_all(
                [
                    ToolCall(
                        llm_call_id=row.id,
                        tool_name=tool.tool_name,
                        arguments_redacted=await _stored_arguments(tool.arguments),
                        succeeded=tool.succeeded,
                        error=tool.error,
                        latency_ms=tool.latency_ms,
                    )
                    for tool in call.tool_calls
                ]
            )
        if turn_id is not None:
            await session.execute(
                update(Turn)
                .where(Turn.id == turn_id)
                .values(**(analytics or {}), cost_usd=total_cost)
            )
        await session.flush()
        return message.id

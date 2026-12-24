"""Operations routes, for support staff only, guarded by ADMIN_API_TOKEN (not the chat token).

Reads: overview, insights, handoffs, issues, question analysis, review queue, one conversation,
mode, settings, notices, blocklist, snapshots, audit log, and /live (events that keep consoles
current).
Every change also needs `X-Admin-Actor: <staff email>` and is written to the audit log
(admin_actions) in the same transaction as the change.

POST /v1/admin/erasures  {"conversation_id": "<uuid>"}
  Deletes everything stored for the session that had that conversation (services/erasure.py)
  and returns the counts.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

import structlog
from anthropic import AsyncAnthropic
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import func, select

from core.config import settings
from core.database import db_manager
from core.orm import (
    AdminAction,
    BlockedArticle,
    Challenge,
    ChallengeCheckResult,
    ChallengeState,
    Conversation,
    Handoff,
    HandoffStatus,
    KnowledgeBaseSnapshot,
    PinnedNotice,
    ReviewVerdict,
    ServiceMode,
    ServiceModeSetting,
    SyncRun,
    SyncRunStatus,
)
from services import (
    background,
    handoff,
    issues,
    ops,
    question_analysis,
    review,
    runtime_settings,
    service_mode,
)
from services.erasure import erase_user
from services.insights import (
    QUERIES,
    cached_insights,
    cached_overview,
    live_counts,
    model_spend,
)
from services.turn_stream import format_event

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/v1/admin", tags=["admin"])


def require_admin(authorization: Annotated[str | None, Header()] = None) -> None:
    if not settings.ADMIN_API_TOKEN or not settings.IDENTITY_HASH_KEY:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Admin API not configured")
    expected = f"Bearer {settings.ADMIN_API_TOKEN}"
    if authorization is None or not secrets.compare_digest(
        authorization.encode(), expected.encode()
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid admin token")


_EMAIL = TypeAdapter(EmailStr)


def admin_actor(x_admin_actor: Annotated[str | None, Header()] = None) -> str:
    """Who is making a change, for the audit log.

    shortcut: one shared admin token, so the actor is self-declared; move to SSO identities
    (the console behind the company login) before more than the core support team has access.
    """
    try:
        return _EMAIL.validate_python(x_admin_actor)
    except ValidationError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Send X-Admin-Actor: your work email"
        ) from None


Actor = Annotated[str, Depends(admin_actor)]


class ErasureRequest(BaseModel):
    conversation_id: UUID


@router.post("/erasures", dependencies=[Depends(require_admin)])
async def erase(body: ErasureRequest, actor: Actor) -> dict[str, int]:
    async with db_manager.session_factory() as session:
        conversation = await session.get(Conversation, body.conversation_id)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    user_hash = conversation.user_hash
    deleted = await erase_user(db_manager.session_factory, user_hash)
    logger.info("user_data_erased", **deleted)  # counts only: the log must not re-identify them
    async with db_manager.session_factory() as session, session.begin():
        ops.record_action(session, actor, "user_erased", details=deleted)  # counts only
    return deleted


@router.get("/overview", dependencies=[Depends(require_admin)])
async def overview(days: Annotated[int, Query(ge=1, le=365)] = 7) -> dict:
    """Headline numbers for the period and the one before it, the live state and today's mode."""
    async with db_manager.session_factory() as session:
        report = await cached_overview(session, days)
        report["mode"] = _mode_body(await service_mode.read_state(session))
        return report


@router.get("/health", dependencies=[Depends(require_admin)])
async def system_health() -> dict:
    """What runs without anyone watching: the help-centre sync, event page checks, tickets."""
    week_ago = datetime.now(UTC) - timedelta(days=7)
    async with db_manager.session_factory() as session:
        sync = await session.scalar(
            select(SyncRun)
            .where(SyncRun.job_name == "kb_sync", SyncRun.status != SyncRunStatus.RUNNING)
            .order_by(SyncRun.id.desc())
            .limit(1)
        )
        failed_pages = await session.execute(
            select(Challenge.id, Challenge.title).where(
                Challenge.state != ChallengeState.ARCHIVED,
                Challenge.last_check_result == ChallengeCheckResult.FAILED,
            )
        )
        counts = dict(
            (
                await session.execute(
                    select(Handoff.status, func.count())
                    .where(Handoff.offered_at >= week_ago)
                    .group_by(Handoff.status)
                )
            ).all()
        )
        return {
            "sync": sync and {"status": sync.status, "finished_at": sync.finished_at},
            "failed_pages": [{"id": i, "title": title} for i, title in failed_pages],
            "tickets": {
                "connected": bool(settings.HUBSPOT_TICKETS_WRITE_KEY),
                "enabled": runtime_settings.enabled("HANDOFF_ENABLED"),
                "sent": counts.get(HandoffStatus.TICKET_CREATED, 0),
                "failed": counts.get(HandoffStatus.FAILED, 0),
            },
        }


@router.get("/costs", dependencies=[Depends(require_admin)])
async def costs(days: Annotated[int, Query(ge=1, le=365)] = 7) -> dict:
    """Model spend: the total, its parts, and each day by use and model."""
    async with db_manager.session_factory() as session:
        return await model_spend(session, days)


@router.get("/insights", dependencies=[Depends(require_admin)])
async def insights(
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    only: Annotated[list[str] | None, Query(max_length=len(QUERIES))] = None,
) -> dict:
    """Query analytics: most asked topics, outcomes and resolved rate per topic, most cited
    articles, weakest topics, documentation gaps, cost and latency per topic. 30 and 90 days are
    recomputed by the scheduler, not on each request."""
    async with db_manager.session_factory() as session:
        return await cached_insights(session, days, only)


class ModeRequest(BaseModel):
    mode: ServiceMode
    reason: str | None = Field(default=None, max_length=500)  # shown to admins, not to users


def _mode_body(state: service_mode.ModeState) -> dict:
    return {
        "mode": state.mode,
        "cause": state.cause,
        "reason": state.reason,
        "spent_today_usd": round(state.spent_today_usd, 4),
        "daily_spend_cap_usd": runtime_settings.get("DAILY_SPEND_CAP_USD") or None,
    }


@router.get("/mode", dependencies=[Depends(require_admin)])
async def get_mode() -> dict:
    """The mode in force now, why, and today's spend against the cap."""
    async with db_manager.session_factory() as session:
        return _mode_body(await service_mode.read_state(session))


@router.put("/mode", dependencies=[Depends(require_admin)])
async def put_mode(body: ModeRequest, actor: Actor) -> dict:
    """Kill switch: off or search_only stops all model calls within ~10 s on every replica;
    normal resumes (unless the daily spend cap is reached)."""
    async with db_manager.session_factory() as session, session.begin():
        await service_mode.set_mode(session, body.mode, body.reason)
        ops.record_action(session, actor, "mode_set", body.mode, {"reason": body.reason})
    async with db_manager.session_factory() as session:
        return _mode_body(await service_mode.read_state(session))


# --- Pinned notices, article blocklist, KB rollback (services/ops.py) ---------------------------

_MAX_NOTICE_DAYS = 30  # a notice must expire; renew it if the incident lasts longer
_MAX_BANNER_CHARACTERS = 200  # it sits above the chat on a phone


class NoticeIn(BaseModel):
    body: str = Field(min_length=1, max_length=1000)
    scope_category_path: str | None = Field(default=None, max_length=300)
    show_banner: bool = False  # also show the text to users at the top of the chat
    owner_email: EmailStr
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def _within_limit(cls, value: datetime) -> datetime:
        now = datetime.now(UTC)
        if value.tzinfo is None:
            raise ValueError("include a timezone")
        if not now < value <= now + timedelta(days=_MAX_NOTICE_DAYS):
            raise ValueError(f"must be in the future and within {_MAX_NOTICE_DAYS} days")
        return value

    @model_validator(mode="after")
    def _banner_fits(self) -> NoticeIn:
        if self.show_banner and len(self.body) > _MAX_BANNER_CHARACTERS:
            raise ValueError(f"a banner is at most {_MAX_BANNER_CHARACTERS} characters")
        return self


@router.post("/notices", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
async def create_notice(body: NoticeIn, actor: Actor) -> dict:
    async with db_manager.session_factory() as session, session.begin():
        notice = PinnedNotice(**body.model_dump())
        session.add(notice)
        await session.flush()
        ops.record_action(
            session,
            actor,
            "notice_pinned",
            str(notice.id),
            {
                "show_banner": body.show_banner,
                "expires_at": body.expires_at.isoformat(),
            },
        )
    logger.warning("notice_pinned", notice_id=notice.id)
    return {"id": notice.id}


@router.get("/notices", dependencies=[Depends(require_admin)])
async def get_notices() -> list[dict]:
    async with db_manager.session_factory() as session:
        return [
            {
                "id": n.id,
                "body": n.body,
                "scope_category_path": n.scope_category_path,
                "show_banner": n.show_banner,
                "owner_email": n.owner_email,
                "expires_at": n.expires_at,
            }
            for n in await ops.list_notices(session)
        ]


@router.delete(
    "/notices/{notice_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def remove_notice(notice_id: int, actor: Actor) -> None:
    async with db_manager.session_factory() as session, session.begin():
        if not await ops.expire_notice(session, notice_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No active notice with that id")
        ops.record_action(session, actor, "notice_removed", str(notice_id))


class BlockIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    owner_email: EmailStr


@router.put(
    "/blocked-articles/{article_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def block(
    article_id: Annotated[str, Path(pattern=r"^\d{1,20}$")], body: BlockIn, actor: Actor
) -> None:
    """The article disappears from everything the bot reads or cites on the next message."""
    async with db_manager.session_factory() as session, session.begin():
        await ops.block_article(session, article_id, body.reason, body.owner_email)
        ops.record_action(session, actor, "article_blocked", article_id, {"reason": body.reason})


@router.delete(
    "/blocked-articles/{article_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def unblock(article_id: str, actor: Actor) -> None:
    async with db_manager.session_factory() as session, session.begin():
        if not await ops.unblock_article(session, article_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Article is not blocked")
        ops.record_action(session, actor, "article_unblocked", article_id)


@router.get("/blocked-articles", dependencies=[Depends(require_admin)])
async def get_blocked() -> list[dict]:
    async with db_manager.session_factory() as session:
        rows = await session.scalars(select(BlockedArticle).order_by(BlockedArticle.created_at))
        return [
            {
                "article_id": r.article_id,
                "reason": r.reason,
                "owner_email": r.owner_email,
                "created_at": r.created_at,
            }
            for r in rows
        ]


@router.get("/kb/snapshots", dependencies=[Depends(require_admin)])
async def get_snapshots() -> dict:
    """Snapshots kept for rollback, newest first, and whether syncs may activate new content."""
    async with db_manager.session_factory() as session:
        rows = await session.scalars(
            select(KnowledgeBaseSnapshot).order_by(KnowledgeBaseSnapshot.id.desc())
        )
        controls = await session.get(ServiceModeSetting, 1)
        return {
            "activation_paused": bool(controls and controls.kb_activation_paused),
            "snapshots": [
                {
                    "id": s.id,
                    "created_at": s.created_at,
                    "article_count": s.article_count,
                    "is_active": s.is_active,
                }
                for s in rows
            ],
        }


@router.post("/kb/snapshots/{snapshot_id}/activate", dependencies=[Depends(require_admin)])
async def roll_back(snapshot_id: int, actor: Actor) -> dict:
    """Rollback: serve an earlier snapshot and pause activation of new content."""
    async with db_manager.session_factory() as session, session.begin():
        if not await ops.rollback_to(session, snapshot_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Snapshot not found")
        ops.record_action(session, actor, "kb_rolled_back", str(snapshot_id))
    return {"active_snapshot_id": snapshot_id, "activation_paused": True}


class ActivationIn(BaseModel):
    paused: bool


@router.put("/kb/activation", dependencies=[Depends(require_admin)])
async def set_activation(body: ActivationIn, actor: Actor) -> dict:
    """Resume (or pause) activation of new help-centre content by the scheduled sync."""
    async with db_manager.session_factory() as session, session.begin():
        await ops.set_kb_activation_paused(session, body.paused)
        ops.record_action(
            session, actor, "kb_activation_paused" if body.paused else "kb_activation_resumed"
        )
    return {"activation_paused": body.paused}


# --- Handoffs to human support (services/handoff.py) ---------------------------------------------


@router.get("/handoffs", dependencies=[Depends(require_admin)])
async def get_handoffs(days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict:
    """How many conversations went to support, why, about what, and how far each got."""
    async with db_manager.session_factory() as session:
        return await handoff.report(session, days)


# --- What users are asking (services/question_analysis.py) ----------------------------------------


@router.get("/question-analysis", dependencies=[Depends(require_admin)])
async def get_question_analysis() -> dict | None:
    """The latest analysis of questions, or null before the first one."""
    async with db_manager.session_factory() as session:
        return await question_analysis.latest(session)


@router.post("/question-analysis", dependencies=[Depends(require_admin)])
async def run_question_analysis(request: Request, actor: Actor) -> Any:
    """Analyses the last week's questions now (one model call) and returns the result, or 202
    {job_id} to poll at /jobs."""
    client = _model_client(request)

    async def work() -> dict | None:
        try:
            await question_analysis.analyse(db_manager.session_factory, client)
        except question_analysis.AnalysisUnavailableError as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
        async with db_manager.session_factory() as session, session.begin():
            ops.record_action(session, actor, "questions_analysed")
            return await question_analysis.latest(session)

    return await background.run("admin", work, key="analysis")


def _model_client(request: Request) -> AsyncAnthropic:
    client = getattr(request.app.state, "anthropic", None)
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No model key configured")
    return client


@router.get("/jobs/{job_id}", dependencies=[Depends(require_admin)])
async def get_job(job_id: str) -> Any:
    """The answer of a slow request, once it is ready (202 until then)."""
    return await background.poll("admin", job_id)


# --- Feature switches and their history (services/runtime_settings.py) ---------------------------


class SwitchIn(BaseModel):
    enabled: bool


async def _controls() -> dict:
    async with db_manager.session_factory() as session:
        return {
            "switches": await runtime_settings.list_switches(session),
            "history": [_action_out(row) for row in await ops.mode_history(session)],
        }


@router.get("/controls", dependencies=[Depends(require_admin)])
async def get_controls() -> dict:
    """The feature switches, and who last changed the mode or a switch."""
    return await _controls()


@router.put("/controls/switches/{name}", dependencies=[Depends(require_admin)])
async def put_switch(name: str, body: SwitchIn, actor: Actor) -> dict:
    """Takes effect on every replica within ~10 s."""
    if name not in runtime_settings.SWITCHES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such switch")
    async with db_manager.session_factory() as session, session.begin():
        await runtime_settings.set_switch(session, name, body.enabled, actor)
        ops.record_action(session, actor, "switch_set", name, {"enabled": body.enabled})
    runtime_settings.forget()
    logger.warning("switch_set", name=name, enabled=body.enabled)
    return await _controls()


# --- Issues (services/issues.py) ------------------------------------------------------------------


@router.get("/issues", dependencies=[Depends(require_admin)])
async def get_issues() -> list[dict]:
    """What needs a person now: risky conversations, and problems many users hit at once."""
    async with db_manager.session_factory() as session:
        return await issues.open_issues(session)


@router.get("/issues/support", dependencies=[Depends(require_admin)])
async def get_raised_to_support() -> list[dict]:
    """Topics candidates keep raising to support."""
    async with db_manager.session_factory() as session:
        return await issues.raised_to_support(session)


@router.post("/issues/{issue_id}/suggestion", dependencies=[Depends(require_admin)])
async def suggest_article(issue_id: int, request: Request, actor: Actor) -> Any:
    """A help-centre article outline for the questions behind an issue, for a person to copy.
    Nothing is published. 202 {job_id} while the model writes it."""
    client = _model_client(request)
    async with db_manager.session_factory() as session:
        questions = await issues.questions_behind(session, issue_id)
    if questions is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such open issue")

    async def work() -> dict:
        try:
            suggestion = await question_analysis.suggest_article(
                db_manager.session_factory, client, questions
            )
        except question_analysis.AnalysisUnavailableError as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
        async with db_manager.session_factory() as session, session.begin():
            ops.record_action(session, actor, "article_suggested", str(issue_id))
        return suggestion

    return await background.run("admin", work, key=("suggestion", issue_id))


@router.post(
    "/issues/{issue_id}/close",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def close_issue(issue_id: int, actor: Actor) -> None:
    """Marks it handled. It opens again only if enough newer replies show the same problem."""
    async with db_manager.session_factory() as session, session.begin():
        key = await issues.close_issue(session, issue_id, actor)
        if key is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such open issue")
        ops.record_action(session, actor, "issue_closed", key)


# --- Review queue and conversations (services/review.py) ----------------------------------------


@router.get("/review-queue", dependencies=[Depends(require_admin)])
async def get_review_queue(
    days: Annotated[int, Query(ge=1, le=90)] = 14,
    state: Literal["open", "reviewed", "all"] = "open",
    reason: Annotated[str | None, Query(pattern="^(" + "|".join(review.REASONS) + ")$")] = None,
    topic: Annotated[str | None, Query(max_length=24)] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    """Replies that need a look, newest first; `open_counts` per reason for the filter chips."""
    async with db_manager.session_factory() as session:
        try:
            return await review.review_queue(
                session,
                since=datetime.now(UTC) - timedelta(days=days),
                state=state,
                reason=reason,
                topic=topic,
                cursor=cursor,
                limit=limit,
            )
        except review.InvalidCursorError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor") from None


@router.get("/conversations/{conversation_id}", dependencies=[Depends(require_admin)])
async def get_conversation(conversation_id: UUID) -> dict:
    """One conversation: redacted transcript, replies, verdicts, feedback."""
    async with db_manager.session_factory() as session:
        detail = await review.conversation_detail(session, conversation_id)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return detail


class ReviewIn(BaseModel):
    verdict: ReviewVerdict
    note: str | None = Field(default=None, max_length=1000)


@router.put(
    "/turns/{turn_id}/review",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def review_turn(turn_id: UUID, body: ReviewIn, actor: Actor) -> None:
    """Records the verdict on one reply (again: replaces it); it leaves the open queue."""
    async with db_manager.session_factory() as session, session.begin():
        if not await review.record_review(session, turn_id, body.verdict, body.note, actor):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
        ops.record_action(session, actor, "turn_reviewed", str(turn_id), {"verdict": body.verdict})


@router.delete(
    "/turns/{turn_id}/review",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def reopen_turn(turn_id: UUID, actor: Actor) -> None:
    """Puts the reply back in the open queue."""
    async with db_manager.session_factory() as session, session.begin():
        if not await review.clear_review(session, turn_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply has no review")
        ops.record_action(session, actor, "turn_reopened", str(turn_id))


@router.get("/audit-log", dependencies=[Depends(require_admin)])
async def get_audit_log(
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    day: date | None = None,
) -> dict:
    """Every change made through this API, newest first; page with `before_id`."""
    async with db_manager.session_factory() as session:
        rows = await ops.list_actions(session, before_id=before_id, limit=limit, day=day)
    items = [_action_out(row) for row in rows]
    return {"items": items, "next_before_id": items[-1]["id"] if len(items) == limit else None}


def _action_out(row: AdminAction) -> dict:
    return {
        "id": row.id,
        "actor_email": row.actor_email,
        "action": row.action,
        "target": row.target,
        "details": row.details,
        "created_at": row.created_at,
    }


@router.get("/audit-log/summary", dependencies=[Depends(require_admin)])
async def get_audit_summary() -> list[dict]:
    """Counts per day, action and person, for the month, week and day drill-down."""
    async with db_manager.session_factory() as session:
        return await ops.action_counts(session)


# --- Live settings (services/runtime_settings.py) ------------------------------------------------


class SettingIn(BaseModel):
    value: float


@router.get("/settings", dependencies=[Depends(require_admin)])
async def get_settings() -> list[dict]:
    """The limits admins may change, their env defaults and any override in force."""
    async with db_manager.session_factory() as session:
        return await runtime_settings.list_settings(session)


def _editable(name: str) -> str:
    if name not in runtime_settings.EDITABLE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not an editable setting")
    return name


@router.put("/settings/{name}", dependencies=[Depends(require_admin)])
async def put_setting(name: str, body: SettingIn, actor: Actor) -> list[dict]:
    """Takes effect on every replica within ~10 s."""
    _editable(name)
    try:
        value = runtime_settings.check(name, body.value)
    except runtime_settings.InvalidSettingError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    async with db_manager.session_factory() as session, session.begin():
        previous = await runtime_settings.set_value(session, name, value, actor)
        ops.record_action(session, actor, "setting_changed", name, {"from": previous, "to": value})
    runtime_settings.forget()
    service_mode.forget_cached_state()  # the spend cap decides the mode
    logger.warning("setting_changed", name=name, value=value)
    async with db_manager.session_factory() as session:
        return await runtime_settings.list_settings(session)


@router.delete("/settings/{name}", dependencies=[Depends(require_admin)])
async def reset_setting(name: str, actor: Actor) -> list[dict]:
    """Back to the env default."""
    _editable(name)
    async with db_manager.session_factory() as session, session.begin():
        if await runtime_settings.reset(session, name):
            ops.record_action(session, actor, "setting_reset", name)
    runtime_settings.forget()
    service_mode.forget_cached_state()
    async with db_manager.session_factory() as session:
        return await runtime_settings.list_settings(session)


# --- Live updates for the console ---------------------------------------------------------------

_LIVE_SECONDS = 5.0
_LIVE_MAX_SECONDS = 30 * 60  # then the console reconnects (fresh auth check)


async def _pulse() -> dict:
    async with db_manager.session_factory() as session:
        return {
            "now": await live_counts(session),
            "mode": _mode_body(await service_mode.read_state(session)),
            "last_action_id": await session.scalar(select(func.max(AdminAction.id))),
        }


@router.get("/live", dependencies=[Depends(require_admin)])
async def live(request: Request) -> StreamingResponse:
    """Server-sent events: a `pulse` every few seconds with the live counters, the mode and the
    newest audit-log id. A new id means someone changed something: the console reloads it."""

    async def events():
        deadline = time.monotonic() + _LIVE_MAX_SECONDS
        seq = 0
        while time.monotonic() < deadline and not await request.is_disconnected():
            seq += 1
            yield format_event(seq, "pulse", await _pulse())
            await asyncio.sleep(_LIVE_SECONDS)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

"""Database schema: the single source of truth for every table.

Change tables only here, then generate the migration with Alembic (never write one by hand):
    uv run alembic revision --autogenerate -m "<what changed>"
    uv run alembic upgrade head

Conventions:
- Timestamps are timestamptz and default to now() in the database.
- Enumerated text columns use CHECK constraints built from the StrEnums below instead of
  Postgres ENUM types, so adding a value is a constraint change rather than ALTER TYPE.
  Autogenerate does not detect CHECK changes: edit the constraint in the generated revision.
- Text that came from users (messages, feedback, tool arguments) is stored redacted only.
- Ids exposed to clients (conversations) are UUIDs; internal ids are bigint identities.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

_HUBSPOT_ID = String(32)
_SHA256_HEX = String(64)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=_NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy reads this class attribute as-is)
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[str]: ARRAY(Text),
    }


def _one_of(column: str, allowed: Iterable[str]) -> CheckConstraint:
    values = ", ".join(f"'{value}'" for value in allowed)
    return CheckConstraint(f"{column} IN ({values})", name=f"{column}_allowed")


def _created_at() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


def _bigint_id() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(), primary_key=True)


# ---------------------------------------------------------------------------------------------
# Enumerations shared by code and CHECK constraints
# ---------------------------------------------------------------------------------------------


class Persona(StrEnum):
    RECRUITER = "recruiter"
    ADMIN = "admin"
    COMMUNITY = "community"


class Channel(StrEnum):
    PLATFORM = "platform"
    COMMUNITY_PAGE = "community_page"


class TurnStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ConversationOutcome(StrEnum):
    RESOLVED_CONFIRMED = "resolved_confirmed"  # only from the user's own "Yes, solved"
    ESCALATED = "escalated"
    UNRESOLVED = "unresolved"
    ABANDONED = "abandoned"
    BLOCKED = "blocked"


class Topic(StrEnum):
    """What a question is about, set by the input guard for analytics. Mirrors support's ticket
    categories so bot and ticket volumes can be compared."""

    TEST_ACCESS = "test_access"  # links, login, expired or not opening
    PROCTORING = "proctoring"  # webcam, screen sharing, flags
    INVITES = "invites"
    TEST_REPORTS = "test_reports"
    SHORTLIST_RESULTS = "shortlist_results"  # candidate status, results, offers
    SUBMISSIONS = "submissions"  # code runs, judging, submission errors
    CONTESTS_EVENTS = "contests_events"  # hackathons, challenges, dates, prizes
    TEAM_ACCOUNT = "team_account"  # teammates, roles, login, settings
    ATS_INTEGRATIONS = "ats_integrations"
    BILLING_PLANS = "billing_plans"
    TEST_SETUP = "test_setup"  # creating tests, questions, libraries, settings
    CANDIDATE_IDE = "candidate_ide"  # languages, editor, environment
    GREETING_META = "greeting_meta"  # hello, thanks, "what can you do"
    OTHER = "other"


class TurnOutcome(StrEnum):
    """How a turn ended, for analytics."""

    # From an article, or from a pinned notice (then the turn has the "from_notice" flag).
    ANSWERED_CITED = "answered_cited"
    ANSWERED_UNCITED = "answered_uncited"
    NOT_COVERED = "not_covered"
    WITHHELD = "withheld"  # high-risk answer that failed (or could not get) a grounding check
    DEGRADED = "degraded"  # help-centre links instead of an answer (API failure, failed closed)
    BLOCKED = "blocked"
    REFUSED = "refused"
    ERROR = "error"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class LlmCallPurpose(StrEnum):
    AGENT = "agent"
    INPUT_GUARD = "input_guard"
    OUTPUT_GUARD = "output_guard"
    GROUNDING_CHECK = "grounding_check"
    ENRICHMENT = "enrichment"
    JUDGE = "judge"


class SecurityCategory(StrEnum):
    PROMPT_INJECTION = "prompt_injection"
    ASSESSMENT_CHEATING = "assessment_cheating"
    ABUSE = "abuse"
    DATA_EXFILTRATION = "data_exfiltration"
    FLOODING = "flooding"
    CANARY_LEAK = "canary_leak"
    OTHER = "other"


class SecurityAction(StrEnum):
    REFUSED = "refused"
    SESSION_ENDED = "session_ended"
    RATE_LIMITED = "rate_limited"
    BLOCKED = "blocked"
    FLAGGED = "flagged"


class SyncRunStatus(StrEnum):
    RUNNING = "running"
    ACTIVATED = "activated"
    UNCHANGED = "unchanged"
    REJECTED = "rejected"
    FAILED = "failed"


IMAGE_MIME_TYPES = ("image/png", "image/jpeg", "image/webp")


# ---------------------------------------------------------------------------------------------
# Knowledge base: versioned snapshots of the HubSpot help centre (written by ingestion)
# ---------------------------------------------------------------------------------------------


class KnowledgeBaseSnapshot(Base):
    """One complete, immutable copy of the servable help centre. At most one is active."""

    __tablename__ = "kb_snapshots"
    __table_args__ = (
        Index(
            "uq_kb_snapshots_one_active",
            "is_active",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[int] = _bigint_id()
    created_at: Mapped[datetime] = _created_at()
    content_hash: Mapped[str] = mapped_column(_SHA256_HEX)
    category_count: Mapped[int]
    article_count: Mapped[int]
    is_active: Mapped[bool] = mapped_column(server_default=text("false"))


class KnowledgeBaseCategory(Base):
    __tablename__ = "kb_categories"

    snapshot_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kb_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    category_id: Mapped[str] = mapped_column(_HUBSPOT_ID, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    parent_category_id: Mapped[str | None] = mapped_column(_HUBSPOT_ID)
    path: Mapped[str] = mapped_column(Text)
    position: Mapped[int]


class KnowledgeBaseArticle(Base):
    __tablename__ = "kb_articles"
    __table_args__ = (Index("ix_kb_articles_snapshot_category", "snapshot_id", "category_id"),)

    snapshot_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kb_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    article_id: Mapped[str] = mapped_column(_HUBSPOT_ID, primary_key=True)
    category_id: Mapped[str | None] = mapped_column(_HUBSPOT_ID)
    category_path: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    subtitle: Mapped[str | None] = mapped_column(Text)
    meta_description: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    body_html: Mapped[str] = mapped_column(Text)
    source_updated_at: Mapped[datetime]


class KnowledgeBaseSection(Base):
    """One <h2> section of an article as Markdown: the unit the bot retrieves and cites."""

    __tablename__ = "kb_sections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "article_id"],
            ["kb_articles.snapshot_id", "kb_articles.article_id"],
            ondelete="CASCADE",
        ),
    )

    snapshot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    article_id: Mapped[str] = mapped_column(_HUBSPOT_ID, primary_key=True)
    section_index: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    heading: Mapped[str] = mapped_column(Text)
    body_markdown: Mapped[str] = mapped_column(Text)


class KnowledgeBaseSectionEnrichment(Base):
    """Claude-written summary and example questions for a section's content.

    Keyed by the hash of the section's content, not by snapshot: an unchanged section keeps its
    enrichment across snapshots, and only new or edited sections are sent to Claude.
    """

    __tablename__ = "kb_section_enrichments"

    content_hash: Mapped[str] = mapped_column(_SHA256_HEX, primary_key=True)
    summary: Mapped[str] = mapped_column(Text)
    example_questions: Mapped[list[str]]
    model: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()


class SyncRun(Base):
    """Audit trail of scheduled and manual pipeline runs; feeds the ops console."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        _one_of("status", SyncRunStatus),
        Index("ix_sync_runs_job_started", "job_name", "started_at"),
    )

    id: Mapped[int] = _bigint_id()
    job_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None]
    stats: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------------------------


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        _one_of("persona", Persona),
        _one_of("channel", Channel),
        _one_of("outcome", ConversationOutcome),
        CheckConstraint("csat BETWEEN 1 AND 5", name="csat_range"),
        Index("ix_conversations_tenant_started", "tenant_id", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    persona: Mapped[str] = mapped_column(String(16))
    channel: Mapped[str] = mapped_column(String(16))
    # Customer company for platform users; NULL for community visitors.
    tenant_id: Mapped[str | None] = mapped_column(String(64))
    # sha256 of the stable user id (or anonymous session id): links a user's conversations
    # without storing who they are.
    user_hash: Mapped[str] = mapped_column(_SHA256_HEX)
    started_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    ended_at: Mapped[datetime | None]
    outcome: Mapped[str | None] = mapped_column(String(24), index=True)
    # Customers only: a running summary of messages older than the agent's window (redacted
    # text, as the messages themselves), and the newest message id it covers.
    history_summary: Mapped[str | None] = mapped_column(Text)
    history_summary_upto: Mapped[int | None] = mapped_column(BigInteger)
    # Handoff to a human (customers): the summary the customer confirmed (redacted copy) and
    # the HubSpot ticket created from it. One ticket per conversation.
    handoff_summary: Mapped[str | None] = mapped_column(Text)
    handoff_ticket_id: Mapped[str | None] = mapped_column(String(32))
    csat: Mapped[int | None] = mapped_column(SmallInteger)
    kb_snapshot_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("kb_snapshots.id", ondelete="SET NULL")
    )
    prompt_version: Mapped[str] = mapped_column(String(32))


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        _one_of("role", MessageRole),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[int] = _bigint_id()
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(16))
    text_redacted: Mapped[str] = mapped_column(Text)
    cited_article_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    guard_flags: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    created_at: Mapped[datetime] = _created_at()


class Turn(Base):
    """One reply being generated: the unit of streaming, resuming and concurrency control."""

    __tablename__ = "turns"
    __table_args__ = (
        _one_of("status", TurnStatus),
        # One reply at a time per conversation: a second message while one runs gets 409.
        Index(
            "uq_turns_running_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        Index("ix_turns_user_status", "user_hash", "status"),
        _one_of("topic", Topic),
        _one_of("outcome", TurnOutcome),
        # Analytics reads by time, by topic over time, and per company over time.
        Index("ix_turns_created_at", "created_at"),
        Index("ix_turns_topic_created_at", "topic", "created_at"),
        Index("ix_turns_tenant_created_at", "tenant_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    user_hash: Mapped[str] = mapped_column(_SHA256_HEX)
    status: Mapped[str] = mapped_column(String(16), server_default=TurnStatus.RUNNING.value)
    created_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None]
    # Analytics, for every audience (no message text): who asked, about what, how it ended.
    persona: Mapped[str | None] = mapped_column(String(16))
    channel: Mapped[str | None] = mapped_column(String(16))
    tenant_id: Mapped[str | None] = mapped_column(String(64))
    # IANA zone the widget reported; with created_at it shows which "now" the reply was given.
    user_timezone: Mapped[str | None] = mapped_column(String(64))
    topic: Mapped[str | None] = mapped_column(String(24))
    outcome: Mapped[str | None] = mapped_column(String(24))
    flags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    read_section_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    cited_article_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    first_text_ms: Mapped[int | None]
    total_ms: Mapped[int | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))


class TurnEvent(Base):
    """Server-sent events of a customer's turn, kept briefly so a dropped stream can resume
    (Last-Event-ID). Never written for community users. Purged after TURN_EVENT_RETENTION_HOURS."""

    __tablename__ = "turn_events"

    turn_id: Mapped[UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(primary_key=True)
    event: Mapped[str] = mapped_column(String(16))
    data: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class Attachment(Base):
    """User screenshots. The image itself lives in object storage under storage_key."""

    __tablename__ = "attachments"
    __table_args__ = (
        _one_of("mime_type", IMAGE_MIME_TYPES),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    id: Mapped[int] = _bigint_id()
    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    sha256: Mapped[str] = mapped_column(_SHA256_HEX)
    mime_type: Mapped[str] = mapped_column(String(16))
    size_bytes: Mapped[int]
    width: Mapped[int]
    height: Mapped[int]
    storage_key: Mapped[str] = mapped_column(Text)
    delete_after: Mapped[datetime] = mapped_column(index=True)
    created_at: Mapped[datetime] = _created_at()


class RateLimitWindow(Base):
    """Fixed-window request counters shared by all replicas. Keys hold hashed identities only."""

    __tablename__ = "rate_limit_windows"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(primary_key=True, index=True)
    count: Mapped[int] = mapped_column(server_default=text("0"))


# ---------------------------------------------------------------------------------------------
# Usage, cost and tool telemetry
# ---------------------------------------------------------------------------------------------


class LlmCall(Base):
    __tablename__ = "llm_calls"
    __table_args__ = (
        _one_of("purpose", LlmCallPurpose),
        Index("ix_llm_calls_purpose_created", "purpose", "created_at"),
    )

    id: Mapped[int] = _bigint_id()
    # NULL for calls outside a conversation (enrichment, offline judging).
    conversation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    turn_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("turns.id", ondelete="SET NULL"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(24))
    model: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cache_read_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    cache_write_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    time_to_first_token_ms: Mapped[int | None]
    latency_ms: Mapped[int]
    stop_reason: Mapped[str | None] = mapped_column(String(32))
    refusal_category: Mapped[str | None] = mapped_column(String(64))
    provider_request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class ToolCall(Base):
    __tablename__ = "tool_calls"

    id: Mapped[int] = _bigint_id()
    llm_call_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("llm_calls.id", ondelete="CASCADE"), index=True
    )
    tool_name: Mapped[str] = mapped_column(String(64))
    arguments_redacted: Mapped[dict[str, Any]]
    succeeded: Mapped[bool]
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int]
    created_at: Mapped[datetime] = _created_at()


class ModelPrice(Base):
    """USD per million tokens. Cost uses the row valid at call time; prices are never in code."""

    __tablename__ = "model_prices"

    model: Mapped[str] = mapped_column(String(64), primary_key=True)
    valid_from: Mapped[datetime] = mapped_column(primary_key=True)
    input_per_mtok: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    output_per_mtok: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    cache_read_per_mtok: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    cache_write_5m_per_mtok: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    cache_write_1h_per_mtok: Mapped[Decimal] = mapped_column(Numeric(10, 4))


# ---------------------------------------------------------------------------------------------
# Safety and feedback
# ---------------------------------------------------------------------------------------------


class SecurityEvent(Base):
    __tablename__ = "security_events"
    __table_args__ = (
        _one_of("category", SecurityCategory),
        _one_of("action_taken", SecurityAction),
        CheckConstraint("severity BETWEEN 1 AND 3", name="severity_range"),
        Index("ix_security_events_category_created", "category", "created_at"),
    )

    id: Mapped[int] = _bigint_id()
    conversation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    user_hash: Mapped[str] = mapped_column(_SHA256_HEX)
    ip_hash: Mapped[str | None] = mapped_column(_SHA256_HEX)
    category: Mapped[str] = mapped_column(String(32))
    severity: Mapped[int] = mapped_column(SmallInteger)  # 1 = most severe
    action_taken: Mapped[str] = mapped_column(String(16))
    excerpt_redacted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    # Set once a severity-1 event has been sent to the alert channel (services/alerts.py).
    alerted_at: Mapped[datetime | None]


class FeedbackKind(StrEnum):
    ANSWER = "answer"  # thumbs up/down on one reply
    RESOLVED = "resolved"  # "Did this solve your issue?" for the conversation


class Feedback(Base):
    """The user's own feedback: the only source of the resolved rate. Latest answer wins."""

    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("rating IN (-1, 1)", name="rating_thumbs"),
        _one_of("kind", FeedbackKind),
        Index(
            "uq_feedback_answer_per_turn",
            "turn_id",
            unique=True,
            postgresql_where=text("kind = 'answer'"),
        ),
        Index(
            "uq_feedback_resolved_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("kind = 'resolved'"),
        ),
    )

    id: Mapped[int] = _bigint_id()
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[UUID | None] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), server_default=FeedbackKind.ANSWER.value)
    message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("messages.id", ondelete="SET NULL")
    )
    rating: Mapped[int] = mapped_column(SmallInteger)
    comment_redacted: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


# ---------------------------------------------------------------------------------------------
# Ops controls for urgent updates
# ---------------------------------------------------------------------------------------------


class ServiceMode(StrEnum):
    NORMAL = "normal"
    SEARCH_ONLY = "search_only"  # no model calls: help-centre search links + contact support
    OFF = "off"  # kill switch: only a pointer to support


class ServiceModeSetting(Base):
    """Runtime controls set by admins (one row): the service mode (the daily spend cap can also
    force search-only) and whether KB syncs may activate new content."""

    __tablename__ = "service_mode"
    __table_args__ = (_one_of("mode", ServiceMode), CheckConstraint("id = 1", name="single_row"))

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(Text)
    # Set by a KB rollback: syncs keep running but do not activate new content until resumed.
    kb_activation_paused: Mapped[bool] = mapped_column(server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class PinnedNotice(Base):
    """Urgent guidance added to the prompt until it expires (e.g. an ongoing incident)."""

    __tablename__ = "pinned_notices"
    __table_args__ = (_one_of("scope_persona", Persona),)

    id: Mapped[int] = _bigint_id()
    body: Mapped[str] = mapped_column(Text)
    # NULL scope = applies to everyone.
    scope_persona: Mapped[str | None] = mapped_column(String(16))
    scope_category_path: Mapped[str | None] = mapped_column(Text)
    # Also shown to users, word for word, at the top of the chat widget.
    show_banner: Mapped[bool] = mapped_column(server_default=text("false"))
    owner_email: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime] = mapped_column(index=True)


class BlockedArticle(Base):
    """Articles the bot must not use, effective immediately, whatever the active snapshot says."""

    __tablename__ = "blocked_articles"

    article_id: Mapped[str] = mapped_column(_HUBSPOT_ID, primary_key=True)
    reason: Mapped[str] = mapped_column(Text)
    owner_email: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = _created_at()


class ReviewVerdict(StrEnum):
    """A support agent's verdict on one reply from the review queue."""

    OK = "ok"  # nothing wrong after all
    WRONG_ANSWER = "wrong_answer"
    KB_GAP = "kb_gap"  # the help centre lacks or misstates it: the docs team's list
    GUARD_ISSUE = "guard_issue"  # blocked, withheld or flagged when it should not have been
    OTHER = "other"


class TurnReview(Base):
    """The support team's verdict on a reply they looked at; one per reply, latest wins."""

    __tablename__ = "turn_reviews"
    __table_args__ = (_one_of("verdict", ReviewVerdict),)

    turn_id: Mapped[UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True
    )
    verdict: Mapped[str] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(Text)  # staff text about the reply, not user data
    reviewer_email: Mapped[str] = mapped_column(String(254))
    reviewed_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class IssueReason(StrEnum):
    """Why an issue was opened (services/issues.py)."""

    # One conversation is enough.
    SELF_HARM = "self_harm"
    CANARY_LEAK = "canary_leak"  # a reply was stopped while leaking the prompt
    HIGH_STAKES = "high_stakes"  # billing, data, security...: the user said it wasn't solved
    # Many users at once: the review queue's reasons, and unusually many questions on one topic.
    THUMBS_DOWN = "thumbs_down"
    WITHHELD = "withheld"
    UNGROUNDED = "ungrounded"
    NOT_COVERED = "not_covered"
    UNCITED = "uncited"
    FAILED = "failed"
    BLOCKED = "blocked"
    SURGE = "surge"


class Issue(Base):
    """Something that needs a person, opened and closed by the scheduled scan. One open issue per
    key; holds counts and ids only, never message text."""

    __tablename__ = "issues"
    __table_args__ = (
        _one_of("reason", IssueReason),
        Index("uq_issues_open_key", "key", unique=True, postgresql_where=text("closed_at IS NULL")),
    )

    id: Mapped[int] = _bigint_id()
    key: Mapped[str] = mapped_column(String(80))  # reason:topic, or reason:conversation id
    reason: Mapped[str] = mapped_column(String(24))
    topic: Mapped[str | None] = mapped_column(String(24))
    # Set for the one-conversation reasons; erasing the user's data removes the issue too.
    conversation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    users: Mapped[int]  # the most distinct users seen in 24 hours
    replies: Mapped[int]
    opened_at: Mapped[datetime] = _created_at()
    last_seen_at: Mapped[datetime]
    alerted_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None] = mapped_column(index=True)
    closed_by: Mapped[str | None] = mapped_column(String(254))  # NULL: closed by itself


class QuestionAnalysis(Base):
    """What customers are asking, grouped into themes by the model (services/question_analysis.py).
    The model names the themes; every number in them is counted from `turns` and `feedback`."""

    __tablename__ = "question_analyses"

    id: Mapped[int] = _bigint_id()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    days: Mapped[int]
    questions: Mapped[int]  # questions read; total is how many there were
    total: Mapped[int]
    summary: Mapped[str] = mapped_column(Text)
    themes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class AdminAction(Base):
    """Audit trail of every change made through /v1/admin: who, what, on which target, when.
    Never holds user data (an erasure records counts, not whose data it was)."""

    __tablename__ = "admin_actions"

    id: Mapped[int] = _bigint_id()
    actor_email: Mapped[str] = mapped_column(String(254))
    action: Mapped[str] = mapped_column(String(48))
    target: Mapped[str | None] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class RuntimeSetting(Base):
    """An admin's override of one operational limit (services/runtime_settings.py lists which).
    No row: the env default applies."""

    __tablename__ = "runtime_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)  # a number, checked against the setting's bounds
    updated_by: Mapped[str] = mapped_column(String(254))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


# ---------------------------------------------------------------------------------------------
# Challenges: event pages on hackerearth.com, scraped into versions the bot answers from
# ---------------------------------------------------------------------------------------------


class ChallengeState(StrEnum):
    """The admin's switch: only live challenges reach the bot."""

    DRAFT = "draft"  # added, never approved
    LIVE = "live"
    PAUSED = "paused"
    ARCHIVED = "archived"


class ChallengeReviewState(StrEnum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"  # a newer fetch replaced it before anyone reviewed it


class ChallengeCheckResult(StrEnum):
    CREATED = "created"
    UNCHANGED = "unchanged"
    CHANGED = "changed"
    FAILED = "failed"


class DatePrecision(StrEnum):
    EXACT = "exact"  # a date and time with a zone
    DAY = "day"
    MONTH = "month"
    TBD = "tbd"  # named on the page, date not announced


class Challenge(Base):
    """One real event. Every link that leads to it is a ChallengeUrl, so it is stored once."""

    __tablename__ = "challenges"
    __table_args__ = (
        _one_of("state", ChallengeState),
        _one_of("last_check_result", ChallengeCheckResult),
    )

    id: Mapped[int] = _bigint_id()
    # Where the page finally lives after redirects, e.g. /lp/challenges/contextcon.
    canonical_url: Mapped[str] = mapped_column(Text, unique=True)
    # The event's link in the hackerearth.com events feed, when it is listed there.
    feed_url: Mapped[str | None] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    organiser: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), server_default=ChallengeState.DRAFT.value)
    last_checked_at: Mapped[datetime | None]
    last_check_result: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    failed_checks: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    # Set while a refresh runs, so the button and the scheduler never fetch it twice at once.
    refresh_started_at: Mapped[datetime | None]
    created_by: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = _created_at()
    archived_at: Mapped[datetime | None]


class ChallengeUrl(Base):
    """Every normalised link known to lead to a challenge (submitted, redirected-to or feed)."""

    __tablename__ = "challenge_urls"

    url: Mapped[str] = mapped_column(Text, primary_key=True)
    challenge_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("challenges.id", ondelete="CASCADE"), index=True
    )
    added_by: Mapped[str] = mapped_column(String(254))
    added_at: Mapped[datetime] = _created_at()


class ChallengeVersion(Base):
    """One distinct copy of a challenge page and what was extracted from it. Never edited,
    apart from its review fields; at most one per challenge is published."""

    __tablename__ = "challenge_versions"
    __table_args__ = (
        _one_of("review_state", ChallengeReviewState),
        Index("uq_challenge_versions_content", "challenge_id", "content_hash", unique=True),
        Index(
            "uq_challenge_versions_one_published",
            "challenge_id",
            unique=True,
            postgresql_where=text("is_published"),
        ),
    )

    id: Mapped[int] = _bigint_id()
    challenge_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("challenges.id", ondelete="CASCADE")
    )
    content_hash: Mapped[str] = mapped_column(_SHA256_HEX)
    fetched_at: Mapped[datetime] = _created_at()
    fetched_url: Mapped[str] = mapped_column(Text)
    page_text: Mapped[str] = mapped_column(Text)
    # {"title", "organiser", "summary", "facts": [{topic, text, quote}], "faqs": [...]}
    details: Mapped[dict[str, Any]]
    # {"issues": [{"code", "message", "blocking"}], "dropped": [...]}
    validation: Mapped[dict[str, Any]]
    # Topics that differ from the version published when this one was fetched ("timeline", ...).
    changed_topics: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    extraction_model: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    review_state: Mapped[str] = mapped_column(String(16))
    is_published: Mapped[bool] = mapped_column(server_default=text("false"))
    reviewed_by: Mapped[str | None] = mapped_column(String(254))
    reviewed_at: Mapped[datetime | None]
    review_note: Mapped[str | None] = mapped_column(Text)


class ChallengePhase(Base):
    """One timeline entry. For day and month precision, starts_at/ends_at bound that day or month
    in source_timezone, so "which phase is it now" stays a range check. TBD has no times."""

    __tablename__ = "challenge_phases"
    __table_args__ = (
        _one_of("date_precision", DatePrecision),
        CheckConstraint("ends_at IS NULL OR starts_at IS NULL OR ends_at >= starts_at", "ordered"),
    )

    version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("challenge_versions.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    starts_at: Mapped[datetime | None]
    ends_at: Mapped[datetime | None]
    date_precision: Mapped[str] = mapped_column(String(8))
    source_timezone: Mapped[str | None] = mapped_column(String(64))
    source_text: Mapped[str] = mapped_column(Text)


# ---------------------------------------------------------------------------------------------
# Handoffs to human support: one row per offer, followed to a ticket (no message text)
# ---------------------------------------------------------------------------------------------


class HandoffTrigger(StrEnum):
    """Why the conversation was sent towards a person."""

    ACTION_REQUEST = "action_request"  # rule: asks support to do something for them
    ASKED_FOR_HUMAN = "asked_for_human"  # rule: asks for a person or a ticket
    NO_ANSWER = "no_answer"  # the bot could not answer; it offered a person
    USER_BUTTON = "user_button"  # "Talk to a person" pressed with no offer open


class HandoffStatus(StrEnum):
    OFFERED = "offered"
    DRAFTED = "drafted"  # the note to confirm was prepared
    TICKET_CREATED = "ticket_created"
    FAILED = "failed"  # the ticket could not be created


class Handoff(Base):
    """Counts and follows handoffs for analytics. Never holds what anyone wrote, nor the
    candidate's email: those go only to the HubSpot ticket."""

    __tablename__ = "handoffs"
    __table_args__ = (
        _one_of("trigger", HandoffTrigger),
        _one_of("status", HandoffStatus),
        _one_of("persona", Persona),
        _one_of("topic", Topic),
        Index("ix_handoffs_offered_at", "offered_at"),
        Index("ix_handoffs_conversation_status", "conversation_id", "status"),
    )

    id: Mapped[int] = _bigint_id()
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    turn_id: Mapped[UUID | None] = mapped_column(ForeignKey("turns.id", ondelete="SET NULL"))
    persona: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    topic: Mapped[str | None] = mapped_column(String(24))
    challenge_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("challenges.id", ondelete="SET NULL")
    )
    offered_at: Mapped[datetime] = _created_at()
    drafted_at: Mapped[datetime | None]
    ticket_created_at: Mapped[datetime | None]
    ticket_id: Mapped[str | None] = mapped_column(String(32))

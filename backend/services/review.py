"""Review queue for the support team: replies that need a human look, one conversation in full,
and the verdict an agent gives a reply.

A reply joins the queue when it went badly by a measurable signal: the user's thumbs down, a
withheld or ungrounded answer, "not covered", an uncited answer, a failure, or a block. It leaves
the "open" view once someone records a verdict (TurnReview). Transcripts exist for customers only;
candidates' replies show their metadata alone. Nobody has to work through it: services/issues.py
raises the few things that need a person.
"""

from __future__ import annotations

import base64
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.orm import Conversation, Feedback, Message, ReviewVerdict, Turn, TurnReview

REASONS = ("thumbs_down", "withheld", "ungrounded", "not_covered", "uncited", "failed", "blocked")
ReviewState = Literal["open", "reviewed", "all"]

# One reply's reasons to be looked at; shared by the queue, its counts and services/issues.py.
# A greeting needs no article, so it is never "uncited".
REASONS_SQL = """array_remove(ARRAY[
    CASE WHEN feedback.rating = -1 THEN 'thumbs_down' END,
    CASE WHEN turns.outcome = 'withheld' THEN 'withheld' END,
    CASE WHEN 'ungrounded' = ANY (turns.flags) THEN 'ungrounded' END,
    CASE WHEN turns.outcome = 'not_covered' THEN 'not_covered' END,
    CASE WHEN turns.outcome = 'answered_uncited'
         AND turns.topic IS DISTINCT FROM 'greeting_meta' THEN 'uncited' END,
    CASE WHEN turns.outcome IN ('degraded', 'error') THEN 'failed' END,
    CASE WHEN turns.outcome IN ('blocked', 'refused') THEN 'blocked' END
], NULL)"""

_QUEUE_SQL = f"""
    WITH candidates AS (
        SELECT turns.id, turns.conversation_id, turns.created_at, turns.persona,
               turns.tenant_id, turns.topic, turns.outcome, turns.flags,
               turns.first_text_ms, turns.cost_usd, turns.cited_article_ids,
               feedback.comment_redacted AS comment,
               {REASONS_SQL} AS reasons
        FROM turns
        LEFT JOIN feedback ON feedback.turn_id = turns.id AND feedback.kind = 'answer'
        WHERE turns.created_at >= :since AND turns.status <> 'running'
    )
    SELECT candidates.*, turn_reviews.verdict, turn_reviews.note,
           turn_reviews.reviewer_email, turn_reviews.reviewed_at
    FROM candidates
    LEFT JOIN turn_reviews ON turn_reviews.turn_id = candidates.id
    WHERE cardinality(candidates.reasons) > 0
      AND (CAST(:reason AS text) IS NULL OR CAST(:reason AS text) = ANY (candidates.reasons))
      AND (CAST(:topic AS text) IS NULL OR candidates.topic = CAST(:topic AS text))
      AND (CAST(:persona AS text) IS NULL OR candidates.persona = CAST(:persona AS text))
      AND (CAST(:state AS text) = 'all'
           OR (CAST(:state AS text) = 'open' AND turn_reviews.turn_id IS NULL)
           OR (CAST(:state AS text) = 'reviewed' AND turn_reviews.turn_id IS NOT NULL))
      AND (CAST(:before_at AS timestamptz) IS NULL
           OR (candidates.created_at, candidates.id)
              < (CAST(:before_at AS timestamptz), CAST(:before_id AS uuid)))
    ORDER BY candidates.created_at DESC, candidates.id DESC
    LIMIT :limit
"""

_OPEN_COUNTS_SQL = f"""
    SELECT reason, count(*) AS open
    FROM (
        SELECT unnest({REASONS_SQL}) AS reason
        FROM turns
        LEFT JOIN feedback ON feedback.turn_id = turns.id AND feedback.kind = 'answer'
        LEFT JOIN turn_reviews ON turn_reviews.turn_id = turns.id
        WHERE turns.created_at >= :since AND turns.status <> 'running'
          AND turn_reviews.turn_id IS NULL
    ) AS open_reasons
    GROUP BY reason
"""


class InvalidCursorError(ValueError):
    pass


def encode_cursor(created_at: datetime, turn_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{turn_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        created_at, turn_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(created_at), UUID(turn_id)
    except ValueError as error:  # also covers bad base64 and UnicodeDecodeError
        raise InvalidCursorError("invalid cursor") from error


def _plain(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


def _review(verdict, note, reviewer_email, reviewed_at) -> dict | None:
    if verdict is None:
        return None
    return {
        "verdict": verdict,
        "note": note,
        "reviewer_email": reviewer_email,
        "reviewed_at": reviewed_at,
    }


async def review_queue(
    session: AsyncSession,
    *,
    since: datetime,
    state: ReviewState = "open",
    reason: str | None = None,
    topic: str | None = None,
    persona: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Newest first, cursor-paginated. Returns {items, next_cursor, open_counts}."""
    before_at, before_id = decode_cursor(cursor) if cursor else (None, None)
    params = {
        "since": since,
        "reason": reason,
        "topic": topic,
        "persona": persona,
        "state": state,
        "before_at": before_at,
        "before_id": before_id,
        "limit": limit + 1,
    }
    rows = (await session.execute(text(_QUEUE_SQL), params)).mappings().all()
    page = rows[:limit]
    items = [
        {
            "turn_id": row["id"],
            "conversation_id": row["conversation_id"],
            "created_at": row["created_at"],
            "persona": row["persona"],
            "tenant_id": row["tenant_id"],
            "topic": row["topic"],
            "outcome": row["outcome"],
            "flags": row["flags"],
            "reasons": row["reasons"],
            "comment": row["comment"],
            "first_text_ms": row["first_text_ms"],
            "cost_usd": _plain(row["cost_usd"]),
            "cited_article_ids": row["cited_article_ids"],
            "has_transcript": row["persona"] != "community",
            "review": _review(
                row["verdict"], row["note"], row["reviewer_email"], row["reviewed_at"]
            ),
        }
        for row in page
    ]
    last = page[-1] if len(rows) > limit else None
    counts = await session.execute(text(_OPEN_COUNTS_SQL), {"since": since})
    return {
        "items": items,
        "next_cursor": encode_cursor(last["created_at"], last["id"]) if last else None,
        "open_counts": dict.fromkeys(REASONS, 0) | dict(counts.all()),
    }


async def conversation_detail(session: AsyncSession, conversation_id: UUID) -> dict | None:
    """Everything stored about one conversation: redacted transcript (customers only), every
    reply's metadata and verdict, and the user's feedback."""
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        return None
    messages = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.id)
    )
    turns = await session.execute(
        select(Turn, TurnReview)
        .outerjoin(TurnReview, TurnReview.turn_id == Turn.id)
        .where(Turn.conversation_id == conversation_id)
        .order_by(Turn.created_at)
    )
    feedback = await session.scalars(
        select(Feedback)
        .where(Feedback.conversation_id == conversation_id)
        .order_by(Feedback.created_at)
    )
    return {
        "id": conversation.id,
        "persona": conversation.persona,
        "channel": conversation.channel,
        "tenant_id": conversation.tenant_id,
        "started_at": conversation.started_at,
        "ended_at": conversation.ended_at,
        "outcome": conversation.outcome,
        "handoff_ticket_id": conversation.handoff_ticket_id,
        "handoff_summary": conversation.handoff_summary,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "text": m.text_redacted,
                "cited_article_ids": m.cited_article_ids,
                "created_at": m.created_at,
            }
            for m in messages
        ],
        "turns": [
            {
                "id": turn.id,
                "created_at": turn.created_at,
                "status": turn.status,
                "topic": turn.topic,
                "outcome": turn.outcome,
                "flags": turn.flags,
                "cited_article_ids": turn.cited_article_ids,
                "first_text_ms": turn.first_text_ms,
                "total_ms": turn.total_ms,
                "cost_usd": _plain(turn.cost_usd),
                "review": None
                if review is None
                else _review(
                    review.verdict, review.note, review.reviewer_email, review.reviewed_at
                ),
            }
            for turn, review in turns.all()
        ],
        "feedback": [
            {
                "kind": f.kind,
                "turn_id": f.turn_id,
                "rating": f.rating,
                "comment": f.comment_redacted,
                "created_at": f.created_at,
            }
            for f in feedback
        ],
    }


async def record_review(
    session: AsyncSession,
    turn_id: UUID,
    verdict: ReviewVerdict,
    note: str | None,
    reviewer_email: str,
) -> bool:
    """Upserts the verdict; False when the reply does not exist."""
    if await session.scalar(select(Turn.id).where(Turn.id == turn_id)) is None:
        return False
    values = {"verdict": verdict, "note": note, "reviewer_email": reviewer_email}
    await session.execute(
        insert(TurnReview)
        .values(turn_id=turn_id, **values)
        .on_conflict_do_update(
            index_elements=[TurnReview.turn_id], set_=values | {"reviewed_at": func.now()}
        )
    )
    return True


async def clear_review(session: AsyncSession, turn_id: UUID) -> bool:
    result = await session.execute(delete(TurnReview).where(TurnReview.turn_id == turn_id))
    return result.rowcount > 0

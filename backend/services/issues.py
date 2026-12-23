"""Issues: the few things in the review queue that need a person, found without one.

A scheduled scan (core/scheduler.py) reads what every reply already records and opens an issue
for:
- one conversation that can't wait: a self-harm message, a stopped prompt leak, or a high-stakes
  question (billing, data, security) whose user said it wasn't solved;
- the same problem hitting many users within 24 hours, or unusually many users asking about one
  topic, when that is well above the previous week's daily average.

Each issue alerts once. Someone closes it in the console, or a many-users issue closes by itself
after QUIET_DAYS without passing the limits. After a close only newer replies count. No model
calls and no message text.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.orm import Handoff, HandoffStatus, Issue, IssueReason
from services import runtime_settings
from services.alerts import Sender, send_alert
from services.review import REASONS_SQL

QUIET_DAYS = 3
_EXAMPLES = 3
_MAX_LISTED = 10

# Repeated problems are flagged only when the bot reached no answer. A candidate who asked for a
# person, or for something only staff can do, is a rule handoff, not a gap in what the bot knows.
_NO_ANSWER_SQL = """
    reason IN ('withheld', 'not_covered', 'uncited', 'failed')
    AND NOT coalesce(
        turns.flags && ARRAY['handoff:asked_for_human', 'handoff:action_request']::text[], false
    )
"""
_SUPPORT_DAYS = 7

_UPSERT_SQL = """
    ON CONFLICT (key) WHERE closed_at IS NULL DO UPDATE
    SET users = greatest(issues.users, excluded.users),
        replies = greatest(issues.replies, excluded.replies),
        last_seen_at = greatest(issues.last_seen_at, excluded.last_seen_at)
"""

# A prompt leak is a severity-1 security event, which services/alerts.py already sends.
# Replayed test tickets are stored under a zero-padded ticket number, never a real identity hash.
_NOT_A_TEST = "turns.user_hash NOT LIKE repeat('0', 40) || '%'"

_SINGLE_SQL = f"""
    WITH found AS (
        SELECT 'self_harm' AS reason, conversation_id, topic, created_at
        FROM turns
        WHERE created_at >= now() - interval '1 day' AND 'guard:self_harm' = ANY (flags)
          AND {_NOT_A_TEST}
        UNION ALL
        SELECT 'canary_leak', conversation_id, topic, created_at
        FROM turns
        WHERE created_at >= now() - interval '1 day' AND 'canary_leak' = ANY (flags)
          AND {_NOT_A_TEST}
        UNION ALL
        SELECT 'high_stakes', turns.conversation_id, turns.topic, feedback.created_at
        FROM feedback
        JOIN turns ON turns.id = feedback.turn_id
        WHERE feedback.kind = 'answer' AND feedback.rating = -1
          AND feedback.created_at >= now() - interval '1 day'
          AND 'high_risk' = ANY (turns.flags) AND {_NOT_A_TEST}
    )
    INSERT INTO issues
        (key, reason, topic, conversation_id, users, replies, last_seen_at, alerted_at)
    SELECT reason || ':' || conversation_id, reason, min(topic), conversation_id, 1, count(*),
           max(created_at), CASE WHEN reason = 'canary_leak' THEN now() END
    FROM found
    WHERE NOT EXISTS (
        SELECT 1 FROM issues
        WHERE issues.key = found.reason || ':' || found.conversation_id
          AND issues.closed_at >= found.created_at
    )
    GROUP BY reason, conversation_id
    {_UPSERT_SQL}
"""

# Failures and blocks are counted across topics: an outage or an attack isn't about one topic.
# Surges need a week of history, or every topic would count as one at launch.
_MANY_SQL = f"""
    WITH signals AS (
        SELECT turns.user_hash, turns.created_at, reason,
               CASE WHEN reason NOT IN ('failed', 'blocked') THEN coalesce(turns.topic, 'other') END
                   AS topic
        FROM turns
        LEFT JOIN feedback ON feedback.turn_id = turns.id AND feedback.kind = 'answer'
        CROSS JOIN LATERAL unnest({REASONS_SQL}) AS reason
        WHERE turns.created_at >= now() - interval '8 days' AND turns.status <> 'running'
          AND {_NO_ANSWER_SQL} AND {_NOT_A_TEST}
        UNION ALL
        SELECT user_hash, created_at, 'surge', topic
        FROM turns
        WHERE created_at >= now() - interval '8 days'
          AND topic NOT IN ('greeting_meta', 'other')
          AND outcome <> 'blocked' AND {_NOT_A_TEST}
          AND EXISTS (SELECT 1 FROM turns WHERE created_at < now() - interval '7 days')
    ),
    keyed AS (
        SELECT *, reason || ':' || coalesce(topic, 'all') AS key FROM signals
    ),
    last_closed AS (
        SELECT key, max(closed_at) AS closed_at FROM issues
        WHERE closed_at >= now() - interval '1 day'
        GROUP BY key
    ),
    counted AS (
        SELECT key, reason, topic,
               count(DISTINCT user_hash) FILTER (WHERE recent) AS users,
               count(*) FILTER (WHERE recent) AS replies,
               max(created_at) AS last_seen_at,
               count(DISTINCT (user_hash, date_trunc('day', created_at)))
                   FILTER (WHERE created_at < now() - interval '1 day') / 7.0 AS usual_users
        FROM (
            SELECT keyed.*,
                   created_at >= greatest(now() - interval '1 day', last_closed.closed_at) AS recent
            FROM keyed LEFT JOIN last_closed USING (key)
        ) AS marked
        GROUP BY key, reason, topic
    )
    INSERT INTO issues (key, reason, topic, users, replies, last_seen_at)
    SELECT key, reason, topic, users, replies, last_seen_at
    FROM counted
    WHERE users >= :min_users AND users >= usual_users * :multiplier
    {_UPSERT_SQL}
"""

# Recent conversations behind a many-users issue, ones that still have a transcript first.
_EXAMPLES_SQL = f"""
    SELECT conversation_id
    FROM (
        SELECT turns.conversation_id, max(turns.created_at) AS at,
               bool_or(EXISTS (SELECT 1 FROM messages
                              WHERE messages.conversation_id = turns.conversation_id))
                   AS has_transcript
        FROM turns
        LEFT JOIN feedback ON feedback.turn_id = turns.id AND feedback.kind = 'answer'
        WHERE turns.created_at BETWEEN CAST(:until AS timestamptz) - interval '1 day' AND :until
          AND turns.status <> 'running'
          AND (CAST(:topic AS text) IS NULL
               OR coalesce(turns.topic, 'other') = CAST(:topic AS text))
          AND (CAST(:reason AS text) = 'surge' OR CAST(:reason AS text) = ANY ({REASONS_SQL}))
        GROUP BY turns.conversation_id
    ) AS matching
    ORDER BY has_transcript DESC NULLS LAST, at DESC
    LIMIT :limit
"""

_WHAT = {
    IssueReason.SELF_HARM: "a user may be at risk of self-harm",
    IssueReason.CANARY_LEAK: "a reply was stopped while leaking the prompt",
    IssueReason.HIGH_STAKES: "a billing, data or security question was not solved",
    IssueReason.THUMBS_DOWN: "answers are not solving the issue",
    IssueReason.WITHHELD: "answers are being withheld",
    IssueReason.UNGROUNDED: "answers say things the articles don't",
    IssueReason.NOT_COVERED: "the help centre doesn't cover what people ask",
    IssueReason.UNCITED: "answers cite no article",
    IssueReason.FAILED: "replies are failing",
    IssueReason.BLOCKED: "many messages are being blocked",
    IssueReason.SURGE: "unusually many people are asking",
}


def _line(issue: Issue) -> str:
    topic = f" ({issue.topic})" if issue.topic else ""
    where = (
        f"conversation {issue.conversation_id}"
        if issue.conversation_id
        else f"{issue.users} users, {issue.replies} replies in 24 h"
    )
    return f"- {_WHAT[IssueReason(issue.reason)]}{topic}: {where}"


async def scan(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Opens, updates and closes issues. Safe with several replicas: one open row per key."""
    async with session_factory() as session, session.begin():
        await runtime_settings.refresh(session)
        await session.execute(text(_SINGLE_SQL))
        await session.execute(
            text(_MANY_SQL),
            {
                "min_users": runtime_settings.get("ISSUE_MIN_USERS"),
                "multiplier": runtime_settings.get("ISSUE_SPIKE_MULTIPLIER"),
            },
        )
        await session.execute(
            update(Issue)
            .where(
                Issue.closed_at.is_(None),
                Issue.conversation_id.is_(None),  # a risky conversation waits for a person
                Issue.last_seen_at < func.now() - text(f"interval '{QUIET_DAYS} days'"),
            )
            .values(closed_at=func.now())
        )


async def alert_new_issues(
    session_factory: async_sessionmaker[AsyncSession], send: Sender = send_alert
) -> int:
    """One message for all issues not yet alerted. Returns how many it covered."""
    async with session_factory() as session, session.begin():
        issues = (
            await session.scalars(
                select(Issue)
                .where(Issue.alerted_at.is_(None), Issue.closed_at.is_(None))
                .order_by(Issue.id)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if not issues:
            return 0
        lines = [_line(issue) for issue in issues[:_MAX_LISTED]]
        if len(issues) > _MAX_LISTED:
            lines.append(f"- and {len(issues) - _MAX_LISTED} more")
        await send(
            f"Support assistant: {len(issues)} new issue(s) need attention\n" + "\n".join(lines)
        )
        now = datetime.now(UTC)
        for issue in issues:  # only after a successful send; a failure rolls back and retries
            issue.alerted_at = now
    return len(issues)


async def open_issues(session: AsyncSession) -> list[dict[str, Any]]:
    """Newest first, risky conversations before many-users issues, with example conversations."""
    issues = await session.scalars(
        select(Issue)
        .where(Issue.closed_at.is_(None))
        .order_by(Issue.conversation_id.is_(None), Issue.opened_at.desc(), Issue.id.desc())
        .limit(100)
    )
    result = []
    for issue in issues.all():
        examples = [issue.conversation_id]
        if issue.conversation_id is None:
            params = {
                "until": issue.last_seen_at,
                "topic": issue.topic,
                "reason": issue.reason,
                "limit": _EXAMPLES,
            }
            examples = (await session.scalars(text(_EXAMPLES_SQL), params)).all()
        result.append(
            {
                "id": issue.id,
                "reason": issue.reason,
                "topic": issue.topic,
                "conversation_id": issue.conversation_id,
                "users": issue.users,
                "replies": issue.replies,
                "opened_at": issue.opened_at,
                "last_seen_at": issue.last_seen_at,
                "examples": examples,
            }
        )
    return result


async def close_issue(session: AsyncSession, issue_id: int, actor: str) -> str | None:
    """Returns the closed issue's key; None when there is no such open issue."""
    return await session.scalar(
        update(Issue)
        .where(Issue.id == issue_id, Issue.closed_at.is_(None))
        .values(closed_at=func.now(), closed_by=actor)
        .returning(Issue.key)
    )


async def raised_to_support(session: AsyncSession) -> list[dict[str, Any]]:
    """Topics with tickets from many conversations in the last week, most tickets first."""
    await runtime_settings.refresh(session)
    conversations = func.count(Handoff.conversation_id.distinct())
    rows = await session.execute(
        select(
            Handoff.topic,
            conversations.label("tickets"),
            func.max(Handoff.ticket_created_at).label("last_at"),
            func.array_agg(Handoff.conversation_id).label("conversations"),
        )
        .where(
            Handoff.status == HandoffStatus.TICKET_CREATED,
            Handoff.offered_at >= func.now() - timedelta(days=_SUPPORT_DAYS),
        )
        .group_by(Handoff.topic)
        .having(conversations >= runtime_settings.get("ISSUE_MIN_USERS"))
        .order_by(conversations.desc())
    )
    return [
        {
            "topic": row.topic,
            "tickets": row.tickets,
            "last_at": row.last_at,
            "examples": row.conversations[-_EXAMPLES:],
        }
        for row in rows
    ]


_SUGGESTION_QUESTIONS_SQL = """
    SELECT text_redacted FROM messages
    WHERE role = 'user' AND conversation_id = ANY (:ids)
    ORDER BY created_at DESC
    LIMIT 40
"""


async def questions_behind(session: AsyncSession, issue_id: int) -> list[str] | None:
    """Redacted questions from the conversations behind a repeated issue; None when there is no
    such open issue."""
    issue = await session.get(Issue, issue_id)
    if issue is None or issue.closed_at is not None or issue.conversation_id is not None:
        return None
    params = {
        "until": issue.last_seen_at,
        "topic": issue.topic,
        "reason": issue.reason,
        "limit": 20,
    }
    ids = (await session.scalars(text(_EXAMPLES_SQL), params)).all()
    return list(await session.scalars(text(_SUGGESTION_QUESTIONS_SQL), {"ids": list(ids)}))

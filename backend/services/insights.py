"""Query analytics for the support team: what people ask, what the bot serves, how well it does.

Plain SQL over `turns` (one row per reply, every audience, no message text) and `feedback` (the
user's own ratings). "Resolved" comes only from the user's answer to "Did this solve your
issue?", always shown with how many conversations answered it. A conversation's topic is the
topic of its first question.

Each query takes :since and returns rows ready to serialise; GET /v1/admin/insights runs them all.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Questions that need no help-centre answer; left out of answer and weakness rates.
_EXCLUDED_TOPICS = "('greeting_meta')"
_MIN_TURNS_FOR_RANKING = 5  # a topic needs this many turns before it is ranked as weak

QUERIES: dict[str, str] = {
    # Most asked topics, split by audience.
    "most_asked_topics": """
        SELECT coalesce(topic, 'unknown') AS topic,
               count(*) AS turns,
               count(*) FILTER (WHERE persona = 'community') AS candidate_turns,
               count(*) FILTER (WHERE persona <> 'community') AS customer_turns,
               round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS share_pct
        FROM turns
        WHERE created_at >= :since
        GROUP BY 1
        ORDER BY turns DESC
    """,
    # How each topic's questions ended. answered_pct = cited answers / questions.
    "outcomes_by_topic": f"""
        SELECT coalesce(topic, 'unknown') AS topic,
               count(*) AS turns,
               round(100.0 * count(*) FILTER (WHERE outcome = 'answered_cited') / count(*), 1)
                   AS answered_pct,
               count(*) FILTER (WHERE outcome = 'not_covered') AS not_covered,
               count(*) FILTER (WHERE outcome = 'answered_uncited') AS uncited,
               count(*) FILTER (WHERE outcome = 'withheld') AS withheld,
               count(*) FILTER (WHERE outcome = 'degraded') AS degraded,
               count(*) FILTER (WHERE outcome IN ('blocked', 'refused')) AS blocked_or_refused,
               count(*) FILTER (WHERE outcome = 'error') AS errors
        FROM turns
        WHERE created_at >= :since AND coalesce(topic, '') NOT IN {_EXCLUDED_TOPICS}
        GROUP BY 1
        ORDER BY turns DESC
    """,
    # Resolved rate per topic, from the user's own answer only.
    "resolved_by_topic": """
        WITH first_topic AS (
            SELECT DISTINCT ON (conversation_id) conversation_id, topic
            FROM turns
            WHERE created_at >= :since
            ORDER BY conversation_id, created_at
        )
        SELECT coalesce(first_topic.topic, 'unknown') AS topic,
               count(*) AS conversations,
               count(feedback.id) AS answered_the_question,
               round(100.0 * count(feedback.id) / count(*), 1) AS response_pct,
               count(*) FILTER (WHERE feedback.rating = 1) AS resolved,
               count(*) FILTER (WHERE feedback.rating = -1) AS not_resolved,
               round(100.0 * count(*) FILTER (WHERE feedback.rating = 1)
                     / nullif(count(feedback.id), 0), 1) AS resolved_pct
        FROM first_topic
        LEFT JOIN feedback
               ON feedback.conversation_id = first_topic.conversation_id
              AND feedback.kind = 'resolved'
        GROUP BY 1
        ORDER BY conversations DESC
    """,
    # Most served articles, with how their answers were rated.
    "most_cited_articles": """
        WITH cited AS (
            SELECT turns.id AS turn_id, unnest(turns.cited_article_ids) AS article_id
            FROM turns
            WHERE turns.created_at >= :since
        ),
        latest_titles AS (
            SELECT DISTINCT ON (article_id) article_id::text AS article_id, title, url
            FROM kb_articles
            ORDER BY article_id, snapshot_id DESC
        )
        SELECT cited.article_id, latest_titles.title, latest_titles.url,
               count(*) AS times_cited,
               count(*) FILTER (WHERE feedback.rating = 1) AS thumbs_up,
               count(*) FILTER (WHERE feedback.rating = -1) AS thumbs_down
        FROM cited
        LEFT JOIN latest_titles USING (article_id)
        LEFT JOIN feedback ON feedback.turn_id = cited.turn_id AND feedback.kind = 'answer'
        GROUP BY 1, 2, 3
        ORDER BY times_cited DESC
        LIMIT 25
    """,
    # Weakest areas: share of a topic's turns that ended badly or were rated down.
    "weakest_topics": f"""
        SELECT coalesce(turns.topic, 'unknown') AS topic,
               count(*) AS turns,
               count(*) FILTER (WHERE turns.outcome = 'not_covered') AS not_covered,
               count(*) FILTER (WHERE turns.outcome IN ('withheld', 'answered_uncited'))
                   AS withheld_or_uncited,
               count(*) FILTER (WHERE 'ungrounded' = ANY (turns.flags)) AS ungrounded,
               count(*) FILTER (WHERE turns.outcome = 'degraded') AS degraded,
               count(feedback.id) FILTER (WHERE feedback.rating = -1) AS thumbs_down,
               round(100.0 * count(*) FILTER (
                   WHERE turns.outcome IN ('not_covered', 'withheld', 'answered_uncited',
                                           'degraded', 'error')
                      OR 'ungrounded' = ANY (turns.flags)
                      OR feedback.rating = -1
               ) / count(*), 1) AS weak_pct
        FROM turns
        LEFT JOIN feedback ON feedback.turn_id = turns.id AND feedback.kind = 'answer'
        WHERE turns.created_at >= :since AND coalesce(turns.topic, '') NOT IN {_EXCLUDED_TOPICS}
        GROUP BY 1
        HAVING count(*) >= {_MIN_TURNS_FOR_RANKING}
        ORDER BY weak_pct DESC, turns DESC
    """,
    # Improvement areas for the docs team: asked often, answered rarely from the help centre.
    "documentation_gaps": f"""
        SELECT coalesce(topic, 'unknown') AS topic,
               count(*) AS turns,
               count(*) FILTER (WHERE outcome = 'not_covered') AS not_covered,
               round(100.0 * count(*) FILTER (WHERE outcome = 'not_covered') / count(*), 1)
                   AS not_covered_pct
        FROM turns
        WHERE created_at >= :since AND coalesce(topic, '') NOT IN {_EXCLUDED_TOPICS}
        GROUP BY 1
        HAVING count(*) FILTER (WHERE outcome = 'not_covered') > 0
        ORDER BY not_covered DESC
    """,
    # Cost and speed per topic.
    "cost_and_latency_by_topic": """
        SELECT coalesce(topic, 'unknown') AS topic,
               count(*) AS turns,
               round(sum(cost_usd), 4) AS cost_usd,
               round(avg(cost_usd), 5) AS cost_per_turn_usd,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY first_text_ms)::int
                   AS first_text_p50_ms,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY first_text_ms)::int
                   AS first_text_p90_ms,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY total_ms)::int AS total_p50_ms
        FROM turns
        WHERE created_at >= :since
        GROUP BY 1
        ORDER BY cost_usd DESC NULLS LAST
    """,
    # One row a day: the line charts of an ops dashboard (volume, speed, cost, failures).
    "daily_health": """
        SELECT date_trunc('day', created_at)::date AS day,
               count(*) AS turns,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY first_text_ms)::int
                   AS first_text_p50_ms,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY first_text_ms)::int
                   AS first_text_p90_ms,
               round(sum(cost_usd), 4) AS cost_usd,
               round(100.0 * avg((outcome IN ('degraded', 'error'))::int), 1) AS failed_pct,
               round(100.0 * avg((outcome = 'withheld')::int), 1) AS withheld_pct,
               round(100.0 * avg((outcome = 'blocked')::int), 1) AS blocked_pct
        FROM turns
        WHERE created_at >= :since
        GROUP BY 1
        ORDER BY 1
    """,
    # Customers only (candidates have no company): who uses the assistant, and what it costs.
    "usage_by_company": """
        SELECT tenant_id,
               count(DISTINCT conversation_id) AS conversations,
               count(*) AS turns,
               round(sum(cost_usd), 4) AS cost_usd,
               round(100.0 * avg((outcome = 'not_covered')::int), 1) AS not_covered_pct
        FROM turns
        WHERE created_at >= :since AND tenant_id IS NOT NULL
        GROUP BY 1
        ORDER BY cost_usd DESC NULLS LAST
        LIMIT 100
    """,
}


async def build_insights(session: AsyncSession, days: int) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=days)
    report: dict[str, Any] = {"days": days, "since": since.isoformat()}
    for name, sql in QUERIES.items():
        rows = (await session.execute(text(sql), {"since": since})).mappings().all()
        report[name] = [
            {
                key: float(value) if isinstance(value, Decimal) else value
                for key, value in row.items()
            }
            for row in rows
        ]
    return report


# Headline numbers for one period [start, end); run for this period and the one before it.
_PERIOD_SQL = """
    WITH period_turns AS (
        SELECT * FROM turns WHERE created_at >= :start AND created_at < :end
    ),
    period_conversations AS (
        SELECT id, handoff_ticket_id FROM conversations
        WHERE started_at >= :start AND started_at < :end
    ),
    resolution AS (
        SELECT count(*) FILTER (WHERE feedback.rating = 1) AS resolved,
               count(*) FILTER (WHERE feedback.rating = -1) AS not_resolved
        FROM feedback
        JOIN period_conversations ON period_conversations.id = feedback.conversation_id
        WHERE feedback.kind = 'resolved'
    ),
    thumbs AS (
        SELECT count(*) FILTER (WHERE feedback.rating = 1) AS thumbs_up,
               count(*) FILTER (WHERE feedback.rating = -1) AS thumbs_down
        FROM feedback
        JOIN period_turns ON period_turns.id = feedback.turn_id
        WHERE feedback.kind = 'answer'
    )
    SELECT
        (SELECT count(*) FROM period_conversations) AS conversations,
        (SELECT count(*) FROM period_conversations WHERE handoff_ticket_id IS NOT NULL)
            AS handoffs,
        count(*) AS turns,
        count(*) FILTER (WHERE persona = 'community') AS candidate_turns,
        round(100.0 * count(*) FILTER (WHERE outcome = 'answered_cited')
              / nullif(count(*) FILTER (WHERE coalesce(topic, '') <> 'greeting_meta'), 0), 1)
            AS answered_pct,
        round(100.0 * count(*) FILTER (WHERE outcome = 'not_covered') / nullif(count(*), 0), 1)
            AS not_covered_pct,
        round(100.0 * count(*) FILTER (WHERE outcome IN ('degraded', 'error'))
              / nullif(count(*), 0), 1) AS failed_pct,
        round(100.0 * count(*) FILTER (WHERE outcome IN ('blocked', 'refused'))
              / nullif(count(*), 0), 1) AS blocked_pct,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY first_text_ms)::int AS first_text_p50_ms,
        percentile_cont(0.9) WITHIN GROUP (ORDER BY first_text_ms)::int AS first_text_p90_ms,
        round(coalesce(sum(cost_usd), 0), 4) AS cost_usd,
        (SELECT resolved FROM resolution) AS resolved,
        (SELECT not_resolved FROM resolution) AS not_resolved,
        (SELECT thumbs_up FROM thumbs) AS thumbs_up,
        (SELECT thumbs_down FROM thumbs) AS thumbs_down
    FROM period_turns
"""

# How each conversation of the period ended, one group each. The user's own answer comes first,
# then a ticket. Silence is never counted as solved or unsolved, only split by what the last real
# question shows: "no_question" had only greetings or blocked messages.
_RETURN_DAYS = 7
_ENDINGS = (
    "solved",
    "not_solved",
    "handed_to_support",
    "silent_problem",
    "silent_no_problem",
    "no_question",
)
_ENDINGS_SQL = f"""
    WITH last_question AS (
        SELECT DISTINCT ON (conversation_id) conversation_id, topic, outcome, flags, created_at
        FROM turns
        WHERE created_at >= :start
          AND outcome NOT IN ('blocked', 'refused')
          AND coalesce(topic, '') NOT IN {_EXCLUDED_TOPICS}
        ORDER BY conversation_id, created_at DESC
    )
    SELECT CASE
               WHEN feedback.rating = 1 THEN 'solved'
               WHEN feedback.rating = -1 THEN 'not_solved'
               WHEN conversations.handoff_ticket_id IS NOT NULL THEN 'handed_to_support'
               WHEN last_question.conversation_id IS NULL THEN 'no_question'
               WHEN last_question.outcome <> 'answered_cited'
                 OR 'ungrounded' = ANY (last_question.flags)
                 OR (last_question.topic <> 'other' AND EXISTS (
                        SELECT 1 FROM turns AS later
                        WHERE later.user_hash = conversations.user_hash
                          AND later.conversation_id <> conversations.id
                          AND later.topic = last_question.topic
                          AND later.created_at > last_question.created_at
                          AND later.created_at
                              <= last_question.created_at + interval '{_RETURN_DAYS} days'
                    )) THEN 'silent_problem'
               ELSE 'silent_no_problem'
           END AS ending,
           count(*) AS conversations
    FROM conversations
    LEFT JOIN last_question ON last_question.conversation_id = conversations.id
    LEFT JOIN feedback
           ON feedback.conversation_id = conversations.id AND feedback.kind = 'resolved'
    WHERE conversations.started_at >= :start AND conversations.started_at < :end
    GROUP BY 1
"""

_NOW_SQL = """
    SELECT count(*) FILTER (WHERE status = 'running') AS running_turns,
           count(*) FILTER (WHERE created_at >= now() - interval '1 hour') AS turns_last_hour,
           count(*) FILTER (WHERE created_at >= now() - interval '1 hour'
                              AND outcome IN ('degraded', 'error')) AS failed_last_hour
    FROM turns
    WHERE created_at >= now() - interval '1 day'
"""


async def live_counts(session: AsyncSession) -> dict[str, Any]:
    """Replies running now, and replies and failures in the last hour."""
    return dict((await session.execute(text(_NOW_SQL))).mappings().one())


def _with_rates(row: dict[str, Any]) -> dict[str, Any]:
    period = {k: float(v) if isinstance(v, Decimal) else v for k, v in row.items()}
    answered = period["resolved"] + period["not_resolved"]
    period["resolved_pct"] = round(100 * period["resolved"] / answered, 1) if answered else None
    conversations = period["conversations"]
    period["response_pct"] = round(100 * answered / conversations, 1) if conversations else None
    period["cost_per_resolved_usd"] = (
        round(period["cost_usd"] / period["resolved"], 4) if period["resolved"] else None
    )
    return period


async def build_overview(session: AsyncSession, days: int) -> dict[str, Any]:
    """The ops dashboard's headline: this period, the period before it (for the change), and
    what is happening right now. Resolved counts conversations started in the period whose user
    answered "Did this solve your issue?"; response_pct says how many did."""
    end = datetime.now(UTC)
    start = end - timedelta(days=days)
    previous_start = start - timedelta(days=days)

    async def period(since: datetime, until: datetime) -> dict[str, Any]:
        row = (await session.execute(text(_PERIOD_SQL), {"start": since, "end": until})).mappings()
        return _with_rates(dict(row.one()))

    now = await live_counts(session)
    rows = await session.execute(text(_ENDINGS_SQL), {"start": start, "end": end})
    endings = dict.fromkeys(_ENDINGS, 0) | {row.ending: row.conversations for row in rows}
    return {
        "days": days,
        "since": start.isoformat(),
        "current": await period(start, end),
        "previous": await period(previous_start, start),
        "endings": endings,
        "now": now,
    }

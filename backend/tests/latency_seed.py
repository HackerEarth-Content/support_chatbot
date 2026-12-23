"""Realistic volume for the latency test: 90 days at 300 conversations a day, three replies each.

That is the assumed volume, not a measured one; raise DAILY_CONVERSATIONS to try more.
"""

from __future__ import annotations

from sqlalchemy import Connection

DAYS = 90
DAILY_CONVERSATIONS = 300

_TOPIC = (
    "(ARRAY['test_access','billing_plans','contests_events','invites','proctoring','other'])"
    "[1 + (n % 6)]"
)

_STATEMENTS = [
    # One snapshot with 300 articles: what the chat route and the cited-article lists read.
    """
    INSERT INTO kb_snapshots (content_hash, category_count, article_count, is_active)
    VALUES (repeat('a', 64), 1, 300, true)
    """,
    """
    INSERT INTO kb_articles (snapshot_id, article_id, category_path, title, url, body_html,
                             source_updated_at)
    SELECT currval(pg_get_serial_sequence('kb_snapshots', 'id')), (1000 + n)::text,
           'Candidates > Tests', 'How to do thing ' || n, 'https://help.example.com/' || n,
           '<p>Body</p>', now()
    FROM generate_series(1, 300) AS n
    """,
    """
    INSERT INTO kb_sections (snapshot_id, article_id, section_index, heading, body_markdown)
    SELECT snapshot_id, article_id, 0, title, repeat('Open the test and press start. ', 60)
    FROM kb_articles
    """,
    f"""
    INSERT INTO conversations (user_hash, started_at, prompt_version, outcome)
    SELECT rpad(md5((n / 2)::text), 64, '0'),
           now() - (n * interval '1 day' / {DAILY_CONVERSATIONS}), 'seed',
           (ARRAY['resolved_confirmed','unresolved','abandoned','abandoned'])[1 + (n % 4)]
    FROM generate_series(1, {DAYS * DAILY_CONVERSATIONS}) AS n
    """,
    f"""
    INSERT INTO turns (conversation_id, user_hash, status, created_at, finished_at, topic,
                       outcome, flags, cited_article_ids, first_text_ms, total_ms, cost_usd)
    SELECT id, user_hash, 'completed', started_at + i * interval '1 minute',
           started_at + i * interval '1 minute' + interval '5 seconds', {_TOPIC},
           (ARRAY['answered_cited','answered_cited','answered_cited','answered_cited',
                  'answered_uncited','not_covered','withheld','degraded'])[1 + (n % 8)],
           CASE WHEN n % 13 = 0 THEN ARRAY['high_risk'] ELSE ARRAY[]::text[] END,
           ARRAY[(1001 + n % 300)::text], 800 + n % 900, 3000 + n % 4000, 0.008
    FROM (SELECT *, row_number() OVER () AS c FROM conversations) AS conversation
    CROSS JOIN generate_series(0, 2) AS i
    CROSS JOIN LATERAL (SELECT (conversation.c * 3 + i)::int AS n) AS numbered
    """,
    """
    INSERT INTO messages (conversation_id, role, text_redacted, created_at)
    SELECT conversation_id, role, 'How do I restart my test after it closed? ' || id::text,
           created_at
    FROM turns CROSS JOIN (VALUES ('user'), ('assistant')) AS roles (role)
    """,
    """
    INSERT INTO llm_calls (conversation_id, turn_id, purpose, model, prompt_version, input_tokens,
                           output_tokens, cost_usd, latency_ms, created_at)
    SELECT conversation_id, id, purpose, 'claude-sonnet-5-6', 'seed', 4000, 300, 0.004, 1500,
           created_at
    FROM turns CROSS JOIN (VALUES ('agent'), ('input_guard')) AS calls (purpose)
    """,
    """
    INSERT INTO feedback (conversation_id, turn_id, kind, rating, created_at)
    SELECT conversation_id, id, 'answer', CASE WHEN total_ms % 5 = 0 THEN -1 ELSE 1 END, created_at
    FROM turns WHERE total_ms % 4 = 0
    """,
    f"""
    INSERT INTO handoffs (conversation_id, trigger, status, topic, offered_at, ticket_created_at,
                          ticket_id)
    SELECT id,
           (ARRAY['no_answer','asked_for_human','action_request'])[1 + (n % 3)],
           CASE WHEN n % 50 = 0 THEN 'failed' WHEN n % 3 = 0 THEN 'offered'
                ELSE 'ticket_created' END,
           {_TOPIC}, started_at,
           CASE WHEN n % 3 <> 0 AND n % 50 <> 0 THEN started_at END,
           CASE WHEN n % 3 <> 0 AND n % 50 <> 0 THEN n::text END
    FROM (SELECT *, (row_number() OVER (ORDER BY started_at DESC))::int AS n
          FROM conversations) AS numbered
    WHERE n % 17 = 0
    """,
    """
    INSERT INTO feedback (conversation_id, kind, rating, created_at)
    SELECT id, 'resolved', CASE WHEN n % 5 = 0 THEN -1 ELSE 1 END, started_at
    FROM (SELECT *, (row_number() OVER (ORDER BY started_at))::int AS n FROM conversations) AS c
    WHERE n % 3 = 0
    """,
    """
    UPDATE conversations SET handoff_ticket_id = handoffs.ticket_id
    FROM handoffs
    WHERE handoffs.conversation_id = conversations.id AND handoffs.ticket_id IS NOT NULL
    """,
    """
    INSERT INTO admin_actions (actor_email, action, target, details, created_at)
    SELECT (ARRAY['asha@example.com','ravi@example.com','meera@example.com'])[1 + n % 3],
           (ARRAY['mode_set','setting_changed','notice_pinned','issue_closed',
                  'challenge_refreshed'])[1 + n % 5],
           (ARRAY['normal','DAILY_SPEND_CAP_USD','4','failed:all','7'])[1 + n % 5],
           '{"reason": "drill"}', now() - n * interval '37 minutes'
    FROM generate_series(5000, 1, -1) AS n
    """,
    """
    INSERT INTO issues (key, reason, topic, users, replies, opened_at, last_seen_at)
    VALUES ('not_covered:invites', 'not_covered', 'invites', 14, 19, now() - interval '5 hours',
            now()),
           ('uncited:proctoring', 'uncited', 'proctoring', 9, 11, now() - interval '1 day', now()),
           ('failed:all', 'failed', NULL, 7, 12, now() - interval '2 hours', now())
    """,
    """
    INSERT INTO issues (key, reason, topic, conversation_id, users, replies, last_seen_at)
    SELECT 'high_stakes:' || id, 'high_stakes', 'billing_plans', id, 1, 1, now()
    FROM conversations ORDER BY started_at DESC LIMIT 1
    """,
    """
    INSERT INTO challenges (canonical_url, title, organiser, state, last_checked_at,
                            last_check_result, created_by)
    SELECT 'https://www.hackerearth.com/challenges/hackathon/event-' || n, 'Hackathon ' || n,
           'Organiser ' || n, CASE WHEN n % 3 = 0 THEN 'archived' ELSE 'live' END, now(),
           'unchanged', 'ops@example.com'
    FROM generate_series(1, 150) AS n
    """,
    """
    INSERT INTO challenge_versions (challenge_id, content_hash, fetched_url, page_text, details,
                                    validation, extraction_model, prompt_version, review_state,
                                    is_published)
    SELECT id, repeat('b', 64), canonical_url, repeat('Page text. ', 500),
           jsonb_build_object('title', title, 'organiser', organiser, 'summary', 'A hackathon.',
                              'facts', '[]'::jsonb, 'faqs', '[]'::jsonb),
           '{}', 'seed', 'seed', 'approved', true
    FROM challenges
    """,
    """
    INSERT INTO challenge_phases (version_id, position, name, starts_at, ends_at, date_precision,
                                  source_text)
    SELECT id, p, 'Round ' || p, now() + (p * 7 - 10) * interval '1 day',
           now() + (p * 7 - 5) * interval '1 day', 'exact', 'Round dates'
    FROM challenge_versions CROSS JOIN generate_series(0, 2) AS p
    """,
    "ANALYZE",
]


def seed(connection: Connection) -> None:
    for statement in _STATEMENTS:
        connection.exec_driver_sql(statement.replace("%", "%%"))

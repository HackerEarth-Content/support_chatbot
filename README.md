# HackerEarth Support Assistant

A support chatbot for HackerEarth **candidates and event participants**. It answers from the
candidate articles of the help centre, from reviewed hackathon and hiring-challenge pages, and
from support's standard answers. What only staff can do, it sends to the support team.

**Status:** not production ready. See [Before going live](#before-going-live).

## How the bot works

```mermaid
flowchart TD
    Q[Candidate message] --> P{Asks for a person?}
    P -- yes --> H[Handoff form]
    P -- no --> G[Safety check]
    G -- blocked --> B[Fixed reply]
    G -- ok --> L[Look up help articles and events]
    L --> W[Write the answer from what was read]
    W --> C[Output filter and fact check]
    C --> R[Streamed reply with links]
    R -- only staff can act --> H
    R -- not covered --> O[Offers Talk to a person]
    R --> F[Did this solve your issue?]
    H --> T[Candidate edits the note, then a HubSpot ticket]
```

1. **Safety check.** A small model (Haiku) labels every message. Prompt injection, data
   extraction, cheating requests, abuse and self-harm get a fixed reply.
2. **Lookup.** The model sees a table of contents of the help centre and the list of live events,
   and reads only the sections or event it needs.
3. **Answer.** Written only from what was read and from `SUPPORT_POLICIES` in
   `services/agent.py` (shortlisting, results, re-attempts). Links are included. Times are
   converted on the server to the candidate's time zone; the model does no date arithmetic.
4. **Checks.** Links, personal data and prompt leaks are filtered. High-risk replies are held
   until a fact check passes; a sample of the others is checked too.
5. **Handoff.** Asking for a person opens the form at once. A request only staff can act on
   (extend or reopen a test, re-evaluate, change account details, refunds) is answered first,
   then the form opens. The candidate confirms the note before anything is sent.
6. **Feedback.** One "Did this solve your issue?" per chat; the answer closes the chat.

Candidates' message text is **never stored**. Recent turns live in memory (or Redis without
persistence) for follow-up questions. Counts, topics and costs are stored without text.

### Which help articles it can use

The sync keeps only candidate articles, using the reviewed category lists in
`kb_pipeline/audience.py`. A new HubSpot category is left out and reported until someone adds it
to a list. A sync that would drop many articles is rejected.

### Events (hackathons and hiring challenges)

Once a day (and on startup) every live or upcoming event on hackerearth.com's events list is
added. An admin can also paste a link on the console's **Challenges** page, on hackerearth.com or
any other public https website:

1. The page is fetched (the daily job: HackerEarth hosts only; private and internal addresses are
   always refused) and a model extracts the timeline and facts. Each fact must quote the page
   word for word.
2. An event the daily job adds goes into the bot unless a check blocks it; a hand-added one waits
   as a draft until an admin approves it. One event is stored once, whatever link is used.
3. Pages are re-checked every 6 hours, hourly near a date. Wording changes publish
   themselves; changed dates, eligibility, prizes or team size wait for review, and the bot
   withholds them meanwhile.
4. Events are archived 14 days after their last date, which takes them out of the bot. After 90
   days archived, unpublished versions are deleted; the event, its links and its last published
   version are kept.

`/challenges/<type>/<name>/` and `/lp/challenges/<name>` links work. `/community/challenges/`
pages render in the browser and are **not supported yet**.

### Admin console

Overview, issues, review queue, help-centre snapshots and blocklist, pinned notices, challenges,
handoffs (why, about what, and whether a ticket was created), kill switch, settings, audit log.

## Before going live

- Set `HUBSPOT_TICKETS_KEY` (without it no ticket is created) and `ALERT_WEBHOOK_URL`.
- Set `ENVIRONMENT=production` (turns off the test-token route and API docs).
- The platform must sign candidate tokens and embed the widget.
- Give candidates with a running timer an urgent support route.
- Check that opening the widget does not trigger proctoring flags.
- Load test, and move the console from the shared admin token to company sign-in.
- Legal sign-off on retention and on what goes into tickets.

In replays of past tickets (model-judged, December 2026) the bot solved 37% of questions
written during a test (2% wrong) and 27% of event questions (11% wrong). Start with the former.

## Layout

Everything backend lives in `backend/`; run every backend command from there.

```
backend/                     Python 3.13+ · FastAPI · SQLAlchemy 2 (async) · Alembic · uv
  main.py                    the only production entry point: `uvicorn main:app`
  core/                      cross-cutting infrastructure
    config.py                Settings (pydantic-settings, env vars then backend/.env)
    database.py              async engine + sessions (psycopg 3, pooler-safe)
    orm.py                   the schema: every table, edited here only
    scheduler.py             scheduled jobs started by main.py (KB sync every 15 min)
    logging.py               structlog: JSON outside development
    http_retry.py            retry policy for external APIs (HubSpot)
    auth.py                  chat caller identity from the widget's signed JWT; keyed user/IP hashes
    request_limits.py        request body size cap (413)
  api/                       HTTP layer only: thin routers that call services
    health_routes.py         /health (liveness), /ready (DB up + active KB snapshot)
    admin_routes.py          ops console API (ADMIN_API_TOKEN + X-Admin-Actor): overview, review queue,
                             controls, audit log, data erasure
    chat_routes.py           /v1/conversations: start, transcript, send (reply streams as SSE)
  services/                  business logic used by routers
    knowledge_base.py        reads the active KB snapshot (sections, table of contents)
    kb_view.py               per-snapshot in-memory view: sections, ToC, BM25 index
    retrieval.py             BM25 keyword search over sections
    router.py                Claude table-of-contents router (offline evals only)
    agent.py                 chat agent: read_sections / search_kb / read_challenge, support policies
    challenges.py            live events: status and countdowns computed per message
    handoff.py               handoff rules, HubSpot tickets, handoff report
    feedback.py              thumbs and the one review per chat
    chat.py                  chat turns: storage by audience, llm/tool telemetry, degraded mode
    turn_stream.py           SSE transport: background replies, numbered events, resume
    rate_limit.py            per user / IP / tenant / global request limits (Postgres)
    erasure.py               deletes one user's data on request
    alerts.py                severity-1 security and spend-spike alerts
    retention.py             purges expired transcripts, resume events, counters
    output_guard.py          stream filter (links, PII, canary) and grounding check
    input_guard.py           Haiku classifier on every message: block, end session, security events
    pricing.py               LLM cost from the model_prices table
    redaction.py             strips personal data before storing text
  kb_pipeline/               HubSpot Knowledge Base sync
    client.py                async HubSpot KB API client (paging, retries)
    audience.py              which articles are for candidates
    pipeline.py              servable filter, category mapping, versioned snapshots in Postgres
    sections.py              article HTML -> Markdown sections (one per <h2>)
    enrichment.py            Claude summaries + example questions per section, after each sync
  challenge_pipeline/        hackerearth.com event pages
    fetching.py              allowed links, redirects, events feed
    extraction.py            timeline and facts, checked against the page
    pipeline.py              add, re-check, review, archive
  evals/                     offline evaluation: golden set, red-team set, retrieval comparison,
                             input guard accuracy, chat latency benchmark;
                             not in the Docker image
  migrations/                Alembic (created by `alembic init`; revisions by autogenerate only)
  tests/                     all tests, mirroring the package layout
  alembic.ini · pyproject.toml · uv.lock · Dockerfile · docker-compose.yml · .env.example
frontend/                    pnpm workspace: apps/widget, apps/console, packages/brand
data/                        git-ignored: offline analysis only
```

No API module has a `__main__` block (only offline tools in `evals/`, which the image excludes). Production runs exactly two things from the same image:
`alembic upgrade head` as a release step, then `uvicorn main:app`.

## Backend setup

```bash
cd backend
cp .env.example .env                 # add DATABASE_URL (any Postgres 18) and HUBSPOT_SERVICE_KEY
uv sync
uv run alembic upgrade head          # migrates the database in DATABASE_URL
uv run pytest                        # own throwaway Postgres container (needs Docker), never DATABASE_URL
uv run uvicorn main:app --reload     # first KB sync runs on startup; then GET /ready
uv run pre-commit install            # ruff on every commit
docker compose up -d --build         # redis → migrate → api, console, widget (see below)
```

## Chat API

Set `ANTHROPIC_API_KEY`, `CHAT_JWT_SECRET` and `IDENTITY_HASH_KEY` in `backend/.env` (random,
32+ bytes each; keep the hash key stable); without them the chat routes return 503. Set one
`PROMPT_CANARY` per deployment so replicas share the prompt cache. The widget's backend signs a
short-lived HS256 JWT per session (claims: `sub`, `persona`, `channel`, `tenant_id`, `exp`, and
for customers optionally `email`, used only to link a handoff ticket to their HubSpot contact;
see `core/auth.py`) and sends it as a bearer token.

```
POST /v1/conversations                           -> 201 {"id", "resumable"}
POST /v1/conversations/{id}/messages             {"text", "screenshot"?, "timezone"?, "page_url"?}
                                                 -> text/event-stream
GET  /v1/conversations/{id}/messages             transcript (customers only)
GET  /v1/conversations/{id}/turns/{turn}/events  resume (customers only; Last-Event-ID or ?after=)

id: 1  event: metadata  {"conversation_id", "turn_id", "resumable"}
id: 2  event: status    {"tool": "read_sections"}        (while it reads the help centre)
id: n  event: text      {"delta": "..."}                 (answer, streamed)
       event: sources   [{"article_id", "title", "url"}]
       event: done      {"message_id", "flags"}          (message_id null for community users)
       event: error     {"message"}                      (unexpected failure)
": keep-alive" comment every 15 s
```

Use a fetch-based SSE client in the widget (e.g. `@microsoft/fetch-event-source`): native
`EventSource` cannot POST or send the bearer token. On a dropped stream, customers reconnect to
the resume route with the last `id` received. Errors: 401 bad token, 403 community user on a
customer-only route, 404 not your conversation, 409 reply already running / conversation ended,
413 body too large, 429 rate or concurrency limit (`Retry-After`), 503 this server is at
`MAX_RUNNING_TURNS_PER_PROCESS` (`Retry-After`), 422 screenshot not a readable image. Messages
are at most 2,000 characters. Customers' transcripts and reply events are stored (redacted);
candidates' message text is never stored.

**Screenshots.** Optional on a message: PNG, JPEG or WebP, base64, at most 5 MB (the
send-message route alone accepts bodies up to 7 MB). Each one is re-encoded as PNG at most
1568 px a side (metadata such as GPS dropped) and shown to the input guard and the agent with
that message only. Candidates' screenshots are never stored; customers' are kept 30 days in S3
(`SCREENSHOT_BUCKET`, SSE-KMS; add a 30-day expiry lifecycle rule as a backstop), deleted by the
daily purge and by erasure. Without a bucket they go to `SCREENSHOT_LOCAL_DIR` (development).

**Handoff to support.** `POST /v1/conversations/{id}/handoff/draft` returns
`{"summary", "email_required"}`; `POST /v1/conversations/{id}/handoff {"summary",
"contact_email"?}` creates a HubSpot ticket with the redacted transcript (201 `{"ticket_id"}`;
again returns the same ticket, 200). `contact_email` is needed when the token carries no email; a typed address is marked unverified
and never linked to a HubSpot contact.
Needs `HUBSPOT_TICKETS_KEY`, a private-app key with tickets write and contacts read. Erasure
does not delete tickets already in HubSpot. Limits are in `services/rate_limit.py`, retention
periods in `core/config.py`.

**Feedback and analytics.** `PUT /v1/conversations/{id}/turns/{turn_id}/feedback`
`{"rating": "up"|"down", "comment"?}` and `PUT /v1/conversations/{id}/resolution
{"resolved": bool}` (204; the first answer stands and closes the chat, a second gets 409).
Every turn records its topic (tagged by the Haiku input guard), outcome, flags, sections read,
articles cited, cost and timings, with no message text, for every audience.
`GET /v1/admin/insights?days=30` (admin token) runs the queries in `services/insights.py`:
most asked topics, outcomes and resolved rate per topic (resolved only from the user's own
answer, shown with the response rate), most cited articles with their ratings, weakest topics,
documentation gaps, cost and latency per topic, a daily health line (volume, speed, cost,
failure rates) and usage per company. Point a dashboard tool at the same SQL.

**Long conversations.** The agent sees the last 20 messages. For customers, older messages are
folded into a short summary by Haiku after the reply, and the next turn gets it.

**Kill switch and spend cap.** `PUT /v1/admin/mode {"mode": "normal"|"search_only"|"off",
"reason"?}` takes effect on every replica within 10 s: search_only answers with help-centre
search links and no model calls, off points users to support. `DAILY_SPEND_CAP_USD` switches
to search_only by itself for the rest of the UTC day. `GET /v1/admin/mode` shows the mode, why,
and today's spend.

**Ops controls** (admin token; take effect on the next message): pinned notices
(`/v1/admin/notices`; `show_banner` also shows the text, at most 200 characters, at the top of the
widget, served by `GET /v1/conversations/banners`), article blocklist (`/v1/admin/blocked-articles/{id}`), KB rollback
(`/v1/admin/kb/snapshots/{id}/activate`, which pauses new-content activation until
`PUT /v1/admin/kb/activation {"paused": false}`).

**Events and handoffs** (admin token): `GET|POST /v1/admin/challenges`, `GET .../feed`,
`GET .../{id}`, `POST .../{id}/refresh`, `POST .../{id}/versions/{vid}/approve|reject`,
`PUT .../{id}/state`; `GET /v1/admin/handoffs?days=30`.

**Ops console API.** Every admin change must send `X-Admin-Actor: <work email>` (422 without
it) and is written to the audit log (`admin_actions`) in the same transaction; erasures record
counts only. Read routes:
- `GET /v1/admin/overview?days=7`: this period, the previous one, how
  its conversations ended (silent ones split by signals, never counted as solved), the last hour,
  and the mode.
- `GET /v1/admin/issues`, `POST /v1/admin/issues/{id}/close`: what needs a person
  (`services/issues.py`, scanned every 5 minutes, no model calls). One issue per risky
  conversation (self-harm, prompt leak, or a billing, data or security question the user said
  wasn't solved), and one per problem or topic that reaches `ISSUE_MIN_USERS` users in 24 hours
  and `ISSUE_SPIKE_MULTIPLIER` times the previous week's daily average. Each alerts once through
  `ALERT_WEBHOOK_URL`; many-users issues close themselves after 3 quiet days.
- `GET|POST /v1/admin/question-analysis`: the latest analysis of customer questions, or run one
  now (`services/question_analysis.py`, also once a day). The model names themes and suggests next
  steps; counts, ratings and cited articles are computed from the replies. One model call over at
  most 400 redacted questions; candidates' questions are never stored, so they are not in it.
- `GET /v1/admin/review-queue?days=14&state=open|reviewed|all&reason=&topic=&persona=&cursor=`:
  replies rated down, withheld, ungrounded, not covered, uncited, failed or blocked, newest
  first, with open counts per reason (`next_cursor` for paging).
- `GET /v1/admin/conversations/{id}`: redacted transcript (customers only), replies, feedback.
- `GET /v1/admin/audit-log?before_id=&limit=50`.
- `PUT|DELETE /v1/admin/turns/{id}/review {"verdict", "note"?}`: record or clear a verdict.

Live settings: `GET /v1/admin/settings` lists the limits that can change without a deploy
(spend cap and alerts, grounding sample rate, messages per conversation, replies at once per
user), each with its bounds, default and who changed it; `PUT /v1/admin/settings/{name}`
(`{"value": n}`, 422 out of bounds) and `DELETE` (back to the env default) are audited. Every
replica reads changes within 10 seconds; model choice, secrets and retention stay env-only.
`GET /v1/admin/live` is an event stream (`pulse` every 5 s: live counts, mode, newest audit id)
that keeps open consoles current.

The console itself is `frontend/apps/console`, a standalone app with its own container (see
`frontend/README.md`). `docker compose up -d --build` in `backend/` runs the whole application against the
`DATABASE_URL` in `backend/.env`: API :8000, console :8080, widget test page :8081, Redis :6380.

**Deployment (streaming).**
- `CORS_ALLOWED_ORIGINS`: the widget's origins (platform app, community page), as a JSON list.
- Several replicas: set `REDIS_URL` so candidates' follow-up context is shared. That Redis must
  not persist (`--save "" --appendonly no`) and needs a `maxmemory` eviction policy, as in
  `docker-compose.yml`. Resumes on another replica wake on Postgres NOTIFY; no sticky sessions.
- Load balancer: idle timeout above 15 s (the keep-alive interval; 60 s+ recommended), no
  response buffering, HTTP/2 to browsers (HTTP/1.1 allows 6 open streams per domain).
- Deploys: SIGTERM gives open streams 60 s (`--timeout-graceful-shutdown`), then detached
  customer replies `TURN_DRAIN_SECONDS`; set the orchestrator's stop grace period to 100 s.
- Load test: `CHAT_JWT_SECRET=... uv run python -m evals.load_test --users N` (about $0.03 a
  user); Gate C is 2x the expected peak.
- Client IPs: set `FORWARDED_ALLOW_IPS` to the load balancer's address range, or every user
  shares the load balancer's IP and its per-IP rate limit.
- Tracing: the image runs under `opentelemetry-instrument` (HTTP routes, SQL, and model and
  HubSpot calls). Off by default; set `OTEL_SDK_DISABLED=false` and
  `OTEL_EXPORTER_OTLP_ENDPOINT` to the collector.
- CI (`.github/workflows/`): `ci.yml` runs lint, migrations (`alembic check`) and tests on every
  pull request; `eval-gate.yml` runs `python -m evals.gate` (input guard on the red-team set,
  about $0.05) when prompts, models or evals change. Needs the `ANTHROPIC_API_KEY` secret.

**Operations.** `POST /v1/admin/erasures {"user_id": "<the chat token's sub>"}` with
`Authorization: Bearer <ADMIN_API_TOKEN>` deletes everything stored for that user and returns
counts (data requests). Alerts for severity-1 security events and spend spikes go to
`ALERT_WEBHOOK_URL` (Slack-compatible) and the error log every minute.

LLM cost is computed from the `model_prices` table (official prices, never in code). Load them
once per database with `psql "$DATABASE_URL" -f sql/model_prices_2026-12-14.sql` (from
`backend/`); a price change is a new file with a new `valid_from`. Rows
`<model>:fast` (Opus fast mode) and `<model>:long-prompt` (Haiku 5.5 prompts over 100k tokens)
are used when they apply. A model with no row is recorded at 0 with a `model_price_missing`
warning.

## Database changes

1. Edit `backend/core/orm.py` only.
2. `uv run alembic revision --autogenerate -m "<what changed>"`: never write or hand-edit a revision.
3. `uv run alembic upgrade head`, then `uv run pytest` (`tests/core/test_migrations.py` fails if the ORM and migrations drift).

## Code style (backend)

- `uv run ruff format && uv run ruff check && uv run pytest` (from `backend/`) must pass before every commit (pre-commit runs ruff).
- Layering: `api/` only parses requests and calls a service; logic lives in `services/` or a `*_pipeline/`; clients for external APIs live in the pipeline that owns them; settings come from `core.config.settings`, never from `os.environ`.
- Descriptive names everywhere, tests included: `article`, `category_id`, `client`, never `a`, `c`, `r`.
- Module docstrings say what the module owns and any verified API quirks (with the date checked).
- Module-private constants (`_PAGE_SIZE`, `_MAX_ATTEMPTS`) at the top; no magic numbers in logic.
- Every new branch, parser or loop gets a test in `backend/tests/`; external APIs are faked (`httpx.MockTransport`), the database is the real migrated Postgres inside a rolled-back transaction.

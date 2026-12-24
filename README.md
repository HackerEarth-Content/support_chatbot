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
    H --> T[Candidate sends it: HubSpot ticket, then a note added for support]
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
5. **Handoff.** The form never opens by itself. Asking for a person, or a request only staff can
   act on (extend or reopen a test, re-evaluate, change account details, refunds; answered first),
   puts a "Raise a support ticket" button under the reply. The candidate gives an email, and if
   they like the test and what went
   wrong; nothing is sent until they press Send. The note for support is written after that.
6. **Feedback.** One "Did this solve your issue?" per chat; the answer closes the chat. It is not
   asked while the bot is asking a question.

There are no accounts: every chat is an anonymous session. Questions and answers are stored with
personal details removed and deleted after 90 days (`TRANSCRIPT_RETENTION_DAYS`), so a reload
keeps the chat and support can read what went wrong. Screenshots are never stored.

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

`/challenges/<type>/<name>/`, `/lp/challenges/<name>` and `/community/challenges/` links work.
Community pages draw themselves in the browser, so their embedded event record is read.

### Admin console

Overview (with system health and what users are asking), issues (urgent, unanswered and
repeated, raised to support repeatedly, each with its replies; an article outline to copy),
handoffs (who was pointed to support, and tickets raised), Platform AI cost (by day, model, use
and step of a reply), help-centre snapshots and blocklist, pinned notices, challenges, kill
switch and feature switches, settings, audit log by month, week and day. Light theme.

### Speed

Every API route starts its response within 250 ms (p95). Slow work (handoff send, event
add, refresh and feed, question analysis, article outline) answers `202 {"job_id"}` when it isn't
ready at once; poll `GET /v1/conversations/{id}/jobs/{job_id}` or `GET /v1/admin/jobs/{job_id}`.
A job that answers 202 is recorded in `jobs`, so any replica can answer the poll; the work runs in
the process that started it, and a crash loses it (send again). The 30 and 90 day
overviews and insights are stored (`overview_summaries`) and recomputed every 5 minutes. Slower responses are
logged as `slow_request`. `uv run pytest tests/test_latency.py -s` (from `backend/`) seeds 90 days
at 300 conversations a day and prints each route's p95, with models, HubSpot and page fetches
replaced by slow stand-ins. A 5 MB photo-like screenshot can take about 300 ms; an ordinary
screenshot takes about 100 ms. The Cloudflare bot check is an outside call and isn't measured.

## Before going live

- Set `HUBSPOT_TICKETS_WRITE_KEY` and `SUPPORT_PIPELINE_ID` (without them no ticket is created) and `ALERT_WEBHOOK_URL`.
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
    auth.py                  anonymous session tokens; keyed session/IP hashes
    request_limits.py        request body size cap (413)
  api/                       HTTP layer only: thin routers that call services
    health_routes.py         /health (liveness), /ready (DB up + active KB snapshot)
    admin_routes.py          ops console API (ADMIN_API_TOKEN + X-Admin-Actor): overview, review queue,
                             controls, audit log, data erasure
    session_routes.py        /v1/session: anonymous sessions behind the bot check
    chat_routes.py           /v1/conversations: start, transcript, send (reply streams as SSE)
  services/                  business logic used by routers
    knowledge_base.py        reads the active KB snapshot (sections, table of contents)
    kb_view.py               per-snapshot in-memory view: sections, ToC, BM25 index
    retrieval.py             BM25 keyword search over sections
    agent.py                 chat agent: read_sections / search_kb / read_challenge, support policies
    challenges.py            live events: status and countdowns computed per message
    handoff.py               handoff rules, HubSpot tickets, handoff report
    feedback.py              thumbs and the one review per chat
    chat.py                  chat turns: redacted storage, llm/tool telemetry, degraded mode
    turn_stream.py           SSE transport: background replies, numbered events, resume
    rate_limit.py            per session / IP / global request limits (Postgres)
    erasure.py               deletes one session's data on request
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
  evals/                     offline evaluation: golden set, red-team set,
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
docker compose up -d --build         # migrate → api, console, widget (see below)
```

## Chat API

Set `ANTHROPIC_API_KEY`, `CHAT_JWT_SECRET` and `IDENTITY_HASH_KEY` in `backend/.env` (random,
32+ bytes each; keep the hash key stable); without them the chat routes return 503. Set one
`PROMPT_CANARY` per deployment so replicas share the prompt cache.

The widget gets its own token: `GET /v1/session` -> `{"turnstile_site_key"}`, then
`POST /v1/session {"turnstile_token"?}` -> `{"token"}`, an HS256 JWT for a random session id,
valid 24 hours, sent as a bearer token. With `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`
(Cloudflare Turnstile) set, a session needs a passed bot check; with `ENVIRONMENT=production`
both keys are required (503 without). New sessions are limited per IP.

```
POST /v1/conversations                           -> 201 {"id"}
POST /v1/conversations/{id}/messages             {"text", "screenshot"?, "timezone"?, "page_url"?}
                                                 -> text/event-stream
GET  /v1/conversations/{id}/messages             transcript
GET  /v1/conversations/{id}/turns/{turn}/events  resume (Last-Event-ID or ?after=)

id: 1  event: metadata  {"conversation_id", "turn_id"}
id: 2  event: status    {"tool": "read_sections"}        (while it reads the help centre)
id: n  event: text      {"delta": "..."}                 (answer, streamed)
       event: sources   [{"article_id", "title", "url"}]
       event: done      {"message_id", "flags"}
       event: error     {"message"}                      (unexpected failure)
": keep-alive" comment every 15 s
```

Use a fetch-based SSE client in the widget (e.g. `@microsoft/fetch-event-source`): native
`EventSource` cannot POST or send the bearer token. On a dropped stream, reconnect to
the resume route with the last `id` received. Errors: 401 bad or expired token, 404 not your conversation, 409 reply already running / conversation ended,
413 body too large, 429 rate or concurrency limit (`Retry-After`), 503 this server is at
`MAX_RUNNING_TURNS_PER_PROCESS` (`Retry-After`), 422 screenshot not a readable image. Messages
are at most 2,000 characters. Transcripts and reply events are stored redacted.

**Screenshots.** Optional on a message: PNG, JPEG or WebP, base64, at most 5 MB (the
send-message route alone accepts bodies up to 7 MB). Each one is re-encoded as PNG at most
1568 px a side (metadata such as GPS dropped) and shown to the input guard and the agent with
that message only. Screenshots are never stored. An image clearly about something
else gets a fixed reply and is listed under "Unrelated image". A chat takes 5 images
(`MAX_IMAGES_PER_CONVERSATION`, "Images per chat" in the console), refused ones included.

**Handoff to support.** `POST /v1/conversations/{id}/handoff/form` records that the form was
opened and returns `{"test_reference"}`; `POST /v1/conversations/{id}/handoff {"contact_email",
"test_reference"?, "details"?}` creates a HubSpot ticket with the redacted transcript (201
`{"ticket_id"}`; again returns the same ticket, 200), closes the chat (further messages get 409),
counts it as resolved, then adds a short model-written note to it.
The address's domain must accept mail (else 422). `details` is at most 500 characters, and at least
10 when there is no chat to send (else 400). The typed address is marked unverified, goes to the ticket only and is never linked to a HubSpot
contact.
Sending answers `202 {"job_id"}` when slow (see Speed). HubSpot gets 5 s in all.
Needs `SUPPORT_PIPELINE_ID` (the only pipeline tickets are created in; `HUBSPOT_TICKET_STAGE`
picks the stage within it) and
`HUBSPOT_TICKETS_WRITE_KEY`, a private-app key with the `tickets` scope (create,
update and search: after a timeout it looks for the ticket before creating another). Erasure
does not delete tickets already in HubSpot. Sending a message with the same `client_message_id`
again follows the first reply instead of starting a second one. Limits are in `services/rate_limit.py`, retention
periods in `core/config.py`.

**Feedback and analytics.** `PUT /v1/conversations/{id}/turns/{turn_id}/feedback`
`{"rating": "up"|"down", "comment"?}` and `PUT /v1/conversations/{id}/resolution
{"resolved": bool}` (204; the first answer stands and closes the chat, a second gets 409).
Every turn records its topic (tagged by the Haiku input guard), outcome, flags, sections read,
articles cited, cost and timings, with no message text, for every audience.
`GET /v1/admin/insights?days=30` (admin token) runs the queries in `services/insights.py`:
most asked topics, outcomes and resolved rate per topic (resolved: a support ticket or the
user's own "yes", shown with the response rate), most cited articles with their ratings, weakest topics,
documentation gaps, cost and latency per topic, a daily health line (volume, speed, cost,
failure rates). The 30 and 90 day reports are the stored ones, up to 5 minutes old. Point a dashboard
tool at the same SQL.

**Long conversations.** The agent sees the last 20 messages. Older messages are
folded into a short summary by Haiku after the reply, and the next turn gets it.

**Kill switch and spend cap.** `PUT /v1/admin/mode {"mode": "normal"|"search_only"|"off",
"reason"?}` takes effect on every replica within 10 s: search_only answers with help-centre
search links and no model calls, off points users to support. `DAILY_SPEND_CAP_USD` switches
to search_only by itself for the rest of the UTC day. `GET /v1/admin/mode` shows the mode, why,
and today's spend.

**Ops controls** (admin token; take effect on the next message): pinned notices
(`/v1/admin/notices`; `show_banner` also shows the text, at most 200 characters, behind a bell in the
widget header, served by `GET /v1/conversations/banners`), article blocklist (`/v1/admin/blocked-articles/{id}`), KB rollback
(`/v1/admin/kb/snapshots/{id}/activate`, which pauses new-content activation until
`PUT /v1/admin/kb/activation {"paused": false}`).
Feature switches: `GET /v1/admin/controls` (switches and mode history),
`PUT /v1/admin/controls/switches/{SCREENSHOTS_ENABLED|HANDOFF_ENABLED|DAILY_EVENT_SYNC_ENABLED}
{"enabled"}`.

**Events and handoffs** (admin token): `GET|POST /v1/admin/challenges`, `GET .../feed`,
`GET .../{id}`, `POST .../{id}/refresh`, `POST .../{id}/versions/{vid}/approve|reject`,
`PUT .../{id}/state`, `PUT .../{id}/updates` (organiser updates the page lacks); `GET /v1/admin/handoffs?days=30`.

**Ops console API.** Every admin change must send `X-Admin-Actor: <work email>` (422 without
it) and is written to the audit log (`admin_actions`) in the same transaction; erasures record
counts only. Read routes:
- `GET /v1/admin/overview?days=7`: this period, the previous one, how
  its conversations ended (silent ones split by signals, never counted as solved), the last hour,
  and the mode.
- `GET /v1/admin/costs?days=7`: model spend over whole UTC days: the total, each day by use and
  model, and the cost of replies. The overview reports the same figure.
- `GET /v1/admin/health`: the last help-centre sync, event pages that failed their last check,
  and tickets created or failed in 7 days.
- `GET /v1/admin/issues`, `POST /v1/admin/issues/{id}/close`: what needs a person
  (`services/issues.py`, scanned every 5 minutes, no model calls). One issue per risky
  conversation (self-harm, prompt leak, or a billing, data or security question the user said
  wasn't solved), and one per no-answer problem (not covered, withheld, failed, no source) or
  topic surge that reaches `ISSUE_MIN_USERS` users in 24 hours and `ISSUE_SPIKE_MULTIPLIER` times
  the previous week's daily average. Rule handoffs and replayed test tickets don't count.
  `GET /v1/admin/issues/support` lists topics raised to support repeatedly in 7 days;
  `POST /v1/admin/issues/{id}/suggestion` drafts an article outline (one model call). Each alerts once through
  `ALERT_WEBHOOK_URL`; many-users issues close themselves after 3 quiet days.
- `GET|POST /v1/admin/question-analysis`: the latest analysis of questions, or run one
  now (`services/question_analysis.py`, also once a day). The model names themes and suggests next
  steps; counts, ratings and cited articles are computed from the replies. One model call over at
  most 400 redacted questions.
- `GET /v1/admin/review-queue?days=14&state=open|reviewed|all&reason=&topic=&cursor=`:
  replies rated down, withheld, ungrounded, not covered, uncited, failed or blocked, newest
  first, with open counts per reason (`next_cursor` for paging).
- `GET /v1/admin/conversations/{id}`: redacted transcript, replies, feedback.
- `GET /v1/admin/audit-log?before_id=&limit=50&day=`, and `GET /v1/admin/audit-log/summary`
  (counts per day, action and person).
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
`DATABASE_URL` in `backend/.env`: API :8000, console :8080, widget test page :8081.

**Deployment (streaming).**
- `CORS_ALLOWED_ORIGINS`: the origins of the pages that call it, as a JSON list.
- Several replicas: resumes on another replica wake on Postgres NOTIFY; no sticky sessions.
- Load balancer: idle timeout above 15 s (the keep-alive interval; 60 s+ recommended), no
  response buffering, HTTP/2 to browsers (HTTP/1.1 allows 6 open streams per domain).
- Deploys: SIGTERM gives open streams 60 s (`--timeout-graceful-shutdown`), then detached
  replies `TURN_DRAIN_SECONDS`; set the orchestrator's stop grace period to 100 s.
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

**Operations.** `POST /v1/admin/erasures {"conversation_id": "<id>"}` with
`Authorization: Bearer <ADMIN_API_TOKEN>` deletes everything stored for the
session that had that conversation and returns counts (data requests). Alerts for severity-1 security events and spend spikes go to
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

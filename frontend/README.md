# Frontend

A pnpm workspace of two standalone apps (Vite, React, TypeScript) and the brand package they
share, in the HackerEarth Design System v1 (cream ground, brand black, navy accent, orange only
for the main action; Bricolage Grotesque, Geist and JetBrains Mono, self-hosted).

```
apps/widget/      chat widget (iframe + embed.js)
apps/console/     ops console (its own app, server and container)
packages/brand/   @support/brand: design tokens, icons, the JSON fetch helper
```

- **Chat widget** (`apps/widget`): runs in an iframe that `embed.js` adds to the host page.
  Replies stream (`@microsoft/fetch-event-source`, because `EventSource` can't send the bearer
  token); replies resume after a dropped connection; the message POST is never
  retried. Markdown is sanitised with DOMPurify (tag allowlist, https links only, no images).
  Screenshots: paste, drop or attach (PNG, JPEG, WebP), downscaled in the browser to 1568 px.
- **Ops console** (`apps/console`): overview, issues, handoffs, Platform AI cost, challenges,
  help-centre snapshots and blocklist, pinned notices, kill switch, **live settings** (spend cap and alerts,
  grounding sample, per-user limits; every server uses a change within 10 seconds), audit log.
  It holds one event stream to `GET /v1/admin/live`: the "right now" counters and the mode
  banner update every 5 seconds, and every open page reloads when anyone records a change. Sign
  in with your work email and the admin token; both stay in the tab's `sessionStorage`.

## Embedding the widget

```html
<script type="module" src="https://<widget host>/embed.js"></script>
<script type="module">
  HackerEarthSupport.mount({
    widgetUrl: "https://<widget host>/widget.html",
    apiBase: "https://<api host>",
    supportUrl: "https://<support page>", // shown when the assistant can't help
    question: "Test link not opening?", // optional: one question for this page, above the button
  });
</script>
```

The widget gets its own anonymous session from the API, after the Cloudflare Turnstile check
when one is configured, and keeps it for the tab; the host page passes no identity.

## Development

```bash
pnpm install
pnpm dev:widget   # http://127.0.0.1:5173
pnpm dev:console  # http://127.0.0.1:5174
pnpm typecheck && pnpm test && pnpm build   # every package
```

Both dev servers proxy `/v1` to the API on 127.0.0.1:8000. `apps/widget/demo.html`
(development only, not built) is a stand-in host page: `/demo.html?open`.

## The whole application with Docker Compose

From `backend/`, with `DATABASE_URL` (your Postgres) set in `backend/.env`:

```bash
docker compose up -d --build
```

| Address | What |
|---|---|
| http://localhost:8080 | ops console: sign in with your work email and `ADMIN_API_TOKEN` |
| http://localhost:8081 | a test page with the chat widget (bottom right) |
| http://localhost:8000 | API (`/docs` in development) |

Migrations run before the API starts. `DATABASE_URL` must be reachable from inside the
containers: `localhost` there is the container itself, so for a database on this machine use
`host.docker.internal`. Set that form as `COMPOSE_DATABASE_URL` in `backend/.env` and keep
`DATABASE_URL` as `localhost` for running things on the host; compose prefers the former.

The widget gets an anonymous session from `POST /v1/session`; in development with no Turnstile
keys there is no bot check. To deploy, set `ENVIRONMENT=production`, `TURNSTILE_SITE_KEY` and
`TURNSTILE_SECRET_KEY`, build the widget without `WITH_DEMO`, and set `FRAME_ANCESTORS` to the
sites that embed it.

## The console in production

`apps/console/Dockerfile` builds the app and serves it from nginx on port 8080, which also
proxies `/v1` to `API_UPSTREAM` (unbuffered, for the live stream), so the console and the API
share one origin and need no CORS. Build it from `frontend/`:

```bash
docker build -f apps/console/Dockerfile -t support-console .
docker run -p 8080:8080 -e API_UPSTREAM=http://api:8000 support-console
```

`backend/docker-compose.yml` runs it as the `console` service. To host the static files
elsewhere instead, build with `VITE_API_BASE=<api origin>` and add that origin to the API's
`CORS_ALLOWED_ORIGINS`.

## Serving (headers to set)

- Widget pages: `Content-Security-Policy: default-src 'self'; connect-src <api origin>;
  script-src 'self' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com;
  img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors <embedding
  sites>`.
- Console: set by its nginx config (`frame-ancestors 'none'`, `connect-src 'self'`). Keep it
  off the public internet (VPN or SSO proxy) until the console has SSO.
- The API's `CORS_ALLOWED_ORIGINS` must list the widget's and the console's origins.

# Trading AI — backend

FastAPI backend for the private single-user trading co-pilot.
**It never places, modifies or cancels orders**; broker and feed
access are read-only GETs. Deterministic code computes risk
numbers; the vision model proposes levels and the backend
validates them against structure-engine facts (data-first, Phase
R4) before guards have the final veto. No predicted win rate.

System overview: `../docs/ARCHITECTURE.md`. Production runbook:
`../docs/PRODUCTION_SETUP.md`.

## Layout

- `main.py` (162 lines) — app creation, middleware, lifespan
  (migrations + session worker), router wiring only.
- `routers/` — 14 domain routers: health, auth, safety, plans,
  analysis, selftest, sessions, voice, journal, performance,
  scorecard, backtest, news, feed. Route paths are full literals.
- `deps.py` — shared dependencies and process-wide store
  singletons; kill-switch / news-guard / entry-block helpers.
- `services/` — thin orchestration where it is real: analysis,
  scorecard, session, tick (`apply_tick`, shared by HTTP and the
  worker), voice. CRUD routers call stores directly.
- Domain: `structure.py` (structure engine), `data_first.py`
  (fact layer + conflict rules), `analysis.py`, `feed.py`
  (OANDA v20 read-only, generic REST adapter, labelled
  simulated), `news_calendar.py` (fail-closed guard, FMP
  adapter), `scorecard.py`, `trailing.py` (one trailing-stop
  rule for monitor/backtest/scorecard), `session_worker.py` +
  `session_events.py`, `hardening.py`, `auth.py`, `broker.py`
  (read-only), `voice.py`, `backtest.py`, `performance.py`,
  `risk_engine.py`, `rulebook.py`, `notifications.py`.
- Persistence: `db.py`, `repositories.py`, `store.py`,
  `migrations/` (`001_initial.sql`, `002_scorecard.sql`).

## API surface (all auth-gated except `/health`, login, logout)

- `GET /health` — secret-free per-subsystem state.
- `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`.
- `GET /safety/status`, `POST /safety/kill-switch`,
  `POST /risk/calculate`.
- `/strategies…` (plans, incl. `/active`, `/{id}/activate`),
  `/trade-plans…` (setups).
- `POST /analysis/screenshot`, `POST /analysis/multi-timeframe`,
  `GET /analyses`, `GET /ai-usage/today`,
  `POST /structure/analyse`, `POST /analysis/self-test`.
- `/monitoring/sessions…` — create/list/get, idempotent
  `POST /{id}/frame`, SSE `GET /{id}/events`, confirm-entry,
  took-trade, close-trade, decline, stop, reset; `/tick` is a
  deprecated wrapper. `/notifications…`.
- `/voice/sessions…`, `POST /voice/speak`.
- `/journal…`, `GET /performance`, `GET /scorecard`,
  `POST /scorecard/resolve`, `/backtests…`, `GET /news/events`.
- `GET /feed/status|price|candles|instruments|structure`,
  `GET /broker/status|account|positions` (read-only).

Auth: single-user password (`APP_PASSWORD_HASH` or
`APP_PASSWORD`) + `APP_COOKIE_SECRET`; signed httpOnly cookie,
30 days, `SameSite=Lax` + `Secure` in production behind the
frontend `/api` proxy. Login lockout 5 failures → 15 minutes
(persisted). Rate limits: analysis 30/min, voice 60/min,
self-test 3/min. `/docs`, `/redoc`, `/openapi.json` are 404 in
production.

## Persistence

Postgres via `DATABASE_URL` only. Production (Render, or
`ENVIRONMENT=production`) refuses to start without it — one
FATAL log line, then exit; no silent JSON fallback. Production
`DATABASE_URL` is Supabase free Postgres through the **session
pooler (port 5432, `sslmode=require`)**; the transaction pooler
(6543) breaks advisory locks. No Supabase client or keys exist
in code. Migrations run at startup under advisory lock 727272;
manual: `python -m migrate`. One JSONB table per collection plus
`app_meta` singletons (kill switch, AI usage, login lockout,
active plan) and `schema_migrations`.

Legacy JSON-file store code is reachable only via explicit-path
construction in tests; the running app never uses it. Voice
transcripts are in Postgres; recorded audio is local files under
`data/runtime/voice/` (ephemeral on Render free; object storage
is an open item).

## Session worker

Asyncio task in the lifespan; advances active sessions from
server candles every `SESSION_WORKER_TICK_SECONDS` (default 15),
per-session Postgres advisory-lock lease
(`pg_try_advisory_lock(727273, crc32(session_id))`), event
detection, one throttled analysis per burst, SSE out. No feed
configured = `waiting_no_feed`, nothing fabricated. Provider
failure = WAIT with backoff. On Render free it pauses while the
instance sleeps. See `../docs/SESSION_WORKER.md`.

## Feed and calendar

Priority: MT5 bridge candles supplied by the browser (the worker
does not poll the bridge), OANDA v20 read-only
(`OANDA_API_KEY` + `OANDA_ACCOUNT_ID`, practice base by default,
forming bar dropped, honest 503 when unconfigured), generic REST
adapter (`FEED_*`), then screenshot-only. Simulated data is
explicit-only and labelled. Live OANDA practice shapes were
verified 11 Dec 2026 via a connector surrogate, **not** from
backend env; the live-practice checklist below is still open
because OANDA keys are not set on Render.

News guard fails closed (`unconfigured` / `provider_down` /
`unmappable` / `blackout` / `ok` / `off`); no free calendar tier
exists; FMP Starter is the cheapest unlock. Per-plan news mode
automatic (default) vs manual is the owner's pending decision.
See `../docs/NEWS_CALENDAR.md`.

## AI providers

Primary and optional second opinion behind one interface
(`ANALYSIS_PRIMARY_PROVIDER`, `ANALYSIS_SECOND_PROVIDER`).
Model names are env-only with no hard-coded fallback:
`OPENAI_VISION_MODEL` is required for OpenAI, `ANTHROPIC_MODEL`
for Anthropic. Ensemble is downgrade-only. `AI_DAILY_COST_CAP`
(USD) is checked before every call when set; spend persists in
Postgres. Production reality (20 Dec 2026): OpenAI configured
but credits exhausted (self-test 429
`credit_balance_exhausted`), Anthropic not set, cost cap not yet
set — set it before the next run once credits are added.

## Run and test

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
# export env vars from .env.example (names/placeholders only);
# without DATABASE_URL outside production, in-memory store
.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
.venv/bin/python -m pytest -q
.venv/bin/python scripts/selftest.py   # provider self-test CLI
```

Docker: `python:3.12-slim`, `uvicorn main:app --port 8000`
(fixed port). Render Blueprint: `../render.yaml` (free plan,
health check `/health`, every env var `sync: false`, database
deliberately not declared).

## Live-practice checklist (open, needs OANDA keys on Render)

1. Set `OANDA_API_KEY` + `OANDA_ACCOUNT_ID` (practice) on Render;
   redeploy; `/health` feed should leave `unconfigured`.
2. `GET /feed/status`, `/feed/instruments`, `/feed/price`,
   `/feed/candles` for a major pair; confirm closed candles only.
3. Start a live monitoring session; confirm the worker log shows
   candle-sourced ticks instead of `waiting_no_feed`.
4. Confirm index/crypto symbol mapping on the practice account
   (it listed 68 FX pairs only when checked 11 Dec 2026).

## Environment variables

Names, defaults and where they are set:
`../docs/ARCHITECTURE.md` (catalogue) and `.env.example`
(placeholders). Secrets are server env only — never in the repo,
the client, or chat.

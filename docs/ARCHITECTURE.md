# Architecture — Trading AI co-pilot (Phase R, 20 Dec 2026)

Private, single-user live trading co-pilot. It reads charts and market
data, proposes and validates trade setups, and instructs the trader.
**It never places, modifies or cancels orders** (decision D2, 10 Dec
2026; order-placement code was deleted, broker access is read-only).
Deterministic code computes every risk number. The AI proposes levels;
the backend validates them against engine facts and hard guards. When
anything is unconfirmed or unreadable the verdict is WAIT. There is no
predicted win rate anywhere in the system; the only win rates shown are
measured from closed journal trades and backtests.

This document describes the system as built and deployed at Phase R
close. Anything not yet proven live is labelled as such. Historical
documents (`AUDIT_REPORT_2026-12-09.md`,
`PHASE1_SECURITY_AUTH_PLAN.md`) describe superseded designs and are
kept for the record only.

## Production topology (live, $0)

```text
Phone / browser (PWA, installable)
  │  HTTPS, first-party cookie
  ▼
Vercel — Next.js frontend  (my-trading-ai-by-muse.vercel.app)
  │  /api/* rewrite → BACKEND_ORIGIN (server-only env var)
  ▼
Render free — FastAPI backend (Docker, rootDir backend, Frankfurt)
  │  DATABASE_URL (Postgres wire protocol only)
  ▼
Supabase free Postgres — session pooler, port 5432, sslmode=require
```

- Supabase is used **only as a Postgres host** through `DATABASE_URL`.
  There is no Supabase client, no Supabase API key and no `SUPABASE_*`
  variable anywhere in the code (grep-verified; a guard test asserts
  the absence). The session pooler (5432) is required; the transaction
  pooler (6543) breaks the session-level advisory locks used for
  migrations and the session-worker lease.
- The frontend never calls the backend cross-origin in production:
  `frontend/next.config.mjs` rewrites `/api/:path*` to
  `${BACKEND_ORIGIN}/:path*`, so the session cookie is first-party on
  the Vercel origin (`HttpOnly; Path=/; SameSite=Lax; Secure`, 30
  days). `NEXT_PUBLIC_API_URL` must stay unset on Vercel; setting it
  switches the browser to direct cross-origin calls and breaks logout
  under `SameSite=Lax` (observed live 20 Dec 2026, fixed by deleting
  the variable and redeploying; logout then phone-verified).
- Render free sleeps after ~15 minutes idle; the first request wakes
  it (~1 minute). The session worker pauses while the instance
  sleeps. Always-on needs a paid Render instance (~$7/mo); that is a
  documented limit, not a silent upgrade — nothing is billed.
- Supabase free: 500 MB database, no automatic backups, project
  pauses after roughly a week of low activity (one-click resume).
- Vercel external rewrites have a timeout (~120 s) and a request-body
  ceiling (treat ~4.5 MB as the safe limit until verified live). A
  cold Render wake plus a slow analysis can approach the timeout on
  the first call; retrying warm works. Server-sent events through the
  Vercel rewrite are **unproven live**; the frontend falls back to
  polling server state if SSE fails.

Production state at Phase R close (20 Dec 2026): backend deploy live,
`/health` returns `database: ok`, `auth: configured`,
`ai_primary: configured`, `kill_switch: off`, `feed: unconfigured`,
`calendar: unconfigured` (overall `degraded`). Login, reload-persist
and logout were verified on the owner's phone through the proxy. A
production plan survived a redeploy (R0 evidence). The provider
self-test reached OpenAI and failed HTTP 429
`credit_balance_exhausted` — analysis is blocked on OpenAI credits,
not on code. `AI_DAILY_COST_CAP` is not yet set on Render and must be
set before the next analysis run once credits are added.

## Data flow — analysis

Order of truth (Phase R4, `backend/data_first.py`, enforced inside
`analysis.finalise_structured` so every entry point shares it):

1. **Candles and structure-engine facts** — source, symbol, timeframe,
   candle count, freshness, current price, ATR(14), bias, last
   BOS/CHoCH, dealing range / premium-discount, swings, FVGs, order
   blocks, liquidity, sweeps, anchored fib.
2. **News and risk facts** — calendar state, kill switch, daily loss,
   AI cost cap.
3. **AI chart reading** — vision model output validated against the
   facts in code. A material conflict (direction vs measured bias,
   claimed BOS/CHoCH/FVG/order-block/sweep the engine does not see,
   zone far from a measured zone, entry far from last close, stale
   candles, symbol/timeframe mismatch, model-reported disagreement)
   downgrades ENTER/GET_READY to WAIT and the UI shows both readings.
4. **Second-model agreement** — optional Anthropic second opinion,
   downgrade-only; ENTER stands only if both models agree on
   direction and levels within 0.25 × ATR(14).
5. **Guards** — final veto: kill switch, news blackout, daily loss
   limit, max trades/day, risk validation. Guards only downgrade;
   open-trade management instructions are never blocked by the kill
   switch.

Final ENTER_BUY / ENTER_SELL verdicts (after all five layers) are
captured by the scorecard and resolved deterministically against
subsequent closed candles. See `docs/DATA_FIRST_ANALYSIS.md`,
`docs/MULTI_MODEL.md`, `docs/SCORECARD.md`.

With no candle source the system runs **screenshot-only**: a visible
"Screenshot-only — lower reliability" banner and a stricter
confirmation checklist. It never presents screenshot-only output with
data-backed confidence, and the chart shows an honest empty state
instead of fake candles.

## Capture — how frames reach the server

There is **no WebRTC** anywhere in the system (no peer-connection
code exists). Capture is browser APIs plus HTTPS:

- Screenshot upload / paste (Analyse segment).
- Live screen share via `getDisplayMedia`; the browser captures
  frames and submits them over HTTPS to the idempotent
  `POST /monitoring/sessions/{id}/frame` (frame + client timestamp +
  idempotency key; a duplicate submission returns the recorded
  result with no double analysis or spend). The old two-call tick
  path remains only as a deprecated wrapper.
- Session recording (screen + mic, `.webm`) is browser-local and is
  never uploaded.
- Voice is HTTP push-to-talk (mic recording → speech-to-text →
  grounded handler → text-to-speech) plus browser Web Speech
  hands-free. See `docs/VOICE.md`.

## Session worker (Phase R3)

`backend/session_worker.py` runs as an asyncio task in the FastAPI
lifespan. Every `SESSION_WORKER_TICK_SECONDS` (default 15) it
advances active monitoring sessions from server-side closed candles
through the structure engine, detects events (liquidity sweep, BOS,
CHoCH/MSS, FVG formed/filled, order-block tapped, tick-volume spike
z > 2 vs the last 50 bars labelled "tick volume (broker)", ATR
expansion, killzone start, news approaching), and runs at most one
throttled analysis per qualifying-event burst
(`SESSION_WORKER_ANALYSIS_THROTTLE_SECONDS`, default 120) through the
same guarded pipeline as the HTTP path. Kill switch, news guard,
daily loss and cost cap apply identically. Provider failure (e.g.
429) produces WAIT with exponential backoff, never a retry storm.
With no candle source configured the worker records
`waiting_no_feed` and fabricates nothing — that is the current
production state until OANDA keys are set.

Per-session lease: Postgres session advisory lock
`pg_try_advisory_lock(727273, crc32(session_id))` on a dedicated
connection, held for one tick, so two instances never double-process
a session; the lock auto-releases if the holder dies. Worker state
is persisted on the session document, so sessions survive tab
closure and restart. Events reach the browser over SSE
(`GET /monitoring/sessions/{id}/events`, snapshot-on-connect,
heartbeat, Last-Event-ID resume) with a polling fallback. The
browser is a viewer plus optional capture source; it no longer
drives the monitoring loop with a timer.

Honest limit: on Render free the worker stops when the instance
sleeps and resumes on wake. Tab-closed continuation is proven in
local smoke tests and by the production log line
`session_worker started interval=15s analysis_throttle=120s`; a
live tab-closed session log still needs an active session plus a
configured feed, which production does not have yet. See
`docs/SESSION_WORKER.md`.

## Feed sources and priority

1. MT5 bridge candles supplied by the browser (local bridge on the
   trader's PC, read-only GET endpoints) — analysis/frame payloads
   and scorecard resolution only; the server worker does not poll
   the bridge.
2. OANDA v20 read-only (`backend/feed.py`: pricing, instruments,
   candles — GET only, forming bar dropped). Needs `OANDA_API_KEY`
   and `OANDA_ACCOUNT_ID`; practice base URL by default. Not set in
   production yet.
3. Generic REST feed adapter (legacy skeleton, `FEED_*` vars).
4. Screenshot-only mode (banner + stricter checklist).

Simulated data exists only for explicitly simulated sessions and
tests and is always labelled `SIMULATED — not live market data`; it
is never a silent fallback. Broker account/positions reads are
GET-only. Nothing in the codebase can place, modify or cancel an
order.

## News guard

Fail-closed calendar guard (`backend/news_calendar.py`): states
`unconfigured` / `provider_down` / `unmappable` / `blackout` / `ok`
/ `off`; default blackout window [T−30, T+15] minutes around
high-impact events; downgrade-only, open trades get a warning.
Neither Finnhub nor FMP free tiers cover the economic calendar
(verified from the providers' own pricing pages, 11 Dec 2026); FMP
Starter is the cheapest unlock. See `docs/NEWS_CALENDAR.md`.

Per-plan news mode — **decision pending**: the Phase R brief defines
automatic mode (calendar provider) as the default and a manual mode
(trader ticks "I checked the economic calendar" before ENTER shows)
as the alternative; the owner has not yet chosen, so automatic is
the documented default and manual mode is specified but not built.
Separately, on 11 Dec 2026 the owner chose no calendar subscription
yet and `news_filter=off` on his plan, meaning entries currently run
with no news protection by conscious choice; applying that setting
on the deployed plan is still an open manual step. The UI must say
plainly which mode is active once a calendar is configured.

## Pages (Phase R5) and theme

Real Next.js routes with a persistent authenticated shell; phone
bottom navigation (Cockpit, Plans, Journal, Review, Settings),
desktop sidebar equivalent. Deep links, back button and refresh
preserve location; legacy `?tab=` URLs redirect to their route.

| Route | Contents |
|---|---|
| `/cockpit` | Analyse / Live / Voice segments + Risk chip; status banner, capture, exact-candle chart with engine overlays, Why column, sticky controls, SSE event feed, worker status |
| `/plans`, `/plans/[id]` | One rules page; Plan / Setup / Trade terminology |
| `/journal`, `/journal/[id]` | Closed-trade journal |
| `/review` | Scorecard / Performance / Backtest |
| `/settings` | Data sources and health, kill switch, AI spend, provider self-test, read-only broker account, notifications, theme, log out |
| `/tools/risk` | Risk calculator |
| `/login` | Single-user password login |

Dark / Light / System theme: preference persisted in localStorage
(`muse-ai-theme`), default follows the phone system, pre-paint init
script prevents flash, quick toggle in the top bar and on `/login`,
segmented control in Settings. Semantic status colours (BUY, SELL,
WAIT, GET READY, STOP TRADING, MOVE STOP, TAKE PARTIAL) are always
text-labelled in both themes; WCAG AA contrast is asserted in theme
tests. Chart, bottom nav and meta theme-color follow the toggle.

Chart (Phase R6): TradingView Lightweight Charts (attribution kept)
rendered from the exact candles used in analysis; overlays (swings,
BOS/CHoCH, FVG and order-block boxes, liquidity lines,
premium/discount, anchored fib, entry/SL/TP with R:R box, news
markers) come only from engine facts, never from model pixel
guesses. Tapping an overlay shows its reason; Export PNG composites
the chart with reasons and attribution. See
`docs/CHART_OVERLAYS.md`.

PWA: manifest `start_url` `/cockpit`, standalone display, icons
generated at request time. The service worker caches the app shell
and static assets only; all `/api/*` and trading data are
network-only, navigations are network-first with an honest offline
page ("do not trade on this screen"). Real-phone install from the
deployed site is still an open manual check.

## Backend module map

`backend/main.py` (162 lines) is app creation, middleware, lifespan
and router wiring only. Fourteen routers in `backend/routers/`
(health, auth, safety, plans, analysis, selftest, sessions, voice,
journal, performance, scorecard, backtest, news, feed); shared
dependencies in `backend/deps.py`; a thin service layer in
`backend/services/` where orchestration is real (analysis, scorecard,
session, tick, voice) — plain CRUD routers call stores directly.
Domain modules: `structure.py` (structure engine), `data_first.py`
(fact layer and conflict rules), `feed.py`, `news_calendar.py`,
`scorecard.py`, `trailing.py` (one deterministic trailing-stop rule
shared by monitor, backtest and scorecard), `hardening.py` (kill
switch, rate limits, login lockout), `auth.py`, `db.py`,
`repositories.py`, `store.py`.

Auth: single-user password (`APP_PASSWORD_HASH` or `APP_PASSWORD`)
plus `APP_COOKIE_SECRET`, signed httpOnly cookie, 30 days, on every
route except `/health` and the auth endpoints. Login lockout after
5 failures (15 minutes, persisted). `/docs`, `/redoc` and
`/openapi.json` return 404 in production. Rate limits: analysis
30/min, voice 60/min, self-test 3/min. `/health` is secret-free and
reports per-subsystem state.

## Persistence

Postgres via `DATABASE_URL` only; production refuses to start
without it (one clear FATAL log line, then exit — no silent JSON
fallback). One JSONB table per collection (`strategies`, `analyses`,
`trade_plans`, `monitoring_sessions`, `voice_sessions`,
`notifications`, `journal_entries`, `backtest_runs`,
`broker_positions`, `scorecard_calls`) plus `app_meta` singletons
(active plan, broker account snapshot, AI daily usage, kill switch,
login lockout) and `schema_migrations`. Migrations
(`backend/migrations/001_initial.sql`, `002_scorecard.sql`) run
automatically at startup, serialised by advisory lock 727272;
manual run: `cd backend && python -m migrate`.

Legacy JSON-file store code remains reachable only through
explicit-path construction used by tests; the running app never
reads or writes JSON stores. Deleting it waits until the Postgres
import is verified against production data. Voice transcripts are
in Postgres; recorded audio is local files under
`backend/data/runtime/voice/`, which is ephemeral on Render free —
object storage is an open item.

## Environment variables (names only)

Backend (Render): `DATABASE_URL`, `APP_PASSWORD_HASH` (or
`APP_PASSWORD`), `APP_COOKIE_SECRET`, `COOKIE_SECURE`,
`COOKIE_SAMESITE`, `COOKIE_MAX_AGE_SECONDS`, `CORS_ORIGINS`,
`OPENAI_API_KEY`, `OPENAI_VISION_MODEL` (required, no hard-coded
fallback), `OPENAI_BASE_URL`, `ANALYSIS_PRIMARY_PROVIDER`,
`ANALYSIS_SECOND_PROVIDER`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`,
`ANTHROPIC_BASE_URL`, `ANTHROPIC_MAX_TOKENS`, `AI_DAILY_COST_CAP`,
`OPENAI_INPUT_PRICE_PER_1K_USD`, `OPENAI_OUTPUT_PRICE_PER_1K_USD`,
`ANTHROPIC_INPUT_PRICE_PER_1K_USD`,
`ANTHROPIC_OUTPUT_PRICE_PER_1K_USD`, `OANDA_API_KEY`,
`OANDA_ACCOUNT_ID`, `OANDA_BASE_URL`, `FEED_API_KEY`,
`FEED_BASE_URL`, `FEED_PROVIDER`, `CALENDAR_PROVIDER`,
`CALENDAR_API_KEY`, `VOICE_STT_MODEL`, `VOICE_TTS_MODEL`,
`VOICE_TTS_VOICE`, `NOTIFY_WEBHOOK_URL`, `PAPER_ACCOUNT_BALANCE`,
`TRADING_KILL_SWITCH`, `ANALYSIS_RATE_LIMIT_PER_MINUTE`,
`VOICE_RATE_LIMIT_PER_MINUTE`, `SELF_TEST_RATE_LIMIT_PER_MINUTE`,
`LOGIN_MAX_FAILED_ATTEMPTS`, `LOGIN_LOCKOUT_MINUTES`,
`API_DOCS_ENABLED`, `SCORECARD_EXPIRY_BARS`,
`SESSION_WORKER_ENABLED`, `SESSION_WORKER_TICK_SECONDS`,
`SESSION_WORKER_ANALYSIS_THROTTLE_SECONDS`, `ENVIRONMENT`.
`render.yaml` declares these `sync: false` (names only, no values,
database deliberately not declared so a Blueprint sync cannot create
or bill one).

Frontend (Vercel): `BACKEND_ORIGIN` (server-only, required in
production; build/start fails loudly without it).
`NEXT_PUBLIC_API_URL` is local direct-API development only and must
be unset in production.

Secrets are server environment variables only — never in the repo,
never in the client, never in chat. Model names are env-only; no
model name is hard-coded.

## Tests

Backend `cd backend && python -m pytest -q`; frontend
`cd frontend && npm test`; typecheck `npx tsc --noEmit`; build
`npm run build` (needs `BACKEND_ORIGIN` in production mode). Final
Phase R counts are recorded in `docs/FINAL_REPORT.md` from actual
runs, not copied forward.

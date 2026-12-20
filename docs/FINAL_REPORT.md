# Trading AI — Final Report (Steps 1–7)

Written 20 Dec 2026, at the end of Step 7 (self-test + checklist
cleanup), the last step of the 9 Dec 2026 brief. Product: a
private, single-user live trading co-pilot. **It never places,
modifies or cancels orders — the user decides and clicks.** No
predicted win rate anywhere; the only probabilities shown are
measured (scorecard, journal, backtest) with sample sizes.

Evidence rule used throughout: "built" means code pushed to
`main` with the head SHA and test counts from that step; "live"
is claimed only where a live check actually ran. Everything else
is listed under Not built / Known limits with its blocker and
owner. Full step-by-step evidence: `CHECKLIST_LIVE_COPILOT.md`.

## Built (with heads)

Original build (Features 1–12, 9 Dec 2026): live screen
monitoring, multi-timeframe top-down analysis, structured AI
analysis with hard guards, strategy rulebook (ICT/SMC/Fib/Wyckoff/
price action/S&D/trend), saved-plan editor, instrument-aware lot
sizing, read-only MT5 bridge, structure engine, hands-free voice,
session recording, trade management, journal/performance/backtest.
Heads and evidence per feature are in the checklist.

Audit fixes:

| Step | What | Head | Tests at the step |
| --- | --- | --- | --- |
| D2 | All order placement removed; Broker tab read-only | `46a2b99b` | backend 455, frontend 124/124 |
| 1 | Postgres persistence via `DATABASE_URL` (Supabase removed; PR #1 files deleted 11 Dec, head `ac765ae0`) | `e631c2f1` | backend 496 with live-DB tests, frontend 124/124 |
| 2 | OANDA v20 read-only feed + server-side structure | `0857aec5` | backend 549 + 15 skipped, frontend 124/124 |
| 3 | News/economic-calendar guard, fail-closed | `81673d1e` | backend 596 + 15 skipped, frontend 128/128 |
| 4 | Multi-model second opinion + spend tracking + daily cost cap | `ea73be2b` | backend 618 + 15 skipped, frontend 132/132 |
| 5 | Scorecard: every ENTER call resolved vs closed candles | `e9455b0c` | backend 651 + 16 skipped, frontend 140/140 |
| — | Complete frontend redesign (dark terminal, phone-first) | `eb0c55f6` | frontend 140/140 |
| — | Price-precision fix (shared formatter) | `22b31b98` | frontend 147/147 |
| — | Installable PWA (network-only trading data) | `6f680e89` | frontend 154/154 |
| 6 | Trailing stop + hardening (kill switch, daily loss limit, rate limits, login lockout, docs lockdown, secret-free `/health`) | `826d32a5` | backend 674 + 16 skipped, frontend 156/156 |
| 7 | Provider self-test (UI + CLI, synthetic chart) + checklist cleanup + this report | this commit | backend 691 + 16 skipped, frontend 160/160, `tsc` clean, `next build` passes |

Step 7 detail: `docs/SELF_TEST.md`. The self-test runs one real
analysis on a deterministic synthetic chart (rendered in code, no
binary asset) through the primary provider only, respects
`AI_DAILY_COST_CAP` before the call, records spend labelled
`self-test`, is auth-gated and rate-limited at 3/minute, reports
kill-switch state without being blocked by it, and names the
exact missing env var when unconfigured. Its verdict proves the
pipeline, not trading quality.

## Not built / not yet proven live

Each item stays explicitly open in the checklist's "Not done"
list with blocker and owner. Summary:

- **Production environment incomplete (owner: Techboy, Render
  dashboard).** Per his original brief, the app password,
  `OPENAI_API_KEY` and CORS are set in production — his statement,
  not independently verified by us. Still to set/confirm, in
  unblocking order below.
- **Real API-key end-to-end analysis** — never run through the
  backend; all analysis verification is mock-based until the
  self-test + a real chart run in production.
- **Live second opinion, live calendar data, live scorecard
  resolution, live OANDA from the backend's own env** — built and
  fixture/mock-tested; live runs need the env vars / paid calendar
  subscription. Exact commands: `docs/SELF_TEST.md`.
- **No-data-loss-on-restart in production** — proven at the
  repository layer by tests (incl. live-Postgres variants that
  skip without `TEST_DATABASE_URL`, and Step 1's local Postgres 16
  verification); the Render redeploy demo still needs
  `DATABASE_URL` set. Exact steps: `docs/SELF_TEST.md`.
- **Real-browser / real-MT5 / real-phone checks** — screen share,
  voice, recording, bridge against a real terminal, redesign and
  PWA install on Techboy's phone against the deployed site.
- **Voice audio object storage** — recordings are local files;
  production object storage is an open item.
- **Legacy JSON store cleanup** — `backend/data/runtime/` JSON
  files and the legacy JSON store paths remain for tests/import;
  delete runtime files only after verifying the Postgres import.
- **CI workflow trigger line** — `.github/workflows/backend-tests.yml`
  still carries the old `feat/supabase-persistence` trigger; the
  GitHub integration cannot edit workflow files (403), so this is
  a manual GitHub UI edit.

## Known limits

- The AI cannot draw on the chart; it gives prices to draw.
- Voice (browser path) works only in Chrome/Edge; recording does
  not capture the AI's synthetic voice (screen + mic only).
- Monitor AI calls are throttled (20s floor, 8s with a trade open
  or GET READY, or the model's `nextCheckSeconds`) — not
  tick-by-tick, by design, to bound API cost.
- The MT5 bridge is local-only (Windows PC + terminal); the
  deployed app falls back to OANDA candles, then screenshots.
- Trailing stop needs a confirmed pullback swing; a straight run
  after TP1 keeps the breakeven stop and says so.
- Rate limits are in-memory (a restart clears the windows); the
  spend cap, kill switch and login lockout persist in Postgres.
- Cost figures are estimates (env prices or the labelled estimate
  table), never the provider's exact bill.
- The self-test verdict is on a synthetic chart — pipeline proof
  only. Scorecard hit rates need 30+ resolved calls before they
  mean anything ("too few to judge" below that); backtests are
  "rule engine only, not the AI's live judgment".
- Index/crypto OANDA symbol mappings use standard names, unverified
  on this FX-only practice account.

## Production env still needed (names only, unblocking order)

1. `DATABASE_URL` — Render Postgres connection string. Without it
   the production backend refuses to start, by design. This
   unblocks persistence, the spend counter, kill switch, scorecard.
2. Confirm `APP_COOKIE_SECRET`, `COOKIE_SECURE=true`,
   `COOKIE_SAMESITE=None` (password + CORS already set per
   Techboy's brief) — then test the deployed login end to end.
3. `OPENAI_VISION_MODEL` — required since Step 4 (no hard-coded
   fallback); `OPENAI_API_KEY` already set per his brief. Then run
   the self-test (Analyse tab or `python scripts/selftest.py`).
4. `AI_DAILY_COST_CAP` — set a hard daily spend ceiling before
   regular live use.
5. `OANDA_API_KEY` + `OANDA_ACCOUNT_ID` — live prices/candles,
   structure, scorecard resolution.
6. Second opinion (optional): `ANTHROPIC_API_KEY`,
   `ANTHROPIC_MODEL`, `ANALYSIS_PRIMARY_PROVIDER`,
   `ANALYSIS_SECOND_PROVIDER`.
7. Calendar (paid, optional): `CALENDAR_PROVIDER=fmp` +
   `CALENDAR_API_KEY`; until then set `news_filter=off` on the
   deployed plan or new entries block fail-closed by design.

## Exact next actions for Techboy, in order

1. Render dashboard: create/attach Postgres, set `DATABASE_URL`;
   confirm the cookie vars above; redeploy; confirm `GET /health`
   shows database `ok` and auth `configured`.
2. Log in on the deployed frontend (phone), confirm the workspace
   loads; install the PWA from the deployed HTTPS site and launch
   it from the home screen.
3. Set `OPENAI_VISION_MODEL` + `AI_DAILY_COST_CAP` on Render;
   run the self-test from the Analyse tab; record verdict/latency/
   cost. Then analyse one real chart screenshot.
4. Restart demo: note a plan + journal entry, redeploy the
   backend, confirm both survive and the spend counter did not
   reset (`docs/SELF_TEST.md`).
5. Set OANDA vars; run the live-practice checklist
   (`backend/README.md`); confirm `structure_source: "oanda"`.
6. Apply `news_filter=off` on the deployed plan (until a calendar
   subscription is chosen).
7. Optional, when ready: Anthropic second-opinion vars + a real
   ENTER-proposing analysis; FMP Starter + calendar vars + the
   `/news/events` check.
8. Manual cleanups: remove the stale workflow trigger line in the
   GitHub UI; delete legacy `backend/data/runtime/` JSON only
   after verifying the Postgres import; real-MT5 bridge checks on
   the Windows PC (`mt5-bridge/README.md`).

## Phase R0 update (20 Dec 2026) — production not yet green

Independent audit at `91fbc058` proved from Render logs that
every deploy since Step 1 is `update_failed`: production has no
`DATABASE_URL` and no Postgres, so the backend correctly refuses
to start; only the old pre-Step-1 build is live. R0 code work
(this commit): one clear `FATAL: DATABASE_URL is not set…` log
line before the startup traceback; `render.yaml` Blueprint
declaring the service (Docker, `rootDir: backend`, free plan,
Frankfurt, `healthCheckPath: /health`) and every env var name
with `sync: false` (database deliberately not declared, so a
Blueprint sync cannot create/bill one without Techboy's
free-vs-paid decision); all non-historical Supabase references
removed from code and env docs (historical mentions kept only in
the audit report, Phase 1 plan, checklist/final-report history);
migrations advisory-locked, still automatic + idempotent at
startup (`python -m migrate` manual alternative);
`docs/PRODUCTION_SETUP.md` with exact ordered phone steps.
**Not done:** production green itself — pending Techboy's
database-plan decision, `DATABASE_URL` set on Render, health
check path set, and a deploy of the new head showing **live**
with login/self-test/plan-survives-redeploy evidence.

## Phase R1 update (20 Dec 2026) — first-party cookies via /api proxy

R0 closed first (production green: deploy `091f954d` live, /health
database ok, login works, plan survived redeploy — confirmed by
Techboy 20 Dec). R1 code (this commit): `frontend/next.config.mjs`
rewrites `/api/:path*` → server-only `BACKEND_ORIGIN`;
`lib/api.ts` defaults to the same-origin `/api` base
(`NEXT_PUBLIC_API_URL` set = direct-API mode, local dev escape
hatch). All API calls go through the one `request()` helper
(auth, analysis + multipart uploads, monitoring, voice,
scorecard, self-test, safety) — grep proof: the only other
`fetch` in the frontend is the local MT5 bridge (D3). No
WebSocket/SSE exists. Cookie in production becomes first-party:
`HttpOnly; Secure; SameSite=lax; Path=/; Max-Age=2592000`
(Lax over Strict: no state-changing GETs, JSON content-type
blocks simple cross-site posts, Strict risks embedded-browser
login loops). CORS stays for direct-API mode only. PWA service
worker already treated `/api/` as network-only (now asserted
explicitly; cache version bumped to `muse-ai-v2`).
Production build without `BACKEND_ORIGIN` fails loudly — never
silently localhost.

Evidence: backend 697 passed + 16 skipped (695 baseline + 2 new
cookie-attribute tests), frontend 168/168 (160 + 8 new
proxy/base tests), `tsc` clean, `next build` passes. Local
end-to-end (real backend + production frontend build,
`BACKEND_ORIGIN=http://127.0.0.1:8000`, curl through
`http://127.0.0.1:3100/api/*`): health 200, protected 401
without cookie, login 200 with the Set-Cookie attributes above,
`/api/auth/me` + `/api/strategies` 200 with cookie, logout 200
clearing with matching attributes (`Max-Age=0`), protected 401
after, wrong password 401 with no Set-Cookie, multipart
screenshot upload through the proxy reaches the backend (401
without cookie; 503 vision-unconfigured with cookie — no
provider call made).

**Not done:** env application + live proof. Parent/Techboy:
Vercel add `BACKEND_ORIGIN=https://my-trading-ai-by-muse.onrender.com`,
delete `NEXT_PUBLIC_API_URL` if present, redeploy; Render set
`COOKIE_SAMESITE=Lax`, keep `COOKIE_SECURE=true`, redeploy.
Then real-device Safari/Brave login check — the proof R1 exists
for. Proxy limits: Vercel external-rewrite timeout ~120s
(sleeping free Render + slow analysis can approach it on first
call); treat ~4.5MB as the safe request-body ceiling until
verified live (1280px JPEG frames are normally far under it; a
large uploaded PNG is the realistic risk). Exact steps:
`docs/PRODUCTION_SETUP.md` Phase R1 section.

## Phase R2 update (20 Dec 2026) — backend router split, no behaviour change

R1 closed first (Vercel redeploy Ready/Production confirmed by
Techboy's screenshot, Render `COOKIE_SAMESITE=Lax` + redeploy live,
`/api/health` HTTP 200 through the proxy, Render `/health` database
ok; his phone login retest pending in parallel — R2 touches no
cookie/CORS/proxy behaviour). R2 splits the 4,717-line `backend/main.py`
into: `main.py` 154 lines (app creation, middleware, lifespan, router
wiring in original route-table order); `backend/deps.py` (359 lines —
shared dependencies + process-wide store singletons, same function
objects re-exported from `main` so test `dependency_overrides` keyed
on `main.get_*` work unchanged); `backend/routers/` by domain — auth,
safety (incl. the risk calculator), plans (strategies + trade-plans),
analysis (incl. structure endpoint + AI usage), sessions (incl.
notifications), feed (incl. read-only broker desk), news, journal,
performance, scorecard, backtest, voice, selftest, health (every
listed domain had routes; no empty routers invented; domains holding
two router objects are included at their original route-table
positions); `backend/services/` thin service layer only where
orchestration is real — analysis (structure/context/vision/second
opinion/ensemble), scorecard (capture/resolution), session (journal
close, plan<->session sync — callable without HTTP, ready for the R3
worker), voice (context/action/turn). CRUD routers (plans, journal,
performance, backtest, news, feed, health, auth, safety) call their
store/repository directly; wrapping those would be pass-through
theatre.

Evidence of no behaviour change: route inventory (method+path+name,
68 entries including docs routes) captured before and after — diff
identical, same order; mechanical extraction proof — all 4,088
non-blank lines of the old main.py body are present verbatim in the
new modules, the only edits being `@app.` -> `@router.` decorator
receivers plus generated import headers/docstrings; backend pytest
697 passed + 16 skipped (exact R1 baseline, zero test files changed —
not even imports); frontend 168/168 untouched, `tsc` clean,
`next build` passes.

**Not done:** Render redeploy of this head + `/health` verification
(parent, after push); Techboy's R1 phone login retest still pending.
R3 (server-side session worker) not started.

## Phase R3 update (20 Dec 2026) — server-side session worker

R2 verified live by parent (Render deploy + /health database ok)
before R3 started. The browser timer no longer drives monitoring:
an asyncio worker task in the lifespan (`backend/session_worker.py`,
`SESSION_WORKER_TICK_SECONDS` default 15) advances active sessions
tab-closed from server-side closed candles (OANDA/generic feed;
labelled simulated feed for simulated sessions; MT5 bridge remains
browser-side per D3 — server bridge polling Not done) through the
structure engine, diffs snapshots into market events
(`backend/session_events.py`: liquidity sweep, BOS, CHoCH/MSS, FVG
formed/filled, order-block tapped, tick-volume spike z>2 vs 50 bars
labelled "tick volume (broker)", ATR(14) expansion >=1.5x, killzone
start, news approaching — thresholds in docs/SESSION_WORKER.md),
and runs ONE throttled analysis per qualifying burst
(`SESSION_WORKER_ANALYSIS_THROTTLE_SECONDS` default 120) through
the same guarded pipeline (cost cap before call, hard guards/news/
kill override, second opinion when configured; no screenshot —
measured structure facts only, WAIT when unconfirmed). State
advance is the shared `services/tick_service.apply_tick`, identical
for HTTP and worker. Per-session lease: Postgres advisory lock
`pg_try_advisory_lock(727273, crc32(session_id))` on a dedicated
connection (session pooler required, as migrations already do);
in-process locks without a database. No feed configured (production
today) = honest `waiting_no_feed`, nothing fabricated. Provider
429/failure = WAIT with reason + exponential backoff 60s→900s, no
retry storm. Events push over auth-gated SSE
`GET /monitoring/sessions/{id}/events` (snapshot-on-connect,
heartbeat 15s, Last-Event-ID resume; service worker network-only
for /api/; Monitoring tab subscribes with 5s polling fallback that
only reads server state). Capture is one idempotent
`POST /monitoring/sessions/{id}/frame` (client timestamp +
idempotency key/frame hash; duplicate returns recorded analysis/
transition, no double spend); old tick route deprecated (OpenAPI +
Deprecation header), session-bound screenshot/multi routes carry
Deprecation headers, standalone Analyse tab unchanged.

Evidence: backend 717 passed + 16 skipped (697 baseline + 20 new
in test_session_worker.py: each detector, baseline no-burst,
worker advance from fixture candles, throttle burst=one analysis,
429 WAIT+backoff, kill/news block, cost-cap WAIT, lease
double-process prevention, no-feed waiting, frame idempotency +
old-path equivalence + deprecation headers, SSE snapshot/heartbeat/
resume; test_auth inventory 61→63 protected routes), frontend
174/174 (168 + 6 session-events; SSE network-only asserted in pwa
tests), tsc clean, next build passes. Local smoke (real uvicorn,
worker on, simulated session): worker log lines, SSE snapshot and
persisted worker status verified; smoke caught and fixed a
duplicate-order-block tap re-fire.

**Not done / limits:** production feed still unconfigured, so live
sessions wait honestly until OANDA keys are set; OpenAI credits
exhausted (429) so worker analysis WAITs with backoff until topped
up; SSE through the Vercel rewrite not yet proven live (buffering/
timeout risk documented, polling fallback in place); Render free
sleeps ~15 min idle and the worker stops with it — always-on needs
paid ~$7/mo, not affordable now, nothing upgraded (known limit,
docs/SESSION_WORKER.md); multi-instance HTTP store clobbering is a
pre-existing limit the lease does not claim to fix. R4 not started.

## Phase R4 update (20 Dec 2026) — data-first analysis

Order of truth inverted and enforced in code for every entry point
(screenshot, multi-timeframe, session frame, server worker — all
through `finalise_structured`): (1) candles/structure-engine facts
(`backend/data_first.py` fact layer: source, symbol, timeframe,
candle count, start/end, freshness vs screenshot timestamp, price,
ATR(14), bias/swing bias, last break, dealing range, measured
candle high/low, swings/FVG/OB/liquidity/sweeps/fib), (2) news/risk
facts (calendar, kill switch, daily loss, cost cap), (3) AI reading
validated against (1), (4) second-model agreement downgrade-only,
(5) hard guards final veto. Material conflicts downgrade
ENTER/GET_READY to WAIT with both readings in the additive
`data_first` response/record and side by side in the UI
(`DataFirstPanel` on Analyse + Monitoring): direction vs measured
bias; claimed BOS/CHoCH-MSS/FVG/order-block/sweep not measured;
drawn zone beyond 0.25xATR of a measured zone; ENTER entry beyond
1xATR from last close; entry/stop beyond 3xATR outside candle range
(target 6xATR); unreadable levels; candles stale vs screenshot
timestamp (>2 intervals); symbol/timeframe mismatch; model-reported
`fact_disagreements` (additive schema field, prompt states facts are
ground truth). Non-blocking notes (neutral bias, lagging swing bias,
premium BUY/discount SELL, unmeasured S/R) never WAIT alone —
calibration in docs/DATA_FIRST_ANALYSIS.md. Screenshot-only mode:
visible "Screenshot-only — lower reliability" banner (Analyse,
Monitoring frame, worker card via `worker.last_data_first`), stricter
checklist (all entry conditions passed with evidence, no excluded,
complete levels incl. invalidation, no waiting_for, no warnings,
bias aligned) — soft misses GET_READY, hard misses WAIT, missing
named. Management conflicts warn only, never abandon an open trade.
Scorecard shape unchanged; conflicted ENTER is WAIT, not captured.

Evidence: backend 744 passed + 16 skipped (717 baseline + 27 new
test_data_first.py: agreement, each conflict case, screenshot-only
pass/fail, guards veto, HTTP banner + scorecard intact, worker
WAIT), frontend 177/177 (174 + 3 data-first), tsc clean, next build
passes. No live provider call (OpenAI credits exhausted 429, feed/
calendar unconfigured in production); mocked vision only, nothing
fabricated.

## Phase R5 update (20 Dec 2026) — pages / phone-app redesign

Techboy's spec: the UI felt like a website, not a phone app —
features in bottom buttons like the inner Space AI, irrelevant
text removed, straightforward and easy. Dark terminal identity and
semantic status colours kept (safety banners unmistakable); the
Space's light theme was not adopted.

Real Next.js routes with a persistent shell (auth guard once,
logout phone + desktop): `/cockpit` (Analyse / Live / Voice
segmented, Risk chip), `/plans` (Plan rules / Setups) +
`/plans/[id]`, `/journal` + `/journal/[id]`, `/review`
(Scorecard / Performance / Backtest), `/settings` (data
sources/health, kill switch, AI spend, provider self-test,
read-only account, notifications, log out), `/tools/risk`,
`/login`. Root redirects to `/cockpit`; legacy `?tab=` links
redirect to their route. Phone: fixed bottom navigation
(Cockpit, Plans, Journal, Review, Settings, icons + labels,
safe-area padding); desktop: sidebar. One-word page titles; page
eyebrows/breadcrumbs/notes, workflow strip, engine card, footer
and per-tab intro paragraphs removed; Plan/Setup/Trade
terminology in the UI (no Strategy / Trade plans tabs; backend
route names unchanged). Honest warnings kept short
(screenshot-only, news unconfigured/blackout, kill switch, WAIT
reasons, no predicted win rate). MonitoringTab split: JSX panels
in `components/monitoring/panels.tsx` (397) +
`capture-panels.tsx` (566); the session state machine stays in
MonitoringTab (1,202 lines, justified — one cohesive
live-share/recording/voice/tick state machine, splitting its
logic would risk safety behaviour). PWA start_url `/cockpit`,
service worker v3 precaches `/cockpit`, `/api/*` network-only
unchanged (bare `/journal` etc. prefixes removed — they are page
routes now, API is `/api/*`).

Evidence: frontend 183/183 (177 + 6 navigation), backend
744 passed + 16 skipped unchanged, tsc clean, next build passes
(12 routes). Local e2e (real backend + production frontend
through `/api` proxy, headless Chrome): login -> /cockpit, all
five routes with correct title + active bottom nav, deep-link
refresh preserves location, legacy ?tab=Strategy -> /plans,
logout sticks (/cockpit after logout -> /login). Screenshots
phone 390px + desktop for cockpit/plans/journal/review/settings/
login in `r5-screenshots/` (local, not pushed). NOT done: R6
chart overlays; production Vercel deploy + real-phone check are
the parent's/Techboy's after push; R1 NEXT_PUBLIC_API_URL removal
still pending on his Vercel project.

## Phase R6 update (20 Dec 2026) — visual outcome chart overlays

Cockpit Analyse result + Live session render the setup with
TradingView Lightweight Charts (attribution logo + line kept,
dynamically imported client-only lazy chunk). Exact candles:
`analyse_structure` carries additive `candles` verbatim (backend
test pins passthrough); chart draws those bars only, source/
timeframe/bar count labelled, simulated labelled. Overlays from
engine facts only (`frontend/lib/chart-overlays.ts`, pure +
unit-tested): swings, BOS/CHoCH, sweeps, FVG/order-block boxes,
liquidity lines, premium/discount + equilibrium, anchored fib
retracements/extensions + golden pocket, validated entry/SL/TP
(+TP2) lines with risk/reward boxes + deterministic R:R, news
markers when calendar data exists (none in production today —
future events in reasons list). Vision zones/levels_to_draw/fib
anchors are never drawn; no annotated-screenshot feature exists,
so nothing labelled approximate. Tap marker/line/box/chip shows
its reason; Export PNG composites chart + boxes + all reasons
under the chart + attribution (Web Share or download).
Screenshot-only = "No candle data — screenshot-only" empty state,
never fake candles. Screen-reader level summary. Theme-aware for
the coming dark/light toggle: colours read from CSS variables
with dark fallbacks + optional theme prop, data-theme change
rebuilds; toggle itself is the next separate step, not built here.

Evidence: backend 745 passed + 16 skipped (744 + 1 exact-candles),
frontend 188/188 (183 + 5 chart-overlays), tsc clean, next build
passes. Fixture screenshots phone 390px + desktop in
`r6-screenshots/` (local, not pushed). NOT done: live proof needs
feed keys + OpenAI credits; news markers need calendar data;
production deploy + real-phone check after push. Docs:
docs/CHART_OVERLAYS.md.

## Dark / light mode update (20 Dec 2026)

Techboy's instruction: "Let's add dark mode and light mode feature".
Preference Dark/Light/System persists in localStorage
(`muse-ai-theme`); default follows the phone system preference
(prefers-color-scheme), manual choice overrides and sticks, System
mode follows live system changes. Pre-paint inline script in
app/layout.tsx sets `<html data-theme>` before first paint — no
flash of wrong theme, hydration-safe. Quick toggle (sun/moon +
label) in the top bar and on login; Dark/Light/System segmented
control at the top of Settings. Light theme is clean white/off-white
with electric blue accent like his Space screenshot; dark terminal
palette untouched. Status colours keep meaning in both themes
(BUY green, SELL red, WAIT amber, GET READY blue, STOP red,
MOVE STOP violet, TAKE PARTIAL orange, always text-labelled).
Every text/background pair WCAG AA in both themes, computed and
asserted in lib/theme.test.ts (light text 17.35:1 on surface,
muted 7.37:1, status labels 5.48–7.31:1; dark text 17.57:1,
muted 9.61:1, status 6.78–11.23:1). Bottom nav, sidebar, banners,
login and chart follow: SetupChart reads CSS variables and rebuilds
on data-theme change; meta theme-color flips with the toggle
(#04070d dark / #f4f7fb light). Service worker cache bumped to
muse-ai-v4, /api still network-only. Evidence: frontend 196/196
(188 + 8 theme), backend 745+16 untouched, tsc clean, next build
passes; local e2e real backend + production frontend: toggle flips
theme + meta, persists across reload, screenshots cockpit/plans/
settings/login both themes phone 390px + cockpit desktop both in
theme-screenshots/ (local, not pushed). NOT done: manifest
theme_color/background stay dark brand (static file; installed
splash only — live meta follows toggle); chart flip proven by CSS
variable flip + existing data-theme observer, no live chart
screenshot (needs feed keys + OpenAI credits); production deploy +
real-phone check after push.

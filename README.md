# Trading AI

Private, single-user live trading co-pilot. It reads the trader's
chart and market data, checks setups against the trader's own saved
plan, and gives clear instructions — including WAIT when a setup is
not confirmed. **It never places, modifies or cancels orders**
(decision D2, 10 Dec 2026; broker access is read-only).
Deterministic code computes every risk number; the AI proposes
levels and the backend validates them against structure-engine
facts and hard guards. There is no predicted win rate; measured
results come from the journal, backtest and scorecard.

Full system description: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Final state and evidence: [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md).
Production runbook: [docs/PRODUCTION_SETUP.md](docs/PRODUCTION_SETUP.md).

## Production (live, $0, 20 Dec 2026)

- Frontend: Next.js on Vercel
  (`my-trading-ai-by-muse.vercel.app`), installable PWA, phone bottom
  navigation (Cockpit, Plans, Journal, Review, Settings), dark /
  light / system theme.
- Backend: FastAPI on Render free (Docker, Frankfurt). Sleeps after
  ~15 minutes idle; first request wakes it (~1 minute); the session
  worker pauses while it sleeps.
- Database: Supabase free Postgres via `DATABASE_URL` only (session
  pooler port 5432). No Supabase client or keys in code. 500 MB, no
  automatic backups, pauses after ~a week of low activity.
- Browser calls go through the first-party `/api/*` proxy on the
  Vercel origin; the session cookie is `HttpOnly; SameSite=Lax;
  Secure`, 30 days. `NEXT_PUBLIC_API_URL` must stay unset on Vercel.
- `/health` at Phase R close: database ok, auth configured, AI
  primary configured, kill switch off, **feed unconfigured**,
  **calendar unconfigured**. The provider self-test reached OpenAI
  and failed 429 `credit_balance_exhausted` — analysis needs OpenAI
  credits, and `AI_DAILY_COST_CAP` must be set on Render before the
  next run. Anthropic second opinion is not configured.

## How it works

Order of truth: (1) candles and structure-engine facts, (2) news
and risk facts, (3) AI chart reading validated against the facts —
a material conflict is WAIT with both readings shown, (4) optional
second-model agreement (downgrade-only), (5) guards as final veto
(kill switch, news blackout, daily loss, max trades). With no
candle source it runs screenshot-only: visible lower-reliability
banner plus a stricter checklist, never fake candles.

Capture is browser APIs plus HTTPS — screenshot upload/paste, live
screen share via `getDisplayMedia` submitting frames to the
idempotent frame endpoint, browser-local session recording. There
is no WebRTC. A server-side session worker advances monitoring
sessions tab-closed from server candles (advisory-lock lease per
session, event detection, throttled analysis, SSE to the browser
with polling fallback); with no feed configured it records
`waiting_no_feed` and fabricates nothing.

The cockpit chart (TradingView Lightweight Charts, attribution
kept) renders the exact candles used in analysis with overlays
from engine facts only — swings, BOS/CHoCH, FVG/order-block boxes,
liquidity, premium/discount, anchored fib, entry/SL/TP with R:R —
tap an overlay for its reason, export PNG with reasons.

Feed priority: MT5 bridge candles via the browser, then OANDA v20
read-only, then a generic REST adapter, then screenshot-only.
Simulated data is explicit-only and always labelled. The news
guard fails closed; no free calendar tier exists (FMP Starter is
the cheapest unlock) and per-plan news mode automatic (default) vs
manual is the owner's pending decision — see
[docs/NEWS_CALENDAR.md](docs/NEWS_CALENDAR.md).

## Pages

`/cockpit` (Analyse / Live / Voice), `/plans` + `/plans/[id]`,
`/journal` + `/journal/[id]`, `/review` (Scorecard / Performance /
Backtest), `/settings` (data sources, kill switch, AI spend,
self-test, read-only account, theme, log out), `/tools/risk`,
`/login`. Deep links and refresh preserve location.

## Run locally

Backend (Python 3.12):

```bash
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt
# export env vars (see backend/.env.example); without DATABASE_URL
# outside production it uses an in-memory store
.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
```

Frontend (Node):

```bash
cd frontend
npm install
npm run dev   # BACKEND_ORIGIN defaults to http://localhost:8000
```

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
cd frontend && npm test && npx tsc --noEmit
cd frontend && BACKEND_ORIGIN=https://example.invalid npm run build
```

Final Phase R counts are in `docs/FINAL_REPORT.md`, from actual
runs.

## Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — system, data flow,
  page map, env catalogue, free-tier limits
- [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md) — per-step evidence
- [docs/PRODUCTION_SETUP.md](docs/PRODUCTION_SETUP.md) — deploy runbook
- [docs/SESSION_WORKER.md](docs/SESSION_WORKER.md),
  [docs/DATA_FIRST_ANALYSIS.md](docs/DATA_FIRST_ANALYSIS.md),
  [docs/CHART_OVERLAYS.md](docs/CHART_OVERLAYS.md),
  [docs/NEWS_CALENDAR.md](docs/NEWS_CALENDAR.md),
  [docs/MULTI_MODEL.md](docs/MULTI_MODEL.md),
  [docs/SCORECARD.md](docs/SCORECARD.md),
  [docs/HARDENING.md](docs/HARDENING.md),
  [docs/SELF_TEST.md](docs/SELF_TEST.md),
  [docs/MONITORING_LOOP.md](docs/MONITORING_LOOP.md),
  [docs/STRATEGIES.md](docs/STRATEGIES.md),
  [docs/VOICE.md](docs/VOICE.md)
- `AUDIT_REPORT_2026-12-09.md` and `PHASE1_SECURITY_AUTH_PLAN.md`
  are historical, superseded snapshots — do not build from them.

Secrets are server environment variables only: never in the repo,
never in the client, never in chat. Model names are env-only.

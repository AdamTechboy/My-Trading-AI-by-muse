# Production setup — Trading AI backend on Render (Phase R0)

Written 20 Dec 2026 after the R0 audit found every deploy since
Step 1 failing with `update_failed`. Proven cause from the Render
log: the backend refuses to start in production without
`DATABASE_URL` (correct behaviour — it must never start empty and
silently lose the journal), and production had no database. This
doc is the exact, ordered fix. Phone-friendly: every step is a
dashboard tap; no secret value ever goes in chat or in the repo.

Current service: `My-Trading-AI-by-muse` (free plan, Docker,
root directory `backend/`, region Frankfurt),
https://my-trading-ai-by-muse.onrender.com

## 1. Create the Postgres database (decision first)

Render dashboard → **New +** → **PostgreSQL** → same region as the
web service (**Frankfurt** — internal connection only works
within one region) → name e.g. `trading-ai-db`.

**Free vs paid — decide with eyes open:**

- **Free:** $0, but the database **expires 30 days after
  creation** and is **deleted after a further 14-day grace
  period** if not upgraded. Your plans, journal and scorecard
  would be deleted with it. Fine for a first green deploy and
  testing; not fine as the permanent home of your trading record.
- **Smallest paid:** about **$6/month**, no expiry. This is the
  right choice once the app holds real journal data.

Either way, the steps below are identical; upgrading later keeps
the same database.

## 2. Set DATABASE_URL

1. Open the new database → **Connections** → copy the
   **Internal Database URL** (not External — internal is faster,
   free of egress charges, and only reachable inside Render).
2. Open the web service → **Environment** → **Add Environment
   Variable**: key `DATABASE_URL`, value = paste the internal URL.
3. Never paste this value in chat, screenshots, or the repo.

Migrations (`backend/migrations/*.sql`) run **automatically at
startup**, idempotently, under a Postgres advisory lock — no SQL
to paste by hand. Manual alternative if ever needed, from a
Render shell or locally with `DATABASE_URL` set:
`cd backend && python -m migrate`.

## 3. Delete the leftover variables

In the web service → **Environment**, delete these three if
present — nothing in the code reads them; Postgres via
`DATABASE_URL` is the only persistence:

- `REQUIRE_SUPABASE`
- `SUPABASE_URL`
- `SUPABASE_SECRET_KEY`

## 4. Confirm every other variable (names only)

Already present per the R0 audit (confirm, don't re-enter):
`APP_COOKIE_SECRET`, `APP_PASSWORD_HASH`, `COOKIE_SAMESITE`,
`COOKIE_SECURE`, `CORS_ORIGINS`, `OPENAI_API_KEY`,
`OPENAI_BASE_URL`, `OPENAI_VISION_MODEL`.

Values to confirm for production (cross-origin Vercel frontend →
Render backend, until Phase R1 makes cookies first-party):

- `COOKIE_SECURE` = `true`
- `COOKIE_SAMESITE` = `None`
- `CORS_ORIGINS` = the exact Vercel frontend origin
  (`https://my-trading-ai-by-muse-adamtechboy.vercel.app`)

Set when ready (app runs without them, features fail closed and
say so): `AI_DAILY_COST_CAP` (recommended before real AI use),
`OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, `OANDA_BASE_URL`
(practice: `https://api-fxpractice.oanda.com`),
`ANALYSIS_SECOND_PROVIDER` + `ANTHROPIC_API_KEY` +
`ANTHROPIC_MODEL`, `CALENDAR_PROVIDER` + `CALENDAR_API_KEY`
(paid — see `docs/NEWS_CALENDAR.md`; until then keep the plan's
`news_filter=off`, consciously chosen, no news protection).

The full declared list lives in `render.yaml` (Blueprint,
`sync: false` — values only ever in the dashboard).

## 5. Health check path

Web service → **Settings** → **Health Check Path** → set
`/health` → save. `/health` reports database/auth/feed/calendar/
AI-provider status with no secret values.

## 6. Redeploy and verify, in order

1. **Manual Deploy → Deploy latest commit.** Wait for status
   **Live** (not `update_failed`). If it fails, the log now
   starts with one clear line, e.g.
   `FATAL: DATABASE_URL is not set — production backend cannot start…`
   — fix the named variable, redeploy.
2. Open https://my-trading-ai-by-muse.onrender.com/health —
   expect HTTP 200 with `"database": "ok"` (other checks may say
   unconfigured until their keys are set; that is honest, not
   broken).
3. Open the frontend, **log in** with the desk password.
4. Analyse tab → **Provider self-test** → run it; record
   verdict, latency and cost. (Needs `OPENAI_VISION_MODEL` set;
   respects `AI_DAILY_COST_CAP`.)
5. **Create a plan** (and a journal entry if quick).
6. **Redeploy again** (Manual Deploy → Deploy latest commit).
7. Log in again — **the plan must still be there.** That is the
   no-data-loss proof. Also confirm the AI spend counter did not
   reset.

## Known limits to plan around

- **Free web service sleeps** after ~15 minutes idle; first
  request takes ~1 minute to wake. Phase R3 (server-side session
  worker that keeps monitoring with the tab closed) **needs a
  paid, always-on instance** — a sleeping free instance cannot
  monitor a live trade.
- **Free Postgres expires** (section 1). Upgrade before day 30
  or the data is deleted after the grace period.
- Until Phase R1 (first-party cookies via Vercel rewrites),
  login depends on `COOKIE_SAMESITE=None` + `COOKIE_SECURE=true`
  and can be blocked by Safari/Brave/strict Chrome.

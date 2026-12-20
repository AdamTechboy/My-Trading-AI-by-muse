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

Values to confirm for production (Phase R1: browser → `/api/*`
on the Vercel domain → Next.js rewrite proxy → Render backend;
the session cookie is first-party):

- `COOKIE_SECURE` = `true`
- `COOKIE_SAMESITE` = `Lax` (changed from `None` by R1)
- `CORS_ORIGINS` = may stay as the Vercel origin
  (`https://my-trading-ai-by-muse-adamtechboy.vercel.app`); it is
  no longer needed for the deployed path, only for direct-API
  mode. Leaving it set is harmless.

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
- Phase R1 (below) removes the third-party-cookie dependency;
  until its env changes are applied and verified on a real
  Safari/Brave device, that check stays open.

## Phase R1 — first-party cookies via /api proxy (20 Dec 2026)

Code: `frontend/next.config.mjs` rewrites `/api/:path*` to
`BACKEND_ORIGIN` (server-only); `frontend/lib/api.ts` calls
`/api/*` by default. Every API call (auth, analysis incl.
multipart screenshot/multi-timeframe uploads, monitoring ticks,
voice, scorecard, self-test, safety/kill-switch) goes through the
one `request()` helper, so all of them use the proxy. No
WebSocket/SSE exists in the frontend. The MT5 bridge fetch stays
direct to the local bridge by design (D3, local-only). The PWA
service worker already treats `/api/` as network-only (asserted
in `lib/pwa.test.ts`); installability is unchanged.

Env changes to apply (exact names/values; order matters):

1. **Vercel** (frontend project → Settings → Environment
   Variables, Production): add
   `BACKEND_ORIGIN=https://my-trading-ai-by-muse.onrender.com`
   (server-only — do NOT prefix with `NEXT_PUBLIC_`), and
   **delete `NEXT_PUBLIC_API_URL` if present** (if it stays set,
   the browser bypasses the proxy and cookies are third-party
   again). Then redeploy. Note: a production build without
   `BACKEND_ORIGIN` fails loudly by design — if the R1 push
   auto-deploys before this var is set, that build fails and the
   previous deployment stays live; set the var and redeploy.
2. **Render** (backend → Environment): set
   `COOKIE_SAMESITE=Lax` (was `None`), keep
   `COOKIE_SECURE=true`. `CORS_ORIGINS` may stay unchanged.
   Redeploy/restart the backend.
3. Verify: open the frontend, log in, reload (session persists),
   log out, confirm protected screens bounce to `/login`. Then
   the real-device check: Safari (iPhone) and Brave login —
   that is the proof R1 exists for; it cannot be done from CI.

Local development: default needs nothing (proxy → 
`http://localhost:8000`). Direct-API mode:
`NEXT_PUBLIC_API_URL=http://localhost:8000` in
`frontend/.env.local` bypasses the proxy (CORS applies).

Limits through the proxy (honest): external rewrites on Vercel
time out at ~120s — a sleeping free Render instance (~1 min
wake) plus a slow analysis can approach that on the first call;
retry once warm. Request bodies: treat ~4.5MB as the safe
ceiling until verified live. Screen-monitor frames are 1280px
JPEG q0.85 (typically a few hundred KB; multi-timeframe sends
several, still normally well under the ceiling); a large
user-uploaded PNG screenshot is the realistic way to hit it.

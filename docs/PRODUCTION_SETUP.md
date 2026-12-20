# Production setup — Trading AI (Phase R close, 20 Dec 2026)

Current production, live at $0. This is the runbook for the
system as deployed, not a from-scratch plan. History: the R0
audit found every Render deploy since Step 1 failing
`update_failed` because `DATABASE_URL` was never set and the
backend refuses to start in production without it; that was fixed
20 Dec 2026 and a production plan survived a redeploy.

## Topology

```text
Vercel frontend (my-trading-ai-by-muse.vercel.app)
  /api/* rewrite → BACKEND_ORIGIN
Render free backend (Docker, rootDir backend, Frankfurt, /health)
  DATABASE_URL → Supabase free Postgres, session pooler :5432
```

## Backend (Render)

- Service: Docker, rootDir `backend`, plan free, region
  Frankfurt, health check path `/health`, auto-deploy on commit
  to `main`. Blueprint: `render.yaml` — every env var
  `sync: false` (names only), database deliberately **not**
  declared so a Blueprint sync cannot create or bill one.
- Required env: `DATABASE_URL`, `APP_PASSWORD_HASH` (or
  `APP_PASSWORD`), `APP_COOKIE_SECRET`, `COOKIE_SECURE=true`,
  `COOKIE_SAMESITE=Lax`, `OPENAI_API_KEY`, `OPENAI_VISION_MODEL`.
  Full catalogue: `docs/ARCHITECTURE.md`.
- `DATABASE_URL` must be the Supabase **session pooler**
  (`aws-0-<region>.pooler.supabase.com:5432`, user
  `postgres.<project-ref>`, `sslmode=require`). Never the
  transaction pooler (6543): it breaks the session-level advisory
  locks used by migrations (727272) and the session-worker lease
  (727273). Supabase is a Postgres host only — no Supabase client
  or keys in code, and leftover `REQUIRE_SUPABASE` /
  `SUPABASE_URL` / `SUPABASE_SECRET_KEY` variables must not be
  re-added (they were deleted from Render 20 Dec 2026).
- Migrations run automatically at startup; manual run:
  `cd backend && python -m migrate`.
- Verify after any deploy: deploy status live, then
  `GET /health` — expect `database: ok`, `auth: configured`;
  `feed`/`calendar` stay `unconfigured` until their keys exist.
  Worker proof in logs:
  `session_worker started interval=15s analysis_throttle=120s`.

## Frontend (Vercel)

- Project root `frontend`. Env: `BACKEND_ORIGIN=https://<render-service>.onrender.com`
  (Production, server-only). Build/start fails loudly without it.
- `NEXT_PUBLIC_API_URL` must be **unset**. If it is set, the
  browser bypasses the `/api` proxy, calls Render cross-origin,
  and logout does not stick under `SameSite=Lax` (observed live
  20 Dec 2026; deleting it and redeploying fixed logout, then
  phone-verified).
- Redeploy after env changes; adding a variable does not deploy
  by itself. Verify `/api/health` on the Vercel domain returns
  200 and the deployed bundle contains no backend hostname.

## Free-tier limits (documented, not hidden)

- Render free sleeps after ~15 minutes idle (~1 minute wake);
  the session worker pauses while asleep. Always-on is a paid
  instance (~$7/mo) — the owner's money decision.
- Supabase free: 500 MB, no automatic backups, pauses after
  ~a week of low activity (one-click resume).
- Vercel rewrite timeout ~120 s and ~4.5 MB safe body ceiling;
  cold wake + slow analysis can approach the timeout on the
  first call. SSE through the rewrite is unproven live; the
  frontend falls back to polling.

## Manual steps still open (owner)

1. **OpenAI credits** — add credits, then set
   `AI_DAILY_COST_CAP` on Render **before** the next analysis or
   self-test run. Self-test reached OpenAI 20 Dec 2026 and
   failed 429 `credit_balance_exhausted`.
2. **OANDA keys** — set `OANDA_API_KEY` + `OANDA_ACCOUNT_ID`
   (practice) on Render, redeploy, run the live-practice
   checklist in `backend/README.md`. Until then the worker
   honestly records `waiting_no_feed`.
3. **Calendar** — subscribe FMP Starter ($29/mo, $19/mo yearly)
   if wanted; set `CALENDAR_PROVIDER=fmp` + `CALENDAR_API_KEY`;
   turn the plan `news_filter` back on. Until then entries run
   with no news protection by the owner's 11 Dec 2026 choice;
   applying `news_filter=off` on the deployed plan is itself
   still to confirm. News mode automatic (default) vs manual
   tick-box: decision pending, see `docs/NEWS_CALENDAR.md`.
4. **Anthropic (optional)** — `ANTHROPIC_API_KEY` +
   `ANTHROPIC_MODEL` + `ANALYSIS_SECOND_PROVIDER` for the second
   opinion; mock-tested only until then.
5. **Real-phone checks** — PWA install from the deployed site,
   chart overlays and theme toggle on the phone, kill-switch
   toggle and MOVE_SL on a live trade.
6. **Supabase dashboard** — confirm project settings (no public
   sign-ups needed; this is Postgres-only), note the pause and
   no-backup limits, keep the DB password only inside Render's
   `DATABASE_URL`.
7. **Revoke broad tokens** — Render and Supabase API tokens used
   during Phase R setup can be revoked now that setup is done.
8. **Workflow trigger line** — remove the
   `feat/supabase-persistence` branch trigger in
   `.github/workflows/backend-tests.yml` via the GitHub UI
   (integration cannot edit workflow paths). Harmless until then.
9. **Legacy JSON code** — delete only after verifying the
   Postgres import against production data.
10. **Voice audio storage** — move recordings to object storage
    if they must survive redeploys; transcripts already persist.

Never paste secrets in chat. Keys go in Render/Vercel env vars
through their dashboards or a secure entry flow; documents name
variables, never values.

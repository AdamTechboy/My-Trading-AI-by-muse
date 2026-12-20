# Phase 1 — Security and Authentication: Implementation Plan

> **SUPERSEDED — historical, 9 Dec 2026.** Decision D1 replaced the Supabase Auth plan with single-user password login; D2 deleted all order placement; Postgres-only persistence followed. Do not build from this document. Current system: docs/ARCHITECTURE.md.


**Project:** My Trading AI by Muse — https://github.com/AdamTechboy/My-Trading-AI-by-muse
**Date:** 9 December 2026
**Status:** PROPOSAL — nothing has been edited, committed or deployed. This plan is read-only preparation.
**Basis:** `AUDIT_REPORT_2026-12-09.md` (9 Dec 2026) plus a fresh read of the actual code on 9 Dec 2026. Every claim below was verified against source; anything not verifiable is marked **Not verified**.
**Remote head verified 9 Dec 2026:** `243bca6` ("Fix CORS preflight methods for deployed frontend", 2026-12-09T08:50:50Z). **Local tree is behind it** at `63d6754` — the only difference is one line in `backend/main.py`: `allow_methods=["GET", "POST", "PUT", "DELETE"]` (local) vs `allow_methods=["*"]` (remote). Phase 1 must start by pulling the remote head into the local tree (step 0).

## 0. Verified baseline (what Phase 1 starts from)

| Fact | Evidence |
|---|---|
| 51 endpoints, **zero authentication on any of them** | `backend/main.py` — 51 `@app.get/post/put/delete` decorators (lines 329–2700), counted 9 Dec 2026; remote head also 51. No `Depends` auth anywhere; `Depends` is used only to inject store instances (`get_store`, `get_analysis_store`, …) and providers |
| No user concept anywhere | `grep user_id backend/store.py` → 0 occurrences; no `user_id` in `backend/models.py`, `backend/main.py`, or `frontend/lib/api.ts` |
| Storage is 9 JSON-file stores, no database | `backend/store.py` (1,137 lines): `AnalysisStore:63`, `TradePlanStore:147`, `MonitoringSessionStore:239`, `VoiceSessionStore:339`, `NotificationStore:465`, `JournalStore:575`, `BacktestStore:753`, `BrokerStore:844`, `StrategyStore:1016`. Files under `backend/data/runtime/` (gitignored, ephemeral on Render). Whole-file rewrite on every write, no lock, no `fsync` |
| Record IDs are 12-hex-char strings | `store.py:47` (`uuid.uuid4().hex[:12]`); Supabase PKs are `uuid` — every ID must be regenerated on migration |
| Backend: FastAPI `0.115.6`, Python 3.12, Pydantic `2.10.4`, `httpx 0.28.1`, `python-multipart 0.0.20`, `pytest 8.3.4` | `backend/requirements.txt`; `backend/Dockerfile` (`python:3.12-slim`) |
| Frontend: Next.js `15.5.29` (App Router), React `19.0.0`, TypeScript `5.7.2` | `frontend/package.json`. `frontend/app/layout.tsx` + `frontend/app/page.tsx` (108 lines, `"use client"`, 10-tab shell). No auth dependency, no Supabase dependency, no frontend test framework |
| Frontend API client sends no credential | `frontend/lib/api.ts` — plain `fetch`, no `Authorization` header, `API_URL = NEXT_PUBLIC_API_URL ?? "http://localhost:8000"` |
| Supabase schema exists but is not connected | `supabase/schema.sql` (144 lines): 5 tables, all with `user_id` + RLS `for all` policies. No Supabase client in `backend/` or `frontend/` (only comments). Project host live; schema application **Not verified** |
| Deployed backend is public, docs public | Render `GET /health` → 200, version `0.8.0`; `GET /docs` → 200, Swagger UI, no auth (audit live check 9 Dec 2026). Vercel frontend behind SSO login (HTTP 302 → Vercel login) — not publicly served |
| Execution gate order (must not change) | `backend/execution.py`: 1. idempotency → 2. re-validation through `risk_engine.calculate_trade` (veto = 422, no order) → 3. routing (paper default; live needs credentials 503 + `LIVE_TRADING_ENABLED` 403 + per-order `live_trading_confirmed`) |
| Risk engine veto always wins | `backend/risk_engine.py`: `validate_levels` (line 88), `calculate_trade` (line 116), `RiskResult.approved` = no vetoes (line 45–46). `POST /risk/calculate` (`main.py:336`) enforces plan min RR / max risk when `strategy_id` is supplied |
| Tests: 11 files, 160 tests, all passing | Audit run 9 Dec 2026. No test covers `GET /health`, the entry==SL crash, or the `broker_close` → performance path |
| Known audit bugs Phase 1 must not ignore | (a) entry == stop loss → uncaught `ValueError` → HTTP 500, reachable from `/risk/calculate`, `/analysis/screenshot`, `/trade-plans`, monitoring ticks, execution gate (`risk_engine.py:116` → `position_size_lots`); (b) `broker_close` omitted from `LIVE_SOURCES` (`backend/performance.py:42`); (c) corrupt JSON store silently swallowed then overwritten on next save (`store.py` `_load`); (d) `BrokerStore._load` (`store.py:879`) does `float()` outside the `try`; (e) no `.dockerignore` — `backend/Dockerfile` `COPY . .` would bake a local `backend/.env` into the image; (f) `.gitignore` does not cover `.env.production` / `.env.*` (non-`.local`) or `*.pem` / `*.key`; (g) `python-dotenv` is **not** installed — a `.env` file alone does nothing; (h) `FRONTEND_URL` in `.env.example` is dead (only `CORS_ORIGINS` is read); (i) schema apply-order defect — `journal_entries` is created before `voice_sessions` yet FK-references it (fresh apply fails); (j) journal status vocabulary mismatch — JSON uses `open`/`closed`, SQL check allows only `open/won/lost/breakeven/cancelled` |
| No background processes, no scheduler, no cache, no queue | Audit §3.7. The monitoring "loop" advances only when a tick is POSTed |
| `LIVE_TRADING_ENABLED` must stay `false` | `backend/broker.py:996` (`live_trading_enabled()` reads the env var). Phase 1 must not enable live trading anywhere |

### Scope decision (read first)

Phase 1 is **authentication + authorisation + trading safety controls**. It is deliberately **not** the full Supabase store migration. The JSON stores stay for this phase, but every record gains a `user_id` and every store method gains user scoping (section 4). The corrected Supabase schema (including the missing tables) is applied in Phase 1 so RLS is real and testable, and the store→Supabase migration becomes the next phase, on top of an already-authenticated API. Rationale: migrating 9 stores, remapping all 12-hex IDs to UUIDs, and moving voice audio to Storage in the same change as auth would make a failure un-attributable. The honest consequence, stated plainly: **during Phase 1, data still lives in JSON files on Render's ephemeral disk** — auth fixes *who can reach the data*, it does not fix *data surviving a redeploy*. That remains the next phase's job.

---

## A. Recommended authentication architecture

### A.1 Diagram

```mermaid
flowchart TB
    Browser[Browser — Next.js 15 App Router]
    MW[Next.js middleware.ts — session refresh + redirect]
    SupaAuth[Supabase Auth — GoTrue<br/>project yvvxxawevbygbjnplrwk]
    API[FastAPI backend — main.py<br/>auth.py: get_current_user]
    JWKS[Supabase JWKS<br/>https://&lt;project&gt;.supabase.co/auth/v1/.well-known/jwks.json]
    JSON[JSON stores — store.py<br/>user_id on every record]
    PG[(Supabase Postgres<br/>corrected schema + RLS)]
    OANDA[OANDA v20 practice]
    OpenAI[OpenAI API]

    Browser -->|1. email/password| SupaAuth
    SupaAuth -->|2. session + access JWT| Browser
    Browser -->|3. Authorization: Bearer JWT| API
    API -->|4. verify signature/expiry/aud/iss| JWKS
    API -->|5. user_id = sub, scoped reads/writes| JSON
    API -.->|6. after migration: service-role client| PG
    PG -.->|RLS: user_id = auth.uid()| PG
    API --> OANDA
    API --> OpenAI
    MW -->|refresh session cookie| SupaAuth
```

### A.2 Token flow (exact)

1. The user signs up / logs in through the new Next.js auth pages (`frontend/app/login/page.tsx`, `frontend/app/signup/page.tsx`), which call Supabase Auth via the `@supabase/ssr` browser client (`frontend/lib/supabase/client.ts`). Supabase Auth (GoTrue) issues a session: an **access JWT** (RS256, short-lived, ~1 h) and a **refresh token**.
2. `@supabase/ssr` stores the session in **httpOnly cookies** (secure in production, `SameSite=Lax`). `frontend/middleware.ts` runs on every request, calls `getUser()` to refresh the session when expired, and redirects unauthenticated users to `/login`. The single-page tab shell (`frontend/app/page.tsx`) renders only when a session exists.
3. Every API call from `frontend/lib/api.ts` (`request()`) reads the current access token from the Supabase session and sends `Authorization: Bearer <access_token>`. The backend is a **different origin** from the frontend, so cookies are not used for the API — the Bearer header is the credential, which also means **no CSRF surface on the API**.
4. The backend (`backend/auth.py`, new file) verifies the JWT **without calling Supabase per request**: it fetches the project's JWKS once, caches it (in-memory, with a TTL and a refresh on unknown `kid`), and verifies signature (RS256), `exp`, `iss` (`https://<project>.supabase.co/auth/v1`), and `aud` (`authenticated`). Verification failure → **401**. The `sub` claim is the Supabase user id (UUID) and becomes `user_id` for the whole request.
5. Every store method and every endpoint handler receives that `user_id` and scopes all reads/writes to it (section 4). Cross-user access → **403**.
6. **Keys and where they live** (names only, never values):

| Secret / key | Lives in | Never in |
|---|---|---|
| Supabase **anon key** (`SUPABASE_ANON_KEY`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`) | Render env (backend, for JWKS/issuer config only if needed); Vercel env as `NEXT_PUBLIC_SUPABASE_ANON_KEY` (public by design — it is not a secret, it only identifies the project and is rate-limited by Supabase) | The repo, chat |
| Supabase **service-role key** (`SUPABASE_SERVICE_ROLE_KEY`) | **Render backend env only**, read server-side in `backend/auth.py` / the future Supabase store layer. It is **not used at all in Phase 1** (no DB access yet) — it is provisioned and verified present, but no code path reads it until the migration phase | Browser bundle, any `NEXT_PUBLIC_*` variable, the repo, `.env` files that could be baked into the Docker image, frontend code |
| Supabase project URL (`SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_URL`) | Render + Vercel env; public identifier, not a secret | — |
| JWT signing keys | Supabase holds the private key; the backend only ever sees the **public** JWKS | The repo, the backend env (do not copy the private key anywhere) |
| `OPENAI_API_KEY`, `OANDA_API_KEY`, `OANDA_ACCOUNT_ID` | Unchanged: backend env only, read via `os.environ.get` (`vision.py:142`, `voice.py:183`, `feed.py:300`, `broker.py:567–568`) | Browser, repo, chat |
| `LIVE_TRADING_ENABLED` | Render env, must remain `false` for the whole of Phase 1 | — |

### A.3 Why this shape (and what was rejected)

- **Supabase Auth as the identity provider, not a hand-rolled auth system.** Password hashing, reset emails, session refresh and brute-force protection are Supabase's problem, not new code. The project already exists (`yvvxxawevbygbjnplrwk.supabase.co`, Auth confirmed up by the audit) and the schema already assumes `auth.uid()`.
- **JWT verification by JWKS in the backend, not `supabase-py` per request.** `supabase-py`'s `auth.get_user(token)` is a network round-trip per request and couples the API to Supabase availability; local JWKS verification is offline, fast, and testable with a locally-signed key. `supabase-py` is **deferred to the migration phase**, when the backend actually needs a Postgres client.
- **Bearer header, not cookies, for the API.** The frontend and backend are different origins (Vercel vs Render); cookies would need `allow_credentials=True` + `SameSite=None; Secure` and would create a CSRF surface. Bearer + CORS origin allow-list is simpler and matches the existing `fetch` client.
- **Rejected: service-role key in the backend as the authorisation mechanism.** The service-role key bypasses RLS by design (audit §9.2). Using it as the *only* protection would mean a single backend bug exposes every user. The rule for this project: **RLS is defence-in-depth; the backend's own `user_id` scoping is the enforcement**. After migration, backend queries go through the service-role client *and* are explicitly scoped by `user_id` in every query *and* RLS still applies to any direct/PostgREST access.
- **Rejected: per-user OANDA/OpenAI keys in Phase 1.** Provider keys remain the operator's single set of env vars. Per-user broker credentials are a later product decision (and a regulatory one), not a Phase 1 concern.

---

## 1. Supabase Auth integration with the existing Next.js frontend

### Current state (verified)

- Next.js **15.5.29, App Router** (`frontend/package.json`); `frontend/app/layout.tsx` (plain metadata) + `frontend/app/page.tsx` (single `"use client"` page, 10-tab shell, 108 lines). No per-page routes exist beyond these two files. No Supabase or auth dependency. No `middleware.ts`. No `next.config.*`. No frontend tests.
- `frontend/lib/api.ts` (`request()`) is the single choke point for all 50 API calls — one place to add the `Authorization` header.

### Implementation approach

1. **Install** `@supabase/ssr` (pin the version installed at implementation time in `package-lock.json`; at the time of writing the 0.5.x line is current — verify at install, do not guess a version in advance) and its peer `@supabase/supabase-js`. No other new frontend dependency.
2. **New files:**
   - `frontend/lib/supabase/client.ts` — browser client via `createBrowserClient(NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY)`.
   - `frontend/lib/supabase/server.ts` — server client via `createServerClient(...)` with cookie get/set/remove, for use in server components / route handlers if needed.
   - `frontend/middleware.ts` — on every request: `createServerClient` + `supabase.auth.getUser()` to refresh the session; if no user and the path is not `/login`, `/signup`, `/reset-password`, or `/auth/callback`, redirect to `/login`. **Note:** middleware runs on the Vercel edge; it must not import `lib/api.ts`.
   - `frontend/app/login/page.tsx`, `frontend/app/signup/page.tsx`, `frontend/app/reset-password/page.tsx`, `frontend/app/auth/callback/route.ts` — the auth pages and the OAuth/email-confirmation callback route handler (exchanges the code for a session and redirects to `/`).
   - `frontend/components/AuthGate.tsx` (or equivalent) — client component that holds the session in state, subscribes to `supabase.auth.onAuthStateChange`, and renders the tab shell only when a session exists; otherwise redirects to `/login`.
3. **Changed files:**
   - `frontend/app/page.tsx` — wrap the tab shell in the auth gate; add a header row with the signed-in email and a **Log out** button.
   - `frontend/lib/api.ts` — in `request()`, before every fetch: `const { data } = await supabase.auth.getSession()` and set `Authorization: Bearer ${data.session.access_token}`. On a **401** response: clear the local session state and redirect to `/login` (with the current tab preserved as a `next` param where trivial). Keep the existing `ApiError` shape and the "backend unreachable" message.
   - `frontend/app/layout.tsx` — no auth logic needed here (middleware + gate cover it); only add a `<meta>`/title change if desired. Leave otherwise untouched.
4. **Session persistence:** Supabase Auth session in httpOnly cookies via `@supabase/ssr` (secure + `SameSite=Lax` in production). Access token auto-refreshed by middleware on navigation and by the browser client on expiry. No token is ever written to `localStorage` by our code (the default `@supabase/ssr` cookie storage is the whole point — it avoids XSS token theft via `localStorage`).
5. **Env vars (Vercel dashboard, names only):** `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_URL` (already required; must be set to the Render URL — **Not verified** whether it is set today). Local dev: same names in `frontend/.env.local` (already gitignored).

### Files to change

| File | Change |
|---|---|
| `frontend/package.json`, `frontend/package-lock.json` | Add `@supabase/ssr` + `@supabase/supabase-js` |
| `frontend/lib/supabase/client.ts` | New |
| `frontend/lib/supabase/server.ts` | New |
| `frontend/middleware.ts` | New |
| `frontend/app/login/page.tsx`, `frontend/app/signup/page.tsx`, `frontend/app/reset-password/page.tsx` | New |
| `frontend/app/auth/callback/route.ts` | New |
| `frontend/components/AuthGate.tsx` | New |
| `frontend/app/page.tsx` | Wrap in auth gate; add email + logout |
| `frontend/lib/api.ts` | Bearer header on every request; 401 → redirect to `/login` |

### New dependencies

- `@supabase/ssr` (pin at install), `@supabase/supabase-js` (peer, pinned by lockfile).

### Database changes

- None for this section. Supabase Auth uses the project's built-in `auth.users` table; no migration needed. **But:** in the Supabase dashboard, set **Site URL** to the Vercel production URL and add **Redirect URLs** for `http://localhost:3000/auth/callback` and `https://<vercel-domain>/auth/callback` (and the reset-password page). Without the allow-list, email confirmation and password reset links will fail.

### Backward-compatibility risks

- **The app currently has no login at all.** Adding the middleware redirect changes the first-run experience: an existing user opening the Vercel URL will hit `/login` instead of the tabs. That is the intended behaviour, but it must be communicated, not discovered.
- **Vercel Deployment Protection (SSO) is still on** (audit §7.1). Until it is disabled (decision C6), the login page itself is behind the Vercel login gate — production auth testing is impossible from a normal browser. Test auth locally first, then on Vercel with a team login, then decide on the SSO gate.
- **Middleware runs on every request including static assets** — keep the matcher narrow (`/((?!_next/static|_next/image|favicon.ico).*)`) so it does not add latency to asset loads.

### Automated tests needed

- Frontend has **no test framework today**. Phase 1 should not introduce a full frontend test suite as a side quest; instead, verify by the manual local/production procedures below, plus a **smoke check** in CI if a runner is added later (out of scope for Phase 1). The backend tests in §3 are the automated safety net for the auth contract (a backend test that asserts 401 without a token is the real gate).

### How to test

- **Locally:** `cd frontend && npm install && npm run dev`. With no session, `/` redirects to `/login`. Sign up with a test email → Supabase sends a confirmation email (or, with confirmations off in dev, logs in immediately) → tabs render, email shown in the header. Log out → back to `/login`. Reload the page → still logged in (cookie session persists). Open DevTools → Application → Cookies: the Supabase session cookies are httpOnly; no access token is visible in `localStorage`.
- **Production:** same flow on the Vercel URL (requires the SSO decision, C6, or a team login). Verify the redirect URLs in the Supabase dashboard match the deployed domain exactly.

---

## 2. Registration, login, logout, session persistence, password reset

### Flows (all Supabase Auth, no custom password code)

| Flow | Frontend action | Supabase behaviour | What to build |
|---|---|---|---|
| **Sign up** | `supabase.auth.signUp({ email, password })` from `app/signup/page.tsx` | Creates `auth.users` row; sends confirmation email (if enabled); returns a session only after confirmation (default) | Signup form with password rules shown (min 8 chars, per Supabase default — do not weaken); "check your email" state; on confirmation link → `/auth/callback` → `/` |
| **Login** | `supabase.auth.signInWithPassword({ email, password })` from `app/login/page.tsx` | Returns session; sets cookies via `@supabase/ssr` | Login form; on success redirect to `/` (or the `next` param); on failure show Supabase's error verbatim (do not invent messages) |
| **Logout** | `supabase.auth.signOut()` | Clears session + cookies | Logout button in the `page.tsx` header; after sign-out, redirect to `/login` and clear any cached tab state |
| **Session persistence** | Automatic | Access token ~1 h; refresh token rotates; `middleware.ts` refreshes on navigation | Nothing custom. Verify: reload → still logged in; wait past expiry → middleware refreshes silently; revoke the session in the Supabase dashboard → next request redirects to `/login` |
| **Password reset** | `supabase.auth.resetPasswordForEmail(email, { redirectTo: <origin>/auth/callback?next=/reset-password })` from `app/reset-password/page.tsx` | Sends a reset email with a recovery link | Request form ("send reset link"); reset page that calls `supabase.auth.updateUser({ password })` after the callback; confirm success and redirect to `/login` |
| **Email change / account delete** | **Not in Phase 1.** Supabase supports both; do not build them now. Account deletion must also delete the user's rows (the schema already has `on delete cascade` on every `user_id` FK) — that is a later, deliberate feature, not an accident of this phase | — | — |

### Files to change

- New: `frontend/app/login/page.tsx`, `frontend/app/signup/page.tsx`, `frontend/app/reset-password/page.tsx`, `frontend/app/auth/callback/route.ts`, `frontend/components/AuthGate.tsx`.
- Changed: `frontend/app/page.tsx` (header: email + logout), `frontend/lib/api.ts` (401 handling).

### New dependencies

- None beyond §1 (`@supabase/ssr`).

### Database changes

- None in code. **Dashboard configuration (Supabase):** email templates (confirmation + password reset) — customise the sender name to "Trading AI" and confirm the redirect URLs (see §1). **SMTP:** Supabase's built-in SMTP works for low volume but is rate-limited; for production use, configure a custom SMTP provider in the Supabase dashboard (decision C2). Until then, password-reset emails may be throttled — record that as a known limitation, not a bug.

### Backward-compatibility risks

- **Existing users: there are none.** No user accounts exist today, so there is no password migration. The only "existing user" is the single operator, who must sign up first (see the seed-plan decision, C4).
- **Email deliverability is the weak link.** If the confirmation email lands in spam, the operator cannot log in. Mitigation: in the Supabase dashboard, temporarily disable "Confirm email" during the first production test, then re-enable it before opening registration (if registration is public — decision C1).
- **Password rules must not be weakened** to make testing easier. Keep Supabase defaults.

### Automated tests needed

- None automated on the frontend (no framework). The backend 401/403 tests (§3) cover the contract that these flows must satisfy. Add a **manual test script** (a checklist in the repo, e.g. `docs/PHASE1_TESTING.md`, not a test file) covering: signup → confirm → login → reload → logout → login → reset request → reset → login with new password → wrong password rejected → expired link rejected.

### How to test

- **Locally:** use a real email inbox (or the Supabase dashboard's "send test email" / the Auth logs) to confirm the confirmation and reset emails arrive and the links work. Test the full reset loop end-to-end at least once.
- **Production:** same loop on the Vercel URL. Check the Supabase dashboard **Auth → Logs** for the signup/login/reset events; a missing event means the email never left Supabase (SMTP problem), a present event with no delivery means a spam/filter problem.

---

## 3. Backend JWT verification in FastAPI — all 51 endpoints

### Current state (verified)

- `backend/main.py` (2,710 lines) has **51 routes and no auth dependency**. `Depends()` is used only for stores and providers. `GET /health` (`main.py:329`) is the only endpoint that should stay public. The other 50 must require a valid JWT. Endpoint count confirmed by grep on 9 Dec 2026 (local) and by reading the remote head (also 51).
- No `backend/auth.py`, no `backend/conftest.py`, no JWT library in `backend/requirements.txt`.

### Implementation approach

1. **New file `backend/auth.py`** (the single auth module — nothing else verifies tokens):
   - `get_jwks()` — fetches `https://<SUPABASE_URL>/auth/v1/.well-known/jwks.json` with the existing `httpx` client, caches the key set in memory with a TTL (e.g. 1 h), refreshes on an unknown `kid`. `SUPABASE_URL` comes from the environment; fail loudly at startup if it is unset (a backend that cannot verify tokens must not start in "open" mode).
   - `verify_token(token: str) -> dict` — decodes the JWT header, selects the key by `kid`, verifies the RS256 signature, then checks `exp`, `iss` (`https://<SUPABASE_URL>/auth/v1`), and `aud` (`authenticated`). **Note:** Supabase projects created recently issue RS256 (asymmetric) tokens; if this project still issues HS256 (legacy), verification uses the JWT secret instead. **Verify which algorithm the project actually issues before writing the verifier** — call the JWKS endpoint and inspect the keys; if the project is HS256, the plan changes to HMAC verification with `SUPABASE_JWT_SECRET` from the Render env. Do not assume.
   - `get_current_user(authorization: str | None = Header(None)) -> dict` — FastAPI dependency. Missing header → **401** `{"detail": "Not authenticated"}`. Malformed / expired / bad-signature / wrong audience / wrong issuer → **401** with a short, non-leaking message (`"Invalid token"`, `"Token expired"` — never the underlying library error, which can leak key details). Returns `{"user_id": <sub>, "email": <email claim>, "role": <role claim>}`.
   - `require_user` is the same dependency; there is no separate admin role in Phase 1 (the kill-switch is operator-controlled via env + per-user settings, §9 — no admin user is introduced).
2. **Apply the dependency to all 50 protected endpoints** in `backend/main.py` by adding `user: dict = Depends(get_current_user)` to each handler signature. The handlers then pass `user["user_id"]` into the store calls (§4). `GET /health` keeps no dependency.
3. **Wire the dependency so tests can override it:** the existing test pattern already overrides store getters (`get_store`, etc. — see `main.py:170–262` and the test files' fixtures). Add the same seam for auth: tests override `get_current_user` via `app.dependency_overrides` in a new `backend/conftest.py` (autouse fixture returning a fixed test user, e.g. `user_id="test-user-00000001"`). Explicit unauthenticated tests assert 401 by clearing the override for that test.
4. **Rate limiting hooks** (§8) and **kill-switch checks** (§9) are separate dependencies/middleware applied in the same pass — do not fold them into `get_current_user`; keep auth, rate limiting, and trading safety as three independent, separately testable layers.

### Endpoint inventory — what changes per group (all 51, verified by grep)

| Group | Endpoints | Auth change | Scoping change (§4) |
|---|---|---|---|
| Health | `GET /health` (`main.py:329`) | **None — stays public.** Returns `{"status","service","version"}` only; no user data | None |
| Risk | `POST /risk/calculate` (`main.py:336`) | `Depends(get_current_user)` | When `strategy_id` is supplied, the plan must belong to the caller (403 otherwise). **Also fix the entry==SL crash here** (prerequisite, §11): guard `risk_pips <= 0` in `calculate_trade` and return the veto instead of raising `ValueError` |
| Strategies | `GET /strategies`, `POST /strategies`, `GET /strategies/active`, `GET /strategies/{plan_id}`, `PUT /strategies/{plan_id}`, `DELETE /strategies/{plan_id}`, `POST /strategies/{plan_id}/activate` (`main.py:393–460`) | `Depends` on all 7 | All scoped to caller; `active` is per-user (§4) |
| Analyses | `POST /analysis/screenshot` (`main.py:464`), `GET /analyses` (`main.py:681`) | `Depends` on both | Analysis records carry `user_id`; `GET /analyses` lists only the caller's; `strategy_id` on upload must belong to the caller |
| Trade plans | `POST /trade-plans`, `GET /trade-plans`, `GET /trade-plans/{plan_id}`, `POST /trade-plans/{plan_id}/status`, `DELETE /trade-plans/{plan_id}` (`main.py:698–955`) | `Depends` on all 5 | Plans scoped; creating from an `analysis_id` requires the analysis to belong to the caller; status transitions only on own plans |
| Monitoring | `POST /monitoring/sessions`, `GET /monitoring/sessions`, `GET /monitoring/sessions/{session_id}`, `POST /monitoring/sessions/{session_id}/tick`, `.../confirm-entry`, `.../decline`, `.../stop`, `.../reset` (`main.py:1112–1560`) | `Depends` on all 8 | Sessions scoped; `confirm-entry?place_order=true` additionally passes the kill-switch + daily-loss checks (§9); `tick` with `screenshot_analysis_id` requires that analysis to belong to the caller |
| Voice | `POST /voice/sessions`, `GET /voice/sessions`, `GET /voice/sessions/{session_id}`, `POST /voice/sessions/{session_id}/turns`, `.../commands`, `.../end`, `DELETE /voice/sessions/{session_id}`, `POST /voice/speak` (`main.py:1843–2067`) | `Depends` on all 8 | Sessions scoped; `monitoring_session_id` link must belong to the caller; audio files written under a per-user directory (§4) |
| Notifications | `GET /notifications`, `POST /notifications/{notification_id}/read`, `POST /notifications/read-all` (`main.py:2067–2109`) | `Depends` on all 3 | Notifications scoped; `read-all` marks only the caller's rows |
| Journal | `GET /journal`, `GET /journal/{entry_id}`, `DELETE /journal/{entry_id}` (`main.py:2109–2156`) | `Depends` on all 3 | Entries scoped; filters (`?strategy=`, `?instrument=`) apply within the caller's rows |
| Performance | `GET /performance` (`main.py:2158`) | `Depends` | Computed only from the caller's journal entries. **Also fix the `broker_close` omission** (`performance.py:42` — add `"broker_close"` to `LIVE_SOURCES`) as a prerequisite, since Phase 1 touches this path and the bug makes the metric wrong |
| Backtests | `POST /backtests`, `GET /backtests`, `GET /backtests/{run_id}` (`main.py:2180–2254`) | `Depends` on all 3 | Runs scoped; `strategy_id` must belong to the caller |
| Broker | `GET /broker/status`, `GET /broker/account`, `POST /broker/orders`, `GET /broker/orders`, `GET /broker/orders/{order_id}`, `POST /broker/orders/{order_id}/cancel`, `GET /broker/positions`, `POST /broker/positions/{position_id}/close`, `POST /broker/tick` (`main.py:2332–2700`) | `Depends` on all 9 | Orders/positions/account scoped per user (§7); `POST /broker/orders` and `POST /broker/positions/{id}/close` additionally pass the kill-switch + daily-loss checks (§9). **The paper account becomes per-user** — `BrokerStore` currently holds one global account; that is a cross-user leak if left as-is |

### Files to change

| File | Change |
|---|---|
| `backend/auth.py` | New: JWKS fetch/cache, `verify_token`, `get_current_user` |
| `backend/main.py` | Add `Depends(get_current_user)` to 50 handlers; thread `user_id` into store calls; keep `/health` public |
| `backend/requirements.txt` | Add `PyJWT` + `cryptography` (see below) |
| `backend/conftest.py` | New: autouse fixture overriding `get_current_user` with a fixed test user; helper to clear the override for 401 tests |
| `backend/risk_engine.py` | Prerequisite fix: guard `risk_pips <= 0` before sizing; return the veto (do not change any other veto logic) |
| `backend/performance.py` | Prerequisite fix: add `"broker_close"` to `LIVE_SOURCES` (line 42) |
| `backend/.env.example` | Document `SUPABASE_URL` (already listed) and the new `SUPABASE_JWT_SECRET` (only if the project is HS256 — verify first) |

### New dependencies

- `PyJWT==2.10.1` (pinned; actively maintained) + `cryptography==44.0.0` (pinned; RS256 verification). **Do not use `python-jose`** — it is unmaintained and its `cryptography` pin conflicts with modern versions.
- `slowapi` is covered in §8, not here.
- `supabase-py` is **not** added in Phase 1 (no DB access yet — see scope decision).

### Database changes

- None for JWT verification itself (verification is offline against the JWKS). The schema work is in §5.

### Backward-compatibility risks

- **Every existing test will 401 until `conftest.py` lands.** All 11 test files (`test_analysis.py`, `test_backtest.py`, `test_broker.py`, `test_execution.py`, `test_monitoring.py`, `test_notifications.py`, `test_performance.py`, `test_risk_engine.py`, `test_strategies.py`, `test_trade_plans.py`, `test_voice.py`) call the API via `TestClient` with no token. The `conftest.py` override must land **in the same commit** as the `Depends` changes, or the suite goes red. This is by design, not an accident — but the two must not be split across commits.
- **The deployed Render backend serves the old, unauthenticated code until it redeploys.** There is a window (between the frontend shipping the Bearer header and the backend shipping the verifier) in which the new frontend works against the old backend (the old backend ignores the header) — that is safe — and a window in which the new backend is live while an old cached frontend sends no token — that returns 401s until the user reloads. Sequence the deploy backend-first, then frontend (§B), and tell the operator to hard-reload.
- **Token algorithm mismatch (RS256 vs HS256) is the most likely integration bug.** If the verifier is written for RS256 and the project issues HS256 (or vice versa), every request 401s. Mitigation: verify the project's actual `alg` by fetching the JWKS endpoint and decoding one real token's header (no secret needed) *before* writing `auth.py`; add a startup self-check that fetches the JWKS and fails loudly if it cannot.
- **Clock skew:** JWT `exp` verification is sensitive to clock drift. Render's clocks are NTP-synced; allow a small leeway (e.g. 30 s) in verification.

### Automated tests needed

- **New file `backend/test_auth.py`:**
  - No token → 401 on every protected endpoint (use a route-inventory test: iterate `app.routes`, call each non-`/health` route without a header, assert 401 — this is the test that catches a forgotten `Depends`).
  - Malformed token (`"Bearer not-a-jwt"`) → 401.
  - Expired token (sign a token with `exp` in the past using a test key) → 401.
  - Wrong audience / wrong issuer → 401.
  - Wrong signature → 401.
  - Valid token (signed with the test key, correct `aud`/`iss`/`exp`) → 200 and the response is scoped to that user.
  - JWKS fetch failure → 503 (not 401, not 200) — the backend must fail closed, never skip verification because the key set could not be fetched.
  - `/health` without a token → 200.
- **Update all 11 existing test files** only via the `conftest.py` fixture (no per-file auth changes should be needed; if a file constructs its own `TestClient` without the override, fix it to use the shared fixture).

### How to test

- **Locally:** start the backend with `SUPABASE_URL` set to the real project (or a test JWKS server — see below). `curl http://localhost:8000/health` → 200. `curl http://localhost:8000/strategies` (no header) → 401. Log in via the frontend, copy the access token from the browser (DevTools → Application → Cookies → decode, or `supabase.auth.getSession()` in the console), then `curl -H "Authorization: Bearer <token>" http://localhost:8000/strategies` → 200 with only your plans. For a fully offline test, run a local JWKS stub (a tiny static server returning a test key set) and sign test tokens with the matching private key — this is what `test_auth.py` does.
- **Production:** after the Render deploy, the same three curls against `https://my-trading-ai-by-muse.onrender.com` (no token → 401; valid token → 200; `/health` → 200). Verify in the Render logs that the JWKS fetch succeeded at startup.

---

## 4. User-level authorisation (one user cannot reach another user's data)

### Current state (verified)

- Every store is a **single global collection with no owner field**. `StrategyStore`, `AnalysisStore`, `TradePlanStore`, `MonitoringSessionStore`, `VoiceSessionStore`, `NotificationStore`, `JournalStore`, `BacktestStore`, `BrokerStore` all read/write one JSON file. Any caller can list, read, update, or delete any record by ID. `GET /strategies/active` returns the one global active plan; `BrokerStore` holds **one global paper account** (`get_account`, `adjust_balance` — `store.py:925–929`); `JournalStore.find_closed_for_trade_plan` (`store.py:681`) and `open_entries` (`store.py:709`) have no user filter.
- Cross-resource links are by bare ID with no ownership check: a trade plan references an `analysis_id` and a `strategy_id`; a monitoring session references a `trade_plan_id` and a `strategy_id`; a voice session references a `monitoring_session_id`; a journal entry references `trade_plan_id`, `monitoring_session_id`, `voice_session_id`, `analysis_id`. Today any of those links can point at another user's record — after auth they must be validated.

### Implementation approach (JSON stores, Phase 1)

1. **Add `user_id` to every record at creation.** Each store's `create`/`record` method takes `user_id` as a required parameter and stamps it on the dict. Existing records (only the seed plan in practice — see C4) are backfilled once by the migration script in §B step 1.
2. **Scope every read.** `list()` takes `user_id` and returns only matching rows. `get(id)` takes `user_id` and returns the row only if `row["user_id"] == user_id`, else `None`. `update()` / `delete()` / `mark_read()` / `mark_all_read()` take `user_id` and operate only on matching rows. **The handler, not the caller, decides the `user_id`** — it comes from the verified JWT, never from a query param or request body. Any `user_id` supplied by the client is ignored (and, for `POST` bodies, stripped before storage).
3. **Ownership check → 403, not 404, for a foreign ID.** The handler loads the row without scoping, and if it exists but belongs to another user, raises `HTTPException(403, "Not your resource")`. If it does not exist at all → 404. (Trade-off, recorded: a 403 confirms the ID exists. For a trading product where IDs are 12-hex random strings, this oracle is acceptable and it gives the operator a clearer error than a bare 404. Revisit if IDs ever become predictable.)
4. **Per-user active plan.** `StrategyStore.active_id()` becomes `active_id(user_id)`. The JSON file stores `active_plan_id` per user (a `{"active_by_user": {user_id: plan_id}}` map, or an `is_active` flag on each plan row scoped per user — prefer the map, it mirrors the current shape and keeps "one active plan per user" atomic in one write). The SQL side already has `is_active` per row; the partial unique index in §5 enforces it there.
5. **Per-user paper account.** `BrokerStore` gains one account per `user_id` (a dict keyed by `user_id`, each with its own balance starting from `PAPER_ACCOUNT_BALANCE`). `get_account(user_id)`, `adjust_balance(user_id, amount)`, and all order/position methods take `user_id`. **This is not optional** — a shared paper balance is a direct cross-user leak (one user could spend another's paper funds and see their positions).
6. **Per-user voice audio directory.** `VoiceSessionStore.save_recording` (`store.py:428`) writes to `voice/<session_id>/` today; change to `voice/<user_id>/<session_id>/`. No endpoint serves audio files directly today (audio is returned base64 in turn responses), so this is defence-in-depth for the day a download endpoint appears.
7. **Cross-resource link validation.** Every handler that accepts a foreign ID validates ownership before using it:
   - `POST /trade-plans` with `analysis_id` → the analysis must belong to the caller (403 otherwise); with `strategy_id` → same.
   - `POST /monitoring/sessions` with `trade_plan_id` / `strategy_id` → same.
   - `POST /monitoring/sessions/{id}/tick` with `screenshot_analysis_id` → same.
   - `POST /voice/sessions` with `monitoring_session_id` → same.
   - `POST /broker/orders` with `trade_plan_id` → same (the execution gate's `place_order_from_plan` loads the plan — it must receive the caller-scoped store call).
   - `GET /performance` → computed from `JournalStore.list(user_id)` only.
   - `JournalStore.find_closed_for_trade_plan(trade_plan_id, user_id)` — the idempotency guard must be scoped, or user A's close could be "found" for user B's plan with a colliding ID (IDs are random, but the scoping must be explicit, not accidental).
8. **Notifications webhook** (`NOTIFY_WEBHOOK_URL`): `emit_notification` (`notifications.py`, called from `main.py:_emit_notification` at `main.py:278`) POSTs notification bodies (which contain instrument, entry, SL, TP) to a single global URL. With multiple users this is a **cross-user data leak to a third party**. Phase 1: **disable the webhook by default** (ignore `NOTIFY_WEBHOOK_URL` unless a per-user webhook is configured — which is out of scope). Log that a notification would have been sent, but do not send it. Revisit per-user webhooks in a later phase with explicit per-user opt-in.

### Files to change

| File | Change |
|---|---|
| `backend/store.py` | All 9 stores: `user_id` param on `create`/`record`/`get`/`list`/`update`/`delete`/`mark_read`/`mark_all_read`/`find_closed_for_trade_plan`/`open_entries`/`get_account`/`adjust_balance`; per-user active-plan map; per-user paper accounts; per-user voice directory |
| `backend/main.py` | Every handler: pass `user["user_id"]` into store calls; add the 403 ownership checks and the cross-resource link validations listed above |
| `backend/execution.py` | `place_order_from_plan` / `place_order_from_levels` receive `user_id` and use the scoped store calls (the gate itself does not change order — see §7) |
| `backend/performance.py` | `performance_summary` receives only the caller's journal entries (it already takes entries as an argument — verify the call site in `main.py:2158` passes the scoped list) |
| `backend/monitoring.py`, `backend/voice_commands.py`, `backend/trade_plans.py`, `backend/backtest.py` | No signature changes needed if they receive already-scoped data from `main.py`; verify each call site passes scoped stores/rows and note any that load by bare ID |
| `backend/notifications.py` | Disable the global webhook send (keep the in-app notification creation) |
| `backend/models.py` | Add optional `user_id` to the Pydantic output models only if the frontend needs it (it does not — the frontend is always the caller, so `user_id` should **not** be returned in responses; keep it out of the API contract) |

### New dependencies

- None.

### Database changes

- None in Phase 1 (JSON). The SQL-side equivalent is in §5 (every new table gets `user_id` + RLS from day one).

### Backward-compatibility risks

- **This is the largest blast radius in Phase 1.** Every store method signature changes, so every call site in `main.py` (and in `monitoring.py`, `voice_commands.py`, `trade_plans.py`, `backtest.py`, `execution.py`, `broker.py` where they call store methods) must be updated in the same change. A missed call site either breaks (loud, good — `TypeError`) or, worse, silently reads unscoped data (quiet, bad). Mitigation: make `user_id` a **required positional-or-keyword argument with no default** on every store method, so a missed call site fails loudly at import/test time rather than silently.
- **The seed plan** (`backend/data/strategies.json`) has no `user_id`. On first login, the backend must either assign the seed to the first user (decision C4) or treat the seed as a template copied per user. Until that is decided and implemented, a fresh user sees an empty strategy list and the Analyse tab has no active plan — a confusing first-run experience.
- **`GET /strategies/active` semantics change** from "the one global active plan" to "the caller's active plan" (404 when the caller has none). The frontend already handles a 404 here (`getActiveStrategy` in `api.ts` returns `null` on 404) — no frontend change needed for this.
- **Daily trade limit (`max_trades_per_day`) is currently per-plan and counted from the session's `trades_today` field.** With multiple users, `trades_today` must be computed per user per day from the journal + today's trade plans, not trusted from a client-supplied session field. The monitoring session creation endpoint accepts `trades_today` in the request body today (`MonitoringSessionCreateInput` in `api.ts`) — **stop trusting it**: compute it server-side from the caller's journal for the current day. This is a small but real behaviour change.

### Automated tests needed

- **New file `backend/test_authorisation.py`:**
  - For **each of the 9 resources** (strategies, analyses, trade plans, monitoring sessions, voice sessions, notifications, journal, backtests, broker orders/positions): create as user A, then as user B assert `GET` by ID → 403, `PUT`/`DELETE`/status-change → 403, `GET` list → does not contain A's rows, and creating a trade plan / monitoring session / voice session / broker order that references A's `strategy_id`/`analysis_id`/`trade_plan_id`/`monitoring_session_id` as user B → 403.
  - Paper account isolation: user A places a paper order and closes it; user B's `GET /broker/account` balance is unchanged and `GET /broker/orders` is empty.
  - `GET /performance` as user B shows only B's trades (zeros when B has none, even though A has trades).
  - `POST /notifications/read-all` as user B marks only B's notifications.
  - A `user_id` supplied in a request body is ignored (the stored row carries the JWT's user id, not the body's).
- **Update the existing 11 test files** via the `conftest.py` fixture (single test user) — they should pass unchanged once the fixture is in place; any test that relied on global/shared state (e.g. two tests sharing the same store file) must be fixed to use per-test stores, which the existing fixtures already do.

### How to test

- **Locally:** run the backend, create two Supabase users (or two test JWTs via the `test_auth.py` helper), and walk the cross-user matrix above with `curl` (or the new test file, which is the same matrix automated). The manual spot check: user A's strategy ID in user B's `GET /strategies/<id>` → 403; user B's `GET /strategies` → no A rows.
- **Production:** after deploy, repeat the same two-user check against the Render URL with two real accounts. This is the single most important production verification in Phase 1.

---

## 5. Supabase Row Level Security — how it should work with the backend

### Current state (verified)

- `supabase/schema.sql` enables RLS on all 5 tables with one `for all` policy each, scoped to `auth.uid()`. Correct shape, but **protects nothing today**: no auth, no client, schema application **Not verified**.
- **The tension, stated plainly:** the backend will eventually use the **service-role key**, which **bypasses RLS by design**. If the backend is the only thing that ever touches the database, RLS never runs. RLS therefore cannot be the enforcement mechanism for backend-mediated access — it is a **second layer** that protects against (a) direct PostgREST/REST access with a leaked anon key, (b) a future direct-from-browser read path, (c) a backend bug that forgets a `user_id` filter *if* the backend ever uses the anon key or a per-user token instead of the service role. The enforcement mechanism is §4 (backend scoping). RLS is the safety net underneath it. Both must exist; neither alone is enough.

### Implementation approach

1. **Fix `supabase/schema.sql` before applying it** (the audit's addendum lists defects that would fail or misbehave on a fresh apply):
   - **Apply order:** move the `voice_sessions` table definition **before** `journal_entries` (which FK-references it). Reorder the whole file so every FK target is defined before its referrer.
   - **Add the missing tables** (every JSON store needs one): `trade_plans`, `monitoring_sessions`, `notifications`, `backtests`, `broker_orders`, `broker_positions`, `paper_accounts` (or fold the paper account into `broker_positions`/`broker_orders` — prefer a separate `paper_accounts` table keyed by `user_id`, mirroring §4.5), and `user_settings` (kill-switch, daily loss limit, webhook opt-in — see §9). Every table gets `id uuid PK default gen_random_uuid()`, `user_id uuid not null references auth.users (id) on delete cascade`, `created_at timestamptz not null default now()`.
   - **Add the missing columns** the JSON stores already carry: `journal_entries.trade_plan_id`, `journal_entries.monitoring_session_id`, `journal_entries.timeframe`, `journal_entries.strategy_name`, `journal_entries.source`; `voice_sessions.monitoring_session_id`, `voice_sessions.status`, `voice_sessions.turns jsonb`, `voice_sessions.journal_entry_ids uuid[]`; `analyses.filename`, `analyses.strategy_name`; `trade_plans` gets the full plan shape (direction, instrument, timeframe, entry/SL/TP/TP2, invalidation, engine numbers, management rules jsonb, status, outcome_r, status_history jsonb).
   - **Reconcile the journal status vocabulary:** JSON uses `open`/`closed`; the SQL check allows `open/won/lost/breakeven/cancelled`. Pick one vocabulary and use it in both places. **Recommendation:** keep the SQL vocabulary (`open`, `won`, `lost`, `breakeven`, `cancelled`) and change the JSON store + `JournalEntry.status` in `api.ts` to match — the SQL vocabulary carries the outcome, which `GET /performance` already needs (it currently derives win/loss from `outcome_r`). This is a small, deliberate breaking change to the JSON representation; it must land with the `user_id` store changes, not separately.
   - **Single active plan per user:** add a partial unique index — `create unique index strategies_one_active_per_user on public.strategies (user_id) where is_active;` — the current `is_active boolean default true` allows multiple active plans per user.
   - **Indexes:** `create index ... on <table> (user_id, created_at desc)` for every list endpoint; `create index ... on journal_entries (trade_plan_id)` for the idempotency lookup; `create index ... on broker_orders (user_id, status)`; `create index ... on monitoring_sessions (user_id, state)`.
   - **`updated_at` maintenance:** add a trigger function that sets `updated_at = now()` on update for every table that has the column (or drop the column from tables where nothing reads it — prefer the trigger, it is three lines).
   - **Storage bucket (definition only in Phase 1):** create a private bucket `voice-recordings` with a policy allowing only the owning user to read/write objects under `<user_id>/...`. No code uses it in Phase 1 (audio stays on disk); the bucket exists so the migration phase does not need a dashboard step.
   - **RLS policies for every table** (including the new ones), one `for all` policy per table in the existing shape:
     ```sql
     alter table public.<table> enable row level security;
     create policy "users manage own <table>"
       on public.<table> for all
       using (user_id = auth.uid()) with check (user_id = auth.uid());
     ```
     For `user_settings`, the same shape (a user manages only their own settings row). For `paper_accounts`, the same shape.
   - **Do not** create any policy that allows the `anon` role to read anything, and do not create a policy for the `service_role` (it bypasses RLS anyway — creating one is misleading).
2. **Apply the corrected schema to the live project** (`yvvxxawevbygbjnplrwk.supabase.co`) via the Supabase SQL editor, in a single transaction where possible, and record the applied version (e.g. a comment header with the date + a `schema_migrations` note). Verify the apply succeeded by querying `information_schema.tables` and `pg_policies` — do not assume the editor reported success.
3. **Verify RLS with SQL-level tests** (no backend needed): create two test users in the Supabase dashboard, obtain their JWTs, and run `select`/`insert`/`update`/`delete` against each table as each user via the SQL editor with `set local role authenticated; set local request.jwt.claims ...` — or, more simply, use the Supabase **API (PostgREST) with each user's anon-key + Bearer token** and confirm user B cannot read user A's rows (empty result, not an error) and cannot insert a row with `user_id` = A's id (rejected by the `with check`). Record the results. These tests prove RLS works *before* any backend code depends on it.
4. **Backend posture in Phase 1:** the backend does **not** open a Postgres connection and does **not** read `SUPABASE_SERVICE_ROLE_KEY`. The key is provisioned in the Render env (so the migration phase can use it) and its presence is verified by a startup check that only confirms the variable is set (never logs it). Any code that reads the service-role key in Phase 1 is a bug.

### Files to change

| File | Change |
|---|---|
| `supabase/schema.sql` | Rewrite: fix order, add 7 new tables, add missing columns, add indexes, add partial unique index, add `updated_at` trigger, add RLS policies for all tables, add the storage bucket definition (as a comment + SQL if the bucket is created via SQL, otherwise a dashboard step recorded in the file header) |
| `supabase/README.md` | New: how to apply the schema, how to verify RLS, the two-user test procedure |
| `backend/store.py` | No SQL in Phase 1, but the `user_id` changes in §4 must use the **same vocabulary** as the corrected schema (especially journal status) so the later migration is a mechanical mapping |

### New dependencies

- None in Phase 1. `supabase-py` is deferred to the migration phase.

### Database changes

- The corrected schema itself (see above). This is the largest DB change in Phase 1 and it is **done by hand in the SQL editor**, not by application code — there is no migration runner in the repo, and adding one is out of scope for Phase 1 (note it as a follow-up: a `supabase/migrations/` directory with versioned files should be introduced before the migration phase).

### Backward-compatibility risks

- **The schema has never been applied (Not verified).** If it *has* been applied to the live project in its current (defective) form, the fix is a second migration (drop/recreate the FK, add tables/columns), not a clean apply. **Check first:** query `information_schema` for the existing tables before deciding whether to apply fresh or migrate. If the live project has no tables, apply the corrected file as-is.
- **Changing the journal status vocabulary** (`closed` → `won`/`lost`/`breakeven`/`cancelled`) changes the JSON representation and the `JournalEntry.status` type in `frontend/lib/api.ts` (`"open" | "closed"` today). The Journal tab renders status — update it to render the new vocabulary. This is a deliberate breaking change; do it in the same commit as the store `user_id` work.
- **UUID vs 12-hex IDs:** the corrected schema uses `uuid` PKs. The JSON stores keep 12-hex IDs in Phase 1. The migration phase must regenerate IDs and remap every cross-reference — that work is explicitly deferred, but the schema must not be "fixed" to accept 12-hex strings (that would bake the wrong type into the database).

### Automated tests needed

- **SQL-level RLS tests** (manual, recorded in `supabase/README.md`): for each table, as user A and user B, `select` returns only own rows; `insert` with another user's `user_id` is rejected; `update`/`delete` of another user's row affects 0 rows. Run once after applying the schema, and again after any policy change.
- **Backend tests:** none for RLS in Phase 1 (the backend does not touch Postgres). The backend authorisation tests in §4 are the enforcement tests.

### How to test

- **Locally / in the dashboard:** apply the corrected schema to the Supabase project, then run the two-user PostgREST check described above (each user's JWT + anon key). Confirm `pg_policies` lists one policy per table.
- **Production:** the same check against the live project URL. Record the date and the result in `supabase/README.md`.

---

## 6. Secure use of the Supabase service-role key

### The rule

The service-role key **bypasses RLS entirely** and can read, write, and delete every row in every table, including `auth.users`. It is the most powerful credential in this project. It must **never reach the browser** — not in a `NEXT_PUBLIC_*` variable, not in any frontend file, not in any API response, not in any error message, not in the repo, not in chat.

### Implementation approach

1. **Phase 1: provision but do not use.** Add `SUPABASE_SERVICE_ROLE_KEY` to the **Render backend env only**. No code in Phase 1 reads it. Add a startup check in `backend/auth.py` (or `main.py` lifespan) that verifies the variable is *set* (boolean only, never logged) when `ENVIRONMENT=production`, and logs a warning (not the value) if it is missing. This proves the key is available for the migration phase without creating a code path that could leak it.
2. **Where it is read (after migration, not Phase 1):** exactly one place — a `backend/supabase_client.py` (new file, migration phase) that calls `create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)` once at startup. Every store method that needs the database goes through that single client. No other module imports the key.
3. **Where it must never appear (enforceable checks):**
   - Never in any `NEXT_PUBLIC_*` variable (Vercel or local). Add a **CI/startup grep** (or a simple check in the deploy checklist) for `SERVICE_ROLE` in `frontend/` — if the string appears anywhere under `frontend/`, the deploy is blocked.
   - Never in `backend/.env.example` (placeholders only — it already is).
   - Never in the Docker image: add `backend/.dockerignore` excluding `.env`, `.env.*`, `.venv`, `__pycache__`, `data/runtime` (audit bug (e) — this is a Phase 1 fix, not a nice-to-have, because `COPY . .` would bake a local `.env` into the image).
   - Never in logs: the startup check logs only "service-role key configured: yes/no".
   - Never in an API response or error: no endpoint returns env vars; the global exception handler (§10) strips them.
4. **Rotation plan (document, do not execute in Phase 1):** if the service-role key is ever suspected leaked, rotate it in the Supabase dashboard and update the Render env var, then redeploy. Record this in `supabase/README.md` so the second partner knows the procedure exists.

### Files to change

| File | Change |
|---|---|
| `backend/.dockerignore` | New: `.env`, `.env.*`, `.venv`, `__pycache__`, `data/runtime`, `*.pem`, `*.key` |
| `.gitignore` (repo root) | Add `.env.production`, `.env.staging`, `.env.*` (all suffixes, not just `.local`), `*.pem`, `*.key` |
| `backend/auth.py` | Startup check: service-role key presence (boolean only) when `ENVIRONMENT=production` |
| `backend/.env.example` | Add `SUPABASE_SERVICE_ROLE_KEY=<redacted>` with a comment: "Render backend env ONLY. Never in the browser, never in NEXT_PUBLIC_*." |
| `supabase/README.md` | New: key inventory, rotation procedure, the "never in the browser" rule |

### New dependencies

- None.

### Database changes

- None.

### Backward-compatibility risks

- **Adding `.env.*` to `.gitignore` does not un-track a file that is already tracked.** Verify with `git ls-files | grep env` (via the GitHub API or a local clone) that no `.env` file is tracked; if one is, it must be removed from tracking (and the key rotated) — that is a separate incident procedure, not a Phase 1 code change.
- **The `.dockerignore` changes what goes into the Render image.** If Render is running the Dockerfile (Not verified — no `render.yaml`), the next deploy will build a smaller image without `.env`/`.venv`. That is the intended effect, but confirm the deploy still succeeds (the image previously may have relied on files that are now excluded — it should not, since dependencies come from `requirements.txt`).

### Automated tests needed

- A **repo hygiene test** (or a deploy-checklist item if no CI exists): `grep -r "SERVICE_ROLE" frontend/ --include="*.ts" --include="*.tsx"` returns nothing; `grep -r "SUPABASE_SERVICE_ROLE_KEY" frontend/` returns nothing. Run it as part of the Phase 1 verification, and record it in the deploy checklist (§B).

### How to test

- **Locally:** `grep -rn "SERVICE_ROLE" frontend/ backend/.env.example` → only the `.env.example` placeholder and the `auth.py` presence-check. Build the Docker image locally (`docker build backend/`) and confirm no `.env` is inside it (`docker run --rm <image> ls -la /app` should show no `.env`).
- **Production:** in the Render dashboard, confirm `SUPABASE_SERVICE_ROLE_KEY` is set (value never displayed). In the Vercel dashboard, confirm **no** variable with `SERVICE_ROLE` in its name exists. Fetch the deployed frontend's JavaScript bundle and grep it for the key name — it must not appear.

---

## 7. Protection of broker endpoints (paper and live order placement)

### Current state (verified)

- The execution gate (`backend/execution.py`, 238 lines) is the **only** path to an order. Order today: (1) idempotency — `place_order_from_plan` returns an existing non-cancelled order for the plan and refuses a closed plan (409); (2) re-validation — `calculate_trade` under the plan's min RR / max risk, veto → 422, no order; (3) routing — paper by default, live only with credentials (503) + `LIVE_TRADING_ENABLED=true` (403) + per-order `live_trading_confirmed` (`OandaBroker._require_live_enabled`, `broker.py:588`). A refused live order is never silently downgraded to paper.
- **Gaps the audit found (all preserved as facts for Phase 1):** no idempotency key for manual-levels orders (`place_order_from_levels` has no equivalent of the plan check — a retried request can place a duplicate); live position close needs only the env flag, no per-order confirmation (`broker.py:916` — deliberate "closing reduces risk" choice, but asymmetric); `list_orders` returns PENDING orders only; live positions report SL/TP as `0.0` and no unrealised P&L in R; no global kill-switch; no daily loss limit; no rate limiting; no authentication.
- Broker endpoints (`main.py:2332–2700`): `GET /broker/status`, `GET /broker/account`, `POST /broker/orders`, `GET /broker/orders`, `GET /broker/orders/{order_id}`, `POST /broker/orders/{order_id}/cancel`, `GET /broker/positions`, `POST /broker/positions/{position_id}/close`, `POST /broker/tick`. Plus `POST /monitoring/sessions/{id}/confirm-entry?place_order=true` (`main.py:1432`), which can place a **paper** order only, never live.

### Implementation approach (add layers, do not reorder the gate)

The gate order becomes: **(0) authentication → (1) authorisation/ownership → (2) kill-switch → (3) daily loss limit → (4) idempotency → (5) re-validation (risk engine veto) → (6) routing**. Steps 4–6 are unchanged code; steps 0–3 are new, and they sit *before* the existing gate so that a halted system refuses fast and a refused order never reaches the broker. The risk engine veto still wins: nothing in steps 0–3 can approve a setup the engine vetoes, and nothing can bypass step 5.

1. **Authentication + ownership on all 9 broker endpoints** (§3, §4). `POST /broker/orders` with a `trade_plan_id` must load the plan through the caller-scoped store call — a foreign plan ID → 403 before the gate runs.
2. **Per-user paper accounts** (§4.5). `BrokerStore` becomes per-user; `GET /broker/account` returns only the caller's paper balance; `POST /broker/tick` only fills the caller's limit orders and updates the caller's positions.
3. **Kill-switch + daily loss limit** — see §9 for the full design; the gate integration is: `place_order_from_levels` and `place_order_from_plan` accept `user_id` and a `trading_controls` object, and raise `ExecutionError(403, "Trading is halted by the kill-switch")` / `ExecutionError(422, "Daily loss limit reached")` after the idempotency check and before re-validation. `confirm-entry?place_order=true` performs the same checks before calling the gate.
4. **Idempotency key for manual-levels orders.** `POST /broker/orders` accepts an optional `Idempotency-Key` header (or an `idempotency_key` field in `BrokerOrderCreate`). `BrokerStore` records the key with the created order (per user); a repeat request with the same key returns the original order with `"created": false` instead of placing a duplicate. The plan-based path already has idempotency via `find_order_for_trade_plan` — do not change it.
5. **Live close confirmation.** Add a `live_trading_confirmed` requirement to `POST /broker/positions/{id}/close` when `broker=live`, matching the order-placement gate. This closes the asymmetry the audit flagged. It is a deliberate tightening: closing reduces risk, but an authenticated, confirmed close is still the safer default for a multi-user product where a compromised token could otherwise close every live position.
6. **No change to:** the paper fill rules, the OANDA adapter shapes, the `LIVE_TRADING_ENABLED` flag (stays `false`), or the "never silently downgrade" rule.

### Files to change

| File | Change |
|---|---|
| `backend/main.py` | `Depends(get_current_user)` on all 9 broker endpoints; pass `user_id` into the gate; add the kill-switch/daily-loss checks to the order and close handlers; accept `Idempotency-Key` on `POST /broker/orders` |
| `backend/execution.py` | Accept `user_id` + `trading_controls`; insert the kill-switch and daily-loss checks after idempotency, before re-validation; accept an `idempotency_key` for the manual-levels path |
| `backend/broker.py` | `OandaBroker.close_position` (`broker.py:916`) requires `live_trading_confirmed` for live closes; `PaperBroker` methods take `user_id` (via the store) |
| `backend/store.py` | `BrokerStore`: per-user accounts, per-user orders/positions, idempotency-key index (`find_order_by_idempotency_key(user_id, key)`) |
| `backend/models.py` | `BrokerOrderCreate` gains optional `idempotency_key`; `BrokerPositionCloseRequest` gains optional `live_trading_confirmed` |
| `frontend/components/BrokerTab.tsx` | Send the `Idempotency-Key` header (generate a UUID per place-order click, reuse it on retry); show the kill-switch / daily-loss-limit state from `GET /broker/status` (extend that response — see §9) |

### New dependencies

- None.

### Database changes

- `broker_orders`, `broker_positions`, `paper_accounts` tables (see §5) with `user_id` + RLS; `broker_orders.idempotency_key text` with a unique index on `(user_id, idempotency_key)`.

### Backward-compatibility risks

- **Per-user paper accounts change balances.** Today there is one global paper balance (default `10000` from `PAPER_ACCOUNT_BALANCE`). After the change, each user starts at the default. The existing global balance is assigned to the owner on backfill (decision C4) — or reset to the default for everyone. This must be decided, not assumed.
- **Requiring confirmation on live closes** changes the close flow for the operator. It is a tightening, and the operator must know to confirm closes in the Broker tab.
- **The `Idempotency-Key` header is new.** Old clients that do not send it get no deduplication on the manual-levels path (same as today). No breaking change.

### Automated tests needed

- **Extend `backend/test_execution.py` and `backend/test_broker.py`:**
  - Cross-user: user B cannot get/cancel/close user A's order or position (403); user B's `GET /broker/orders` and `GET /broker/positions` exclude A's rows.
  - Idempotency: same `Idempotency-Key` twice on manual levels → one order, second response `"created": false`; different key → a second order.
  - Plan idempotency unchanged: same plan twice → one order.
  - Live close without `live_trading_confirmed` → 403; with it → closes.
  - Kill-switch on → `POST /broker/orders` (paper and live) → 403; `confirm-entry?place_order=true` → 403 and the session stays in CONFIRMATION (not consumed).
  - Daily loss limit reached → `POST /broker/orders` → 422; `confirm-entry?place_order=true` → 422.
  - `LIVE_TRADING_ENABLED=false` (the Phase 1 constant) → any `broker=live` order → 403, and the response is never a paper order.

### How to test

- **Locally:** run the backend, create two test users, and walk the matrix above with `curl` + the new tests. Verify the paper balance of user B is untouched by user A's trades.
- **Production:** after deploy, verify `GET /broker/status` as an authenticated user shows `live_trading_enabled: false` and paper available; attempt a live order with a valid token → 403 (this is the expected, safe result in Phase 1).

---

## 8. Rate limiting (chart analysis, voice, order execution)

### Current state (verified)

- No rate limiting anywhere. No middleware, no decorator, no counter. The expensive endpoints — `POST /analysis/screenshot` (one OpenAI vision call), `POST /voice/sessions/{id}/turns` and `POST /voice/speak` (STT/TTS calls), `POST /broker/orders` (broker calls) — are callable without limit by anyone who can reach the backend (and, today, by anyone at all). Supabase Auth has its own built-in rate limiting on login/signup/reset — that covers the auth endpoints, not the API.

### Implementation approach

1. **Library: `slowapi==0.1.9`** (pinned). It is FastAPI-native (a `Limiter` + `limiter.limit(...)` decorator), in-memory by default, and needs no new infrastructure. Do not introduce Redis in Phase 1 — there is no Redis service in the deployment, and adding one for rate limiting alone is disproportionate. **Record the limitation:** the in-memory limiter is **per-process**. On Render with a single instance (the current deployment — one uvicorn process, no `--workers` flag in the Dockerfile's `CMD`), the limit is exact. If Render is ever scaled to multiple instances or workers, the limit fragments (each process counts separately) and the correct fix is a shared store (Redis) at that point, not now.
2. **Key function: the authenticated `user_id`, not the IP.** `slowapi` defaults to the client IP; override `key_func` to return `request.state.user_id` (set by `get_current_user`) so the limit is per user. This avoids shared-NAT false positives (many users behind one IP) and stops one user consuming another's quota. Unauthenticated requests (which are 401 anyway) are keyed by IP as a fallback, so the 401 path itself is also rate-limited.
3. **Limits (proposed — decision C7):**

| Endpoint(s) | Limit | Rationale |
|---|---|---|
| `POST /analysis/screenshot` | 10 / hour / user | Each call is a paid vision call; 10/hour is generous for a discretionary trader and caps abuse at ~240/day |
| `POST /voice/sessions/{id}/turns` | 30 / hour / user | STT + TTS per turn; 30/hour covers an active voice session without allowing bulk transcription |
| `POST /voice/speak` | 30 / hour / user | Same as turns |
| `POST /voice/sessions/{id}/commands` | 60 / hour / user | Text commands are cheap (no STT/TTS unless a reply is spoken) |
| `POST /broker/orders` | 20 / hour / user **and** 5 / minute / user | Orders are the money path; the per-minute cap stops a runaway loop, the hourly cap stops bulk placement |
| `POST /broker/positions/{id}/close` | 20 / hour / user | Same reasoning as orders |
| `POST /monitoring/sessions/{id}/tick` | 120 / minute / user | Ticks are cheap and frequent by design (the loop advances per tick); a per-minute cap stops a flood without breaking normal use |
| `POST /monitoring/sessions/{id}/confirm-entry` | 20 / hour / user | Entry confirmation is the other money-adjacent action (it can place a paper order) |
| `POST /backtests` | 10 / hour / user | Backtests are CPU-heavy (up to 500 candles, full structure detection) |
| All other endpoints | 300 / minute / user (global default) | Generous; catches floods, does not interfere with normal tab use |
| Unauthenticated requests (any endpoint) | 60 / minute / IP | Stops credential-stuffing-style floods against the 401 path |

4. **Response:** `429` with a `Retry-After` header (seconds) and a JSON body `{"detail": "Rate limit exceeded. Try again in <n> seconds."}`. The frontend `api.ts` `request()` should surface a 429 distinctly (a "slow down" message, not the generic error) and **must not retry automatically** (retrying a rate-limited order risks a duplicate — the idempotency key in §7 is the backstop, not a retry loop).
5. **Where it lives:** `backend/rate_limit.py` (new file — the `Limiter` instance, the `key_func`, and the per-endpoint limit constants in one place so the limits are reviewable). Applied as a decorator on each handler in `main.py`, or as a `limiter.limit(...)` on the route — decorator per endpoint, not global middleware, so each endpoint's limit is visible at its definition.

### Files to change

| File | Change |
|---|---|
| `backend/rate_limit.py` | New: `Limiter`, `key_func` (user id), limit constants |
| `backend/main.py` | Add `limiter.limit(...)` decorators to the 10 endpoint groups above; add the `SlowAPIMiddleware` / exception handler for `RateLimitExceeded` (returns 429 + `Retry-After`) |
| `backend/requirements.txt` | Add `slowapi==0.1.9` |
| `frontend/lib/api.ts` | Surface 429 distinctly in `ApiError` (add a `retryAfter` field); no automatic retry |

### New dependencies

- `slowapi==0.1.9` (pinned).

### Database changes

- None.

### Backward-compatibility risks

- **The existing tests will hit the limiter** if they make many calls in one process (the full suite makes hundreds of requests). The `conftest.py` fixture must either disable the limiter for tests (override the `Limiter` with a no-op in the test app) or use a distinct test key. **Recommendation:** disable rate limiting in tests via an env flag (`RATE_LIMIT_ENABLED=false` in the test environment) and test the limiter itself in `test_rate_limits.py` with the limiter explicitly enabled for those tests only. A test suite that is flaky because of rate limits is worse than no test.
- **Per-minute tick limit vs the monitoring loop's design.** The loop advances per tick; a trader (or a future auto-tick feature) posting faster than 120/minute would be throttled. 120/minute is 2/second — well above any human use. If a future auto-tick feature is added, revisit the limit then.
- **Multi-instance fragmentation** (see above). Document it in `backend/rate_limit.py` so the second partner does not assume the limit is global.

### Automated tests needed

- **New file `backend/test_rate_limits.py`:**
  - Exceed the analysis limit (11th screenshot in an hour, with the limiter's window shortened in the test config) → 429 + `Retry-After` header.
  - Exceed the order limit → 429, and no order is created by the rejected request.
  - Per-user isolation: user A exhausts their analysis quota; user B can still analyse (different key).
  - Unauthenticated flood → 429 by IP after 60/minute.
  - A 429 response never creates a side effect (no order, no journal entry, no notification).
  - The limiter is disabled when `RATE_LIMIT_ENABLED=false` (the test-suite mode).

### How to test

- **Locally:** start the backend with the limiter enabled, log in, and POST 11 screenshots in quick succession (or lower the limit via env for the test) → the 11th returns 429 with `Retry-After`. Check the response headers in `curl -i`.
- **Production:** after deploy, repeat the 429 check against the Render URL with a valid token (use the voice/speak endpoint for a cheap check rather than burning vision calls). Confirm the 429 does not appear during normal tab use.

---

## 9. Global trading kill-switch and daily loss limit

### Current state (verified)

- **Neither exists.** There is no kill-switch, no daily loss limit, no global trading halt, and no per-user trading settings of any kind. The only trading controls are the per-plan `max_account_risk_percent`, `minimum_rr`, and `max_trades_per_day`, plus the execution gate. The audit (§9.6) lists "no global loss limit or kill-switch" as a residual risk.
- The monitoring loop's daily trade limit blocks new setups but never abandons an open trade (audit addendum A.2) — that behaviour must be preserved: a halt stops *new* risk, it does not force-close open positions.

### Implementation approach

**Two controls, two scopes, one rule: a halt stops new risk, never forces an exit.**

| Control | Scope | Default | Who can flip it | Where it lives |
|---|---|---|---|---|
| **Global kill-switch** (`TRADING_HALTED`) | The whole deployment (all users) | `false` (trading allowed) | The **operator only**, via the Render env var `TRADING_HALTED=true` + redeploy (or a restart). No API endpoint flips it — an API-flippable global kill-switch is itself an attack surface | Env var, read at startup and on each gate check (`os.environ.get("TRADING_HALTED")`). Also mirrored in `GET /broker/status` so the frontend can display it |
| **Per-user kill-switch** (`user_settings.trading_halted`) | One user | `false` | The user themselves, from a new **Settings** section in the Broker tab (a `PATCH /users/me/settings` endpoint) | `user_settings` table (SQL, §5) + a `user_id`-scoped field in the JSON interim (a `user_settings.json` runtime file, or a `settings` key on the user record — prefer a separate `UserSettingsStore` in `store.py` so the shape matches the future table) |
| **Daily loss limit** (`user_settings.daily_loss_limit_r`, in R) | One user, per calendar day (UTC) | **2R** (proposed — decision C5). With the default plan (1% risk, max 3 trades/day), the worst possible day is −3R; a 2R limit stops the third trade after two full stop-outs | The user themselves, from the same Settings section (range 0.5R–10R, or 0 = disabled — decision C5). The operator cannot raise another user's limit | `user_settings` table + the JSON interim store. Computed from the journal, not stored as a running total |

**How the daily loss is computed:** at gate time, sum `outcome_r` for the caller's journal entries with `status` in (`lost`, `breakeven` — breakeven contributes 0) and `closed_at` within the current UTC day, where `outcome_r < 0`. (Use the corrected status vocabulary from §5; while the JSON still uses `closed`, compute from `status == "closed" and outcome_r < 0`.) If `sum < -daily_loss_limit_r`, the limit is breached. **Open positions do not count** — only realised losses. This is deliberate: an open trade at −0.8R unrealised must not block a new, valid setup.

**Where the checks run (gate integration, §7):**

1. `place_order_from_levels` / `place_order_from_plan` (`execution.py`): after the idempotency check, before re-validation — if the global kill-switch is on → `ExecutionError(403, "Trading is halted by the kill-switch")`; if the per-user kill-switch is on → same 403; if the daily loss limit is breached → `ExecutionError(422, "Daily loss limit reached")`. The order is: idempotency first (a replay returns the existing order without placing a new one — a halt must not turn a replay into an error), then the halt checks, then the risk engine.
2. `POST /monitoring/sessions/{id}/confirm-entry?place_order=true` (`main.py:1432`): the same checks before calling the gate. If halted, the session **stays in CONFIRMATION** (it is not consumed and not declined) and the response carries a `halted_reason` so the Monitoring tab can display it.
3. `POST /monitoring/sessions/{id}/tick` (`main.py:1205`): a tick never places an order, so the kill-switch does not block ticks — but if the kill-switch is on, the loop must not transition into CONFIRMATION. Add a check in the tick path: when the loop would enter CONFIRMATION and trading is halted, stay in WAITING with the instruction "Trading halted — waiting for the kill-switch to clear" and the rule named. This prevents a session from sitting in CONFIRMATION, ready to fire the moment the switch clears, without the trader's fresh attention.
4. `POST /broker/positions/{id}/close` and trade-plan closes are **not** blocked by the kill-switch — closing reduces risk, and a halt must never trap a trader in a losing position. (This matches the existing design choice for live closes, §7.5.)
5. `GET /broker/status` (`main.py:2332`) gains the fields `trading_halted` (bool), `halted_reason` (string or null), `daily_loss_limit_r`, `daily_loss_r_today`, `daily_loss_limit_reached` (bool) so the frontend can display the state without a separate call.

**What happens to in-flight monitoring sessions when the switch flips:** nothing is force-stopped. Sessions in WATCHING/WAITING keep waiting; sessions in CONFIRMATION stay there (they cannot place an order until the switch clears, and the trader must re-confirm — see the tick rule above, which prevents a stale CONFIRMATION from firing); sessions IN_TRADE/MANAGING keep managing (breakeven/partial/exit instructions continue — those reduce risk). The kill-switch is a **gate on new risk**, not a panic button that unwinds positions. If a true "close everything" is ever needed, that is a separate, explicit, per-position action — not part of Phase 1.

### Files to change

| File | Change |
|---|---|
| `backend/store.py` | New `UserSettingsStore` (or extend `BrokerStore` — prefer a separate store: `user_settings.json`, methods `get(user_id)`, `update(user_id, patch)`) |
| `backend/execution.py` | Accept `user_id` + trading controls; halt checks after idempotency, before re-validation |
| `backend/main.py` | New endpoint `GET /users/me/settings` + `PATCH /users/me/settings`; halt checks in `confirm-entry` and `tick`; extend `GET /broker/status` with the halt/loss fields |
| `backend/monitoring.py` | Tick path: do not enter CONFIRMATION while halted (stay WAITING with the halt instruction) |
| `backend/models.py` | `UserSettings` + `UserSettingsUpdate` Pydantic models (`trading_halted: bool`, `daily_loss_limit_r: float`) |
| `frontend/components/BrokerTab.tsx` | Settings section: kill-switch toggle, daily-loss-limit input, display of `daily_loss_r_today` and `trading_halted` |
| `frontend/lib/api.ts` | `getUserSettings()`, `updateUserSettings()` |

### New dependencies

- None.

### Database changes

- `user_settings` table (§5): `id uuid PK`, `user_id uuid not null references auth.users (id) on delete cascade unique`, `trading_halted boolean not null default false`, `daily_loss_limit_r numeric not null default 2.0`, `created_at`, `updated_at`, RLS policy "users manage own user_settings". One row per user, created lazily on first settings read (or on signup via a database trigger — prefer lazy creation in the backend, it is one `get_or_create` and avoids a trigger).

### Backward-compatibility risks

- **The global kill-switch env var defaults to `false`.** If it is ever set to `true` on Render by mistake, all trading stops for all users. Mitigation: the variable is named `TRADING_HALTED` (not `KILL_SWITCH`, which is easy to confuse with a boolean that means "enabled"), it is documented in `.env.example`, and `GET /broker/status` surfaces it so the halt is visible, not silent.
- **The daily loss limit is new behaviour that can surprise the operator.** With a 2R default, a bad day (two stopped-out trades) blocks the third. That is the point — but the operator must know the limit exists and where to change it. The Broker tab must show the limit and today's loss prominently.
- **UTC day boundary.** The daily loss window is the UTC calendar day. A trader in Lagos (UTC+1) will see the day roll over at 01:00 local. Document it in the Settings UI ("resets 01:00 WAT") so it is not confusing.

### Automated tests needed

- **New file `backend/test_kill_switch.py`:**
  - Global kill-switch on (env `TRADING_HALTED=true`) → `POST /broker/orders` (paper) → 403; `POST /broker/orders` (live) → 403; `confirm-entry?place_order=true` → 403 and the session remains in CONFIRMATION; `POST /broker/positions/{id}/close` → still succeeds (closing is not blocked); `GET /broker/status` reports `trading_halted: true`.
  - Per-user kill-switch on → same 403s for that user only; another user can still order.
  - Daily loss limit: seed the journal with two closed losses totalling −2.0R today → next `POST /broker/orders` → 422; a loss from yesterday does not count; an open position at −0.8R unrealised does not count; a breakeven close (0R) does not count.
  - Tick while halted: a session that would enter CONFIRMATION stays in WAITING with the halt instruction.
  - Kill-switch off (default) → all of the above pass normally (regression: the checks do not interfere with normal trading).

### How to test

- **Locally:** set `TRADING_HALTED=true` in the backend env, restart, and verify the 403s above with `curl` + a valid token; unset it and verify normal ordering resumes. For the daily limit, seed two losing journal entries (via the test helper or by closing two paper positions at a loss) and verify the third order is refused with 422.
- **Production:** after deploy, verify `GET /broker/status` shows `trading_halted: false` and `daily_loss_limit_r: 2.0`. Do **not** flip the global kill-switch on in production as a test (it halts all users) — test it locally and on a staging deploy only.

---

## 10. Protection of the public Swagger documentation and sensitive API responses

### Current state (verified)

- `GET /docs` returns **200, Swagger UI, no auth** on the live Render backend (audit §7.2). `/openapi.json` is likewise public (FastAPI default). The docs expose every endpoint, including `POST /broker/orders` and the `DELETE` endpoints, with request/response schemas. There is no `/redoc` change — it is also public by default.
- Error responses are descriptive by design (for a single-user tool) and can leak internal details: e.g. "Vision provider not configured" tells an attacker the backend has no OpenAI key; `ExecutionError(500, "stored trade plan is corrupt: ...")` (`execution.py:182`) can leak a file path or a Pydantic validation detail; a 500 from the entry==SL crash returns a Python traceback detail in the default FastAPI handler.
- `GET /broker/account` and `GET /broker/status` return no secrets today (verified by reading `broker.py:964` `get_account` and the status handler) — but there is no test asserting that, so a future change could leak the OANDA account ID or a token into a response without anyone noticing.

### Implementation approach

1. **Disable the docs in production, keep them in development.** In `backend/main.py`, read an env var at app creation:
   ```python
   _docs_enabled = os.environ.get("DOCS_ENABLED", "false").strip().lower() in ("true", "1")
   app = FastAPI(
       title="Trading AI API",
       version="0.8.0",
       docs_url="/docs" if _docs_enabled else None,
       redoc_url="/redoc" if _docs_enabled else None,
       openapi_url="/openapi.json" if _docs_enabled else None,
   )
   ```
   Set `DOCS_ENABLED=false` on Render (and do not set it at all locally, where the default should be `true` for development — set the default to `"true"` when `ENVIRONMENT != "production"`, or simply default to `false` and set `DOCS_ENABLED=true` in local `.env`). **Do not gate `/docs` behind auth instead** — an authenticated Swagger UI is still a full API playground for any authenticated user, and the docs are not needed in production at all. Disabling is simpler and stronger. The API contract is documented in `backend/README.md` and in this plan's §3 table, not in a live Swagger page.
2. **Add a global exception handler** in `main.py` for unhandled exceptions: log the full traceback server-side (to stdout, which Render captures), and return a generic `500 {"detail": "Internal error"}` with no traceback, no file path, and no library error text. Keep the existing `HTTPException` behaviour for expected errors (401/403/404/422/503), but audit their messages:
   - `503 "Vision provider not configured"` → change to `503 "Analysis is unavailable"` (the 503 honesty is kept — the endpoint still refuses rather than fabricating — but the message no longer states *why* the provider is missing).
   - `503` for the feed and the broker → same neutral wording ("Live data is unavailable", "Broker is unavailable").
   - `ExecutionError(500, "stored trade plan is corrupt: ...")` → log the detail, return `500 "Internal error"`.
3. **Response-field audit (a checklist, not a code change unless a leak is found):** for each of the 51 endpoints, confirm the response contains no credential, no token, no other user's data, and no internal path. In particular: `GET /broker/account` (live) must return only balance/currency/positions counts, never the OANDA account ID in a form that could be used elsewhere (the account ID is an identifier, not a secret, but there is no reason to return it); `GET /broker/status` must not return env-var values; voice turn responses must not include file-system paths (check `VoiceSessionStore.save_recording`'s returned `audio_file` — it is a relative filename today, keep it relative, never absolute).
4. **Security headers (cheap, do now):** add `SecurityHeadersMiddleware`-style headers in `main.py` (or a small middleware): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on all API responses (the API returns per-user data — it must never be cached by a proxy). Do not add HSTS (Render terminates TLS; HSTS belongs at the platform level and a wrong value is hard to undo).

### Files to change

| File | Change |
|---|---|
| `backend/main.py` | Env-gated `docs_url`/`redoc_url`/`openapi_url`; global exception handler; security-headers middleware; neutral 503 messages |
| `backend/vision.py`, `backend/voice.py`, `backend/feed.py`, `backend/broker.py` | Neutral "unavailable" messages for the not-configured errors (keep the exception types and the 503 status) |
| `backend/execution.py` | Log the corrupt-plan detail, return a generic 500 |
| `backend/.env.example` | Document `DOCS_ENABLED` |

### New dependencies

- None.

### Database changes

- None.

### Backward-compatibility risks

- **Disabling `/docs` in production breaks any workflow that reads the live Swagger page** (including the second partner's habit of checking the deployed API that way). Mitigation: the API contract is in `backend/README.md` and in this plan; local dev keeps docs on. Announce the change in the deploy notes.
- **Neutral 503 messages are less helpful for debugging.** The operator loses the "which provider is missing" hint. Mitigation: the backend logs the specific reason server-side at startup (which providers are configured, boolean only) so the Render logs still answer the question.
- **The global exception handler must not swallow `HTTPException`.** FastAPI's default handler for `HTTPException` must be preserved — only *unhandled* exceptions get the generic 500.

### Automated tests needed

- **New file `backend/test_docs.py` (or extend `test_auth.py`):**
  - With `DOCS_ENABLED=false` (the production setting) → `GET /docs` → 404, `GET /openapi.json` → 404, `GET /redoc` → 404.
  - With `DOCS_ENABLED=true` → `GET /docs` → 200 (dev only).
  - Trigger an unhandled exception (e.g. the entry==SL path before the fix, or a forced error in a test-only route) → 500 with `{"detail": "Internal error"}` and no traceback or file path in the body.
  - `GET /broker/account` and `GET /broker/status` responses contain no key-like fields (assert no key in the JSON contains `token`, `secret`, `api_key`, `password`, `service_role` — a generic assertion that runs over the response dict).
  - The 503 for a missing vision provider says "unavailable" and does not contain the word "configured" or a provider name.

### How to test

- **Locally:** start with `DOCS_ENABLED=false` → `curl http://localhost:8000/docs` → 404; `curl http://localhost:8000/openapi.json` → 404. Start with `DOCS_ENABLED=true` → both return 200.
- **Production:** after the Render deploy, `curl https://my-trading-ai-by-muse.onrender.com/docs` → 404; `curl .../openapi.json` → 404. This is a one-line check that must be in the deploy verification (§B).

---

## B. Proposed implementation sequence

Order matters: each step's dependency is named. Do not start step N+1 until step N's tests pass.

| Step | Work | Depends on | Done when |
|---|---|---|---|
| **0. Sync the tree** | Pull remote head `243bca6` into the local tree (the local copy is not a git checkout — clone or otherwise sync it first). Confirm the local tree matches the remote head exactly. Confirm with the second partner who owns `main` during Phase 1 (one writer at a time, or a feature branch + PR). | Nothing | `git log` shows `243bca6` as head locally; the one-line CORS diff is gone |
| **1. Prerequisite fixes** | Fix the entry==SL crash (`risk_engine.py`: guard `risk_pips <= 0` → return the veto); add `"broker_close"` to `LIVE_SOURCES` (`performance.py:42`); fix the corrupt-store silent data loss (`store.py` `_load`: quarantine the corrupt file with a `.corrupt-<timestamp>` backup and raise, instead of returning empty); fix `BrokerStore._load` `float()` outside the `try` (`store.py:879`). Add regression tests for each. | Step 0 | The 4 regression tests pass; the existing 160 tests still pass |
| **2. Schema correction + apply** | Rewrite `supabase/schema.sql` (§5): fix order, add 7 tables, add missing columns, add indexes, partial unique index, `updated_at` trigger, RLS for all tables, storage bucket definition. Check whether the live project already has tables (via `information_schema`); apply fresh or migrate accordingly. Run the two-user RLS verification and record it in `supabase/README.md`. | Step 0 (independent of step 1 — can run in parallel) | `pg_policies` shows one policy per table; the two-user check passes; the apply is recorded |
| **3. Backend auth module** | Write `backend/auth.py` (JWKS fetch/cache, `verify_token`, `get_current_user`). **First** verify the project's actual token algorithm (fetch the JWKS endpoint, decode one real token header). Add `PyJWT` + `cryptography` to `requirements.txt`. Add the service-role-key presence check (boolean only). | Step 0; needs the Supabase project URL (known) | `test_auth.py` passes (401 matrix + valid-token 200 + JWKS-failure 503) |
| **4. Store user_id scoping** | All 9 stores gain `user_id` (required, no default) on every method; per-user active plan; per-user paper accounts; per-user voice directory; journal status vocabulary change (`closed` → `won`/`lost`/`breakeven`/`cancelled`) to match the SQL. Backfill/seed decision (C4) implemented. Disable the global notification webhook. | Steps 1, 3 | `test_authorisation.py` passes for all 9 resources |
| **5. Apply auth + scoping to all 50 endpoints** | Add `Depends(get_current_user)` to the 50 handlers in `main.py`; thread `user_id` into every store call; add the cross-resource link validations; add `GET /users/me/settings` + `PATCH /users/me/settings`; extend `GET /broker/status`. Land `backend/conftest.py` in the **same commit**. | Steps 3, 4 | Full suite passes (160 existing + new); the route-inventory 401 test passes |
| **6. Frontend auth** | Install `@supabase/ssr`; add the Supabase clients, `middleware.ts`, the login/signup/reset pages, the callback route, `AuthGate`; wire the Bearer header into `api.ts` `request()` + the 401 redirect; add the logout button and the Broker-tab settings section. Set the Supabase redirect URLs in the dashboard. | Step 5 (the frontend needs the authed backend to be testable) | Manual local flow passes: signup → confirm → login → reload → logout → reset (see §1/§2) |
| **7. Broker hardening** | Kill-switch + daily-loss checks in `execution.py` (§9); `Idempotency-Key` on manual-levels orders; live-close confirmation (`broker.py:916`); per-user paper accounts verified end-to-end. | Steps 4, 5 | `test_kill_switch.py` + the extended `test_execution.py` / `test_broker.py` pass |
| **8. Rate limiting** | `backend/rate_limit.py` + `slowapi`; decorators on the 10 groups (§8); 429 handling in `api.ts`. | Step 5 | `test_rate_limits.py` passes; normal tab use is unaffected |
| **9. Docs lockdown + error hygiene** | Env-gated docs (§10); global exception handler; neutral 503 messages; security headers; `.dockerignore` + `.gitignore` gaps; remove the dead `FRONTEND_URL` var from `.env.example`. | Step 5 (independent of 6–8 — can run in parallel) | `test_docs.py` passes; `GET /docs` → 404 with `DOCS_ENABLED=false` |
| **10. Deploy + verify** | Deploy backend to Render first, verify (401 matrix, `/health`, `/docs` 404, `GET /broker/status` shows `live_trading_enabled: false` + `trading_halted: false`); then deploy the frontend to Vercel, verify the login flow end-to-end; then run the two-user production authorisation check (§4). Record every result. | Steps 5–9; decisions C1–C7 | The §E checklist is fully ticked |

**What is deliberately not in Phase 1:** the store→Supabase migration (next phase); per-user broker credentials; WebRTC voice; the OANDA feed adapter; the practice-order run; any new trading feature. Adding any of those inside Phase 1 would mix a safety change with a feature change and make a failure un-attributable.

---

## C. Decisions that require the user's approval

| # | Decision | Recommendation | If not approved / alternative |
|---|---|---|---|
| C1 | **Registration: public signup or closed?** Anyone with the URL can create an account, or only invited users? | **Closed for Phase 1** — disable public signup in the Supabase dashboard ("Allow new users" off) and create the operator's account manually (or via the dashboard invite). Open it later when the product is ready for other traders. A public trading product with an open signup on day one is a support, abuse, and regulatory surface you do not need while proving the system. | If public: enable signup, add a CAPTCHA (Supabase supports hCaptcha) in the same step, and accept the abuse-monitoring burden. |
| C2 | **Email provider for auth emails** (confirmation, password reset) | Supabase built-in SMTP for Phase 1 (zero setup), with a note that it is rate-limited; move to a custom SMTP provider before opening registration. | Custom SMTP now (e.g. the operator's existing mail provider) — needs the SMTP host/port/user/password in the Supabase dashboard, which is a separate setup step. |
| C3 | **Session strategy** | Bearer token header from the Supabase session (recommended in §A.2) + httpOnly cookies for the Next.js app session. | Cookie-based API auth — rejected (CSRF surface, cross-origin complexity); do not choose this without a fresh design review. |
| C4 | **What happens to the existing JSON data** (seed plan + any runtime data on Render) | **Backfill to the owner:** the seed plan in `backend/data/strategies.json` becomes the first user's plan on their first login (copied, not shared); any runtime JSON on Render is treated as the owner's and backfilled to their `user_id` once, with a backup taken first. If the Render runtime data cannot be retrieved, it is lost — record that honestly. | **Wipe:** start every user (including the operator) with an empty account and re-create the seed plan manually. Simpler, but the operator loses any runtime data on Render. |
| C5 | **Daily loss limit default + who can change it** | Default **2R** per user per UTC day; the user can change it (0.5R–10R, or 0 = disabled) from the Broker tab settings. The operator cannot raise another user's limit. | A different default (e.g. 3R, matching the worst day of the default plan) or a %-of-balance limit instead of R. State the unit explicitly — R is the product's unit, do not switch to dollars without a reason. |
| C6 | **Vercel Deployment Protection (SSO)** | Keep it **on** while Phase 1 is tested (it is an extra, free layer), and disable it only when the product is ready for the operator to use from a normal browser. Production auth testing then needs a Vercel team login until it is disabled. | Disable it now so the login page is publicly reachable for testing — faster, but the frontend is public before auth is proven. |
| C7 | **Rate-limit thresholds** | The table in §8 (analysis 10/h, voice turns 30/h, speak 30/h, orders 20/h + 5/min, ticks 120/min, backtests 10/h, global 300/min). | Different numbers — say which endpoint and why; the limits are constants in `backend/rate_limit.py` and are trivial to change, but changing them after launch needs a redeploy. |
| C8 | **Phase 1 scope: keep JSON stores or migrate to Supabase now?** | **Keep JSON with `user_id` in Phase 1; migrate in the next phase** (the scope decision at the top of this plan). The corrected schema is applied now so RLS is real and tested. | Migrate the stores inside Phase 1 — a bigger, riskier phase (ID remapping, voice Storage, the service-role client). Only choose this if the operator accepts that Phase 1 will take roughly twice as long and that a storage bug and an auth bug would be indistinguishable. |
| C9 | **Kill-switch ownership** | Global kill-switch is operator-only via the Render env var (no API endpoint flips it); per-user kill-switch is the user's own toggle. | An admin user/role that can flip the global switch via the API — needs an admin role, an admin login, and an audit log. Out of scope for Phase 1; do not add it casually. |
| C10 | **Global notification webhook (`NOTIFY_WEBHOOK_URL`)** | **Disable it in Phase 1** (it POSTs trade data to a third party and cannot be scoped per user). | Keep it, scoped to the operator only — needs a per-user webhook URL in `user_settings` and an explicit opt-in; that is a later feature, not a one-line keep. |

---

## D. Biggest risks in implementing this phase

1. **A missed `Depends` leaves an endpoint open — and the open endpoint is the one that places orders.** The 51-endpoint surface is large and the change is mechanical, which is exactly when a line gets skipped. **Mitigation:** the route-inventory test in `test_auth.py` (iterate `app.routes`, assert 401 without a token on every non-`/health` route) makes a missed endpoint fail the suite, not the production deploy. Run it in CI if CI exists; if it does not, run it by hand before every push.
2. **A missed `user_id` filter leaks another user's data — silently.** Unlike a missing `Depends` (which is loud), a store method that forgets to filter returns the wrong rows with a 200. **Mitigation:** `user_id` is a required argument with no default (§4), so a missed call site is a `TypeError`; and `test_authorisation.py` covers all 9 resources with a two-user matrix, including list endpoints.
3. **JWT algorithm / issuer / audience misconfiguration.** Supabase projects can issue RS256 or (legacy) HS256; the `aud` is `authenticated` and the `iss` has a specific shape (`https://<project>.supabase.co/auth/v1`). Getting any of these wrong means every request 401s — or, worse, verification is silently disabled to "make it work". **Mitigation:** verify the actual token before writing `auth.py`; fail loudly at startup if the JWKS cannot be fetched; never add a "skip verification" flag, even temporarily.
4. **The per-user paper account and the active-plan changes are stateful and subtle.** A shared balance or a global active plan that survives the refactor is a cross-user leak that no 401 test will catch (the requests are authenticated — they just return the wrong user's data). **Mitigation:** the two-user matrix in `test_authorisation.py` explicitly covers balances, active plans, and performance.
5. **Deploying auth while the frontend is behind Vercel SSO and the backend is already public.** The end-to-end login flow cannot be verified from a normal browser until the SSO decision (C6) is made, and the backend is public *right now* — every day Phase 1 is not deployed, the unauthenticated API (including order placement) is reachable by anyone who finds the Render URL. **Mitigation:** treat the Render URL as already known (it is in the repo's history and in the audit) and prioritise the backend deploy (step 10, backend first). As an emergency stopgap *before* Phase 1 lands, the operator can restrict the Render service's ingress or rotate the deployment — but do not present that as a substitute for auth.
6. **The kill-switch / daily-loss-limit is safety-critical code on the money path.** A bug can fail in either direction: blocking all trading (annoying, visible) or failing to block (dangerous, silent). **Mitigation:** the checks sit after idempotency and before placement (§9), the default state is "trading allowed" (so a bug in the *reading* of the setting fails open only if the setting itself is missing — instead, fail closed: if the settings row cannot be read, refuse the order with a 503 and log it), and `test_kill_switch.py` covers both directions.
7. **Secret handling — the service-role key.** One misconfiguration (a `NEXT_PUBLIC_SUPABASE_SERVICE_ROLE_KEY`, a `.env` baked into the Docker image, a key pasted in chat) gives full database bypass. There have already been two pasted-secret incidents in this project's history (GitHub token, 7 Dec 2026; OpenAI key, 8 Dec 2026). **Mitigation:** §6 (provision-but-don't-use in Phase 1, `.dockerignore`, `.gitignore` gaps, the frontend grep check, the rotation procedure in `supabase/README.md`).
8. **Building on a stale local tree / two writers on `main`.** The local tree is behind the remote head by one commit today, and a second AI partner is now working on the same repo. A Phase 1 branch built on `63d6754` will conflict with `243bca6` (trivially — one line) and with anything the second partner pushes. **Mitigation:** step 0 (sync first), one writer on `main` at a time or a feature branch + review, and a short note in the repo (or the handover) naming who owns which phase.

---

## E. Definition of done — when Phase 1 is complete

Phase 1 is complete **only when every item below is ticked with evidence** (a test run, a curl output, or a dashboard screenshot — not an assertion). If any item is unticked, Phase 1 is not done, even if the code is written.

### Authentication

- [ ] `GET /health` returns 200 without a token; **every other endpoint returns 401 without a token** (proven by the route-inventory test in `test_auth.py`, run against the deployed backend with `curl` — no token → 401 on all 50).
- [ ] A valid Supabase JWT returns 200 and the response is scoped to that user.
- [ ] An expired token, a malformed token, a wrong-signature token, and a wrong-audience token each return 401.
- [ ] The full local flow works: signup → email confirmation → login → page reload (still logged in) → logout → login → password reset → login with the new password.
- [ ] A wrong password is rejected; an expired reset link is rejected.

### Authorisation

- [ ] **Cross-user access returns 403** for every resource type (strategies, analyses, trade plans, monitoring sessions, voice sessions, notifications, journal entries, backtests, broker orders, broker positions) — proven by `test_authorisation.py` and by the two-user production check.
- [ ] Every list endpoint returns **only the caller's rows** (proven with two users who each have data).
- [ ] The paper account is per-user: user A's trades do not change user B's balance, and B's order/position lists are empty.
- [ ] `GET /performance` for a user with no trades shows zeros even when another user has trades.
- [ ] A `user_id` supplied in a request body is ignored (the stored row carries the JWT's user id).

### Broker safety

- [ ] `POST /broker/orders` with `broker=live` returns 403 while `LIVE_TRADING_ENABLED=false` (and the response is never a paper order).
- [ ] The global kill-switch on → paper and live orders return 403; `confirm-entry?place_order=true` returns 403 and the session stays in CONFIRMATION; position closes still succeed.
- [ ] The per-user kill-switch on → the same 403s for that user only.
- [ ] Daily loss limit: two closed losses totalling −2R today → the next order returns 422; yesterday's losses and open unrealised losses do not count.
- [ ] The risk engine veto still wins: a vetoed setup returns 422 with no order, before and after the kill-switch checks (the gate order is idempotency → halt → daily loss → re-validation → routing).

### Rate limiting

- [ ] Exceeding the analysis limit returns **429** with a `Retry-After` header, and no analysis is created by the rejected request.
- [ ] Exceeding the order limit returns 429 and no order is created.
- [ ] User A exhausting their quota does not affect user B.
- [ ] Normal tab use (all 10 tabs, ordinary clicking) never triggers a 429.

### Docs and responses

- [ ] `GET /docs`, `GET /redoc`, and `GET /openapi.json` return **404** on the production backend (`DOCS_ENABLED=false`).
- [ ] An unhandled error returns a generic 500 with no traceback or file path in the body.
- [ ] `GET /broker/account` and `GET /broker/status` responses contain no field matching `token`, `secret`, `api_key`, `password`, or `service_role` (asserted by test).
- [ ] The 503 for a missing provider says "unavailable" and does not state which provider or key is missing.

### Secrets and deployment

- [ ] No `SERVICE_ROLE` string appears anywhere under `frontend/` (grep check).
- [ ] The Docker image contains no `.env` file (build + inspect).
- [ ] `SUPABASE_SERVICE_ROLE_KEY` is set in the Render env only; no `SERVICE_ROLE` variable exists in Vercel.
- [ ] The deployed frontend's JavaScript bundle does not contain the service-role key or its name in a value position.
- [ ] `LIVE_TRADING_ENABLED` is `false` on Render (verified in the dashboard, not assumed).
- [ ] `CORS_ORIGINS` on Render includes the Vercel production origin and `http://localhost:3000`, and nothing else.
- [ ] The Supabase schema is applied to the live project and the two-user RLS check passes (recorded in `supabase/README.md`).

### Tests and regression

- [ ] The full backend suite passes: the 160 pre-existing tests **plus** all new tests (`test_auth.py`, `test_authorisation.py`, `test_kill_switch.py`, `test_rate_limits.py`, `test_docs.py`, and the extended execution/broker tests). Zero failures, zero skips that hide a real check.
- [ ] The entry==SL regression test passes (no 500; the veto is returned).
- [ ] The `broker_close` → performance regression test passes.
- [ ] The corrupt-store test passes (corrupt file is quarantined, not silently discarded).
- [ ] No live trading was enabled at any point during Phase 1 (verify `LIVE_TRADING_ENABLED=false` before and after the deploy).

### Handover

- [ ] `supabase/README.md` records the applied schema version, the RLS verification result, the key inventory, and the rotation procedure.
- [ ] `docs/PHASE1_TESTING.md` (or the equivalent) records the manual test script and the production verification results (the curl outputs, not a summary).
- [ ] The second AI partner has been told: the auth module is `backend/auth.py`, the enforcement point is `get_current_user`, the store seam is the `user_id` parameter on every store method, and the next phase is the store→Supabase migration.

---

## Appendix 1 — File-change checklist (every file Phase 1 touches)

| File | Change | Section |
|---|---|---|
| `backend/auth.py` | **New** — JWKS, `verify_token`, `get_current_user`, service-role presence check | §3, §6 |
| `backend/rate_limit.py` | **New** — `Limiter`, `key_func`, limit constants | §8 |
| `backend/conftest.py` | **New** — autouse auth override for tests | §3 |
| `backend/main.py` | `Depends` on 50 endpoints; `user_id` threading; ownership checks; link validations; `GET/PATCH /users/me/settings`; extended `/broker/status`; env-gated docs; global exception handler; security headers; neutral 503s | §3, §4, §7, §9, §10 |
| `backend/store.py` | `user_id` on all 9 stores; per-user active plan; per-user paper accounts; per-user voice dir; `UserSettingsStore`; corrupt-file quarantine; `BrokerStore._load` float fix | §1 (prereq), §4, §7, §9 |
| `backend/execution.py` | `user_id` + trading controls; halt checks after idempotency; idempotency key for manual levels | §7, §9 |
| `backend/broker.py` | Live-close confirmation; per-user scoping via the store | §7 |
| `backend/monitoring.py` | Tick path: do not enter CONFIRMATION while halted | §9 |
| `backend/risk_engine.py` | Prerequisite: guard `risk_pips <= 0` → return the veto | §1 (prereq), §3 |
| `backend/performance.py` | Prerequisite: add `"broker_close"` to `LIVE_SOURCES` | §1 (prereq), §3 |
| `backend/notifications.py` | Disable the global webhook send | §4 |
| `backend/models.py` | `UserSettings`, `UserSettingsUpdate`; `BrokerOrderCreate.idempotency_key`; `BrokerPositionCloseRequest.live_trading_confirmed` | §7, §9 |
| `backend/requirements.txt` | `PyJWT==2.10.1`, `cryptography==44.0.0`, `slowapi==0.1.9` | §3, §8 |
| `backend/.env.example` | Document `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` (server-only), `DOCS_ENABLED`, `TRADING_HALTED`, `RATE_LIMIT_ENABLED`; remove the dead `FRONTEND_URL` | §3, §6, §8, §9, §10 |
| `backend/.dockerignore` | **New** — `.env`, `.env.*`, `.venv`, `__pycache__`, `data/runtime`, `*.pem`, `*.key` | §6 |
| `backend/test_auth.py` | **New** — 401 matrix, valid token, JWKS failure, route inventory | §3 |
| `backend/test_authorisation.py` | **New** — two-user matrix for all 9 resources | §4 |
| `backend/test_kill_switch.py` | **New** — global + per-user halt, daily loss limit, tick-while-halted | §9 |
| `backend/test_rate_limits.py` | **New** — 429s, per-user isolation, no side effects | §8 |
| `backend/test_docs.py` | **New** — docs 404 in prod, generic 500, no-secret responses | §10 |
| `backend/test_execution.py`, `backend/test_broker.py` | Extend — idempotency key, live-close confirmation, halt integration | §7, §9 |
| `.gitignore` | Add `.env.production`, `.env.staging`, `.env.*`, `*.pem`, `*.key` | §6 |
| `supabase/schema.sql` | Rewrite — order, 7 new tables, missing columns, indexes, partial unique index, `updated_at` trigger, RLS for all, bucket definition | §5 |
| `supabase/README.md` | **New** — apply procedure, RLS verification, key inventory, rotation | §5, §6 |
| `docs/PHASE1_TESTING.md` | **New** — manual test script + production verification record | §2, §E |
| `frontend/package.json`, `frontend/package-lock.json` | Add `@supabase/ssr` + `@supabase/supabase-js` | §1 |
| `frontend/lib/supabase/client.ts`, `frontend/lib/supabase/server.ts` | **New** | §1 |
| `frontend/middleware.ts` | **New** — session refresh + redirect | §1 |
| `frontend/app/login/page.tsx`, `frontend/app/signup/page.tsx`, `frontend/app/reset-password/page.tsx` | **New** | §1, §2 |
| `frontend/app/auth/callback/route.ts` | **New** | §1, §2 |
| `frontend/components/AuthGate.tsx` | **New** | §1 |
| `frontend/app/page.tsx` | Auth gate wrapper; email + logout in the header | §1, §2 |
| `frontend/lib/api.ts` | Bearer header on every request; 401 → `/login`; 429 surfaced distinctly | §1, §3, §8 |
| `frontend/components/BrokerTab.tsx` | Settings section (kill-switch toggle, daily-loss input, halt/loss display); `Idempotency-Key` on place-order | §7, §9 |

## Appendix 2 — Environment variable inventory (names only)

| Variable | Where | Phase 1 use |
|---|---|---|
| `SUPABASE_URL` | Render backend env | JWKS URL + issuer (auth). Already in `.env.example` |
| `SUPABASE_SERVICE_ROLE_KEY` | **Render backend env only** | Provisioned, presence-checked, **not read by any code path in Phase 1** |
| `NEXT_PUBLIC_SUPABASE_URL` | Vercel frontend env (+ local `.env.local`) | Supabase browser/server clients |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Vercel frontend env (+ local `.env.local`) | Supabase Auth calls from the browser (public by design) |
| `NEXT_PUBLIC_API_URL` | Vercel frontend env (+ local `.env.local`) | Backend base URL (already required; production value **Not verified**) |
| `CORS_ORIGINS` | Render backend env | Must include the Vercel origin + `http://localhost:3000` |
| `DOCS_ENABLED` | Render (`false`), local (`true`) | Gates `/docs`, `/redoc`, `/openapi.json` |
| `TRADING_HALTED` | Render backend env | Global kill-switch; default `false` |
| `RATE_LIMIT_ENABLED` | Test env (`false`), Render/local (`true`) | Enables/disables the `slowapi` limiter |
| `LIVE_TRADING_ENABLED` | Render backend env | **Must remain `false` for all of Phase 1** |
| `OPENAI_API_KEY`, `OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, `FEED_API_KEY`, `FEED_PROVIDER`, `FEED_BASE_URL`, `NOTIFY_WEBHOOK_URL`, `PAPER_ACCOUNT_BALANCE` | Unchanged (Render backend env) | Unchanged behaviour; `NOTIFY_WEBHOOK_URL` is ignored in Phase 1 (§4) |
| `ENVIRONMENT` | Render (`production`), local (`development`) | Selects the docs default and the service-role presence check |

## Appendix 3 — What this plan does not do (explicitly out of scope)

- The store→Supabase migration (next phase; the schema is prepared now, the code moves later).
- Per-user broker credentials or per-user OpenAI keys.
- An admin role, admin panel, or user management UI.
- WebRTC voice, the OANDA feed adapter, the practice-order run.
- Any new trading feature, strategy, or UI tab beyond the auth pages and the Broker-tab settings section.
- A CI pipeline (the repo has none; the route-inventory and hygiene checks are written to run under plain `pytest` and `grep` so they work without one).
- Legal review of selling signals/advice (flagged in the audit §9.7; still open, still required before taking money from the public).

---

*Plan prepared 9 Dec 2026 from the audit report and a fresh read of the source. Nothing was modified, committed, or deployed in preparing it. No secret value was handled. Live trading was not enabled anywhere.*

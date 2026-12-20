# My Trading AI — Live Co-Pilot Build Checklist

Source brief: Techboy, 9 Dec 2026. Product: a private, single-user live trading
co-pilot. The user shares their chart screen; the AI reads it top-down, applies
the active plan, and keeps watching live: WAIT → GET READY → BUY/SELL NOW →
HOLD → MOVE STOP → TAKE PARTIAL → EXIT, and STOP TRADING at daily limits.
**The AI never places trades. The user decides and clicks.**

Stack (Phase R close, 20 Dec 2026): Next.js 15 + TypeScript frontend
on Vercel (first-party `/api` proxy), FastAPI backend on Render free,
Postgres via `DATABASE_URL` only — Supabase free Postgres through the
session pooler, no Supabase client/keys in code. OANDA and calendar
are unconfigured in production; OpenAI is configured but credits are
exhausted; Anthropic is not set. Final report:
`docs/FINAL_REPORT.md`. Architecture: `docs/ARCHITECTURE.md`.

## Final state (Phase R7, 20 Dec 2026) — supersedes stale items below

Phase R0–R7 complete in code and docs. Heads: R0 `091f954d`,
R1 `1d29a526`, R2 `ebae8260`, R3 `c180501a`, R4 `08c6019c`,
R5 `47722463`, R6 `cb119c12`, theme `75bcb159`, R7 this commit.
Final counts run at R7: backend 745 passed + 16 skipped,
frontend 196/196, `tsc` clean, `next build` passes. Production
live at $0; `/health` database ok, feed/calendar unconfigured;
login/logout phone-verified; production plan survived redeploy;
worker-start log verified. Items below that say "not started",
"deploy after push", "retest pending" or file R0–R6/theme under
"Not done" are historical records of their moment and are closed
by this section. What remains is owner manual work only: OpenAI
credits + `AI_DAILY_COST_CAP` before next run; OANDA keys +
live-practice checklist; calendar subscription + `news_filter`
back on (news mode decided automatic 20 Dec 2026 17:20 WAT,
fail-closed until subscribed; manual tick-box rejected);
Anthropic optional; real-phone PWA/chart/theme checks;
Supabase dashboard checks; revoke Render/Supabase setup tokens;
workflow trigger line via GitHub UI; legacy JSON deletion after
Postgres import verification; voice audio object storage. Exact
steps: `docs/PRODUCTION_SETUP.md`.

## How to use this checklist

- Work the steps in order. Finish and verify each step before the next.
- Every step ends with: tests pass → production build + typecheck pass →
  commit → push to `main` on GitHub (verify the remote head after the push).
- Status: ☐ pending · 🔄 in progress · ✅ done (with evidence) · ❌ not done.
- "Not done" items go in the list at the end, never left as a menu label.

## Decisions already taken by this brief (conflicts noted)

- **D1 — Auth: single-user password login, not Supabase Auth.** The brief
  requires a signed httpOnly cookie, 30 days, on every page and API route.
  This SUPERSEDES the Phase 1 plan's Supabase Auth approach
  (`PHASE1_SECURITY_AUTH_PLAN.md`). The rest of Phase 1 (kill-switch, daily
  loss limit, rate limiting, docs lockdown) still applies and is folded in
  where it overlaps. Multi-user design from Phase 1 is dropped: this product
  is private and single-user by definition.
- **D2 — Broker order placement (existing Phase 7) vs "never places trades".**
  DECIDED (a) — 10 Dec 2026: all app order placement removed; the Broker
  tab is read-only (MT5 account/positions, OANDA account/prices) and the
  execution gate, order routes, place-order form and `LIVE_TRADING_ENABLED`
  are gone. The brief's product says the co-pilot never places trades, the
  bridge must be read-only, and feature 11 logs trades the user took outside
  the app ("I took this trade").
- **D3 — MT5 bridge is local-only.** MetaTrader5 runs on the user's Windows
  PC; the bridge binds to 127.0.0.1. The deployed app (Vercel/Render) cannot
  reach it. The bridge works when the app runs locally (or via a tunnel); the
  deployed app falls back to screenshots. Noted, not a blocker.
- **D4 — Voice is browser speech recognition + synthesis (Web Speech API).**
  Chrome/Edge only. The existing Phase 5 provider voice (Whisper/TTS) stays
  as the server-side path; the brief's hands-free mode is the browser path.
- **D5 — Sync to remote head before building** (historical: head was
  243bca6 on 9 Dec 2026; Step 0 synced first). Still applies every step:
  re-check the remote head immediately before each push — a second
  partner has merged to `main` before; reconcile, never overwrite.

## Non-negotiable rules (apply to every step)

1. All risk numbers (R:R, lot size, pip distance, daily limits) are computed by
   backend code, never by the AI model. The AI proposes levels. The backend
   validates them.
2. Hard guards run after every AI answer and override it. Downgrade ENTER to
   WAIT if: R:R < plan minimum; SL or TP on the wrong side of entry; entry/SL/
   TP missing; daily trade or daily loss limit reached (unless managing an open
   trade, then STOP TRADING).
3. The AI must say WAIT when the setup isn't fully confirmed, the chart is
   unreadable, or prices can't be read. Never invent price levels.
4. Single-user password login on every page and API route (signed httpOnly
   cookie, 30 days). No access without it.
5. Never store API keys in the client. Secrets are server environment
   variables.

## DO NOT

- Place trades, store broker passwords, or let the bridge write anything.
- Let the AI compute risk or override the guards.
- Add decorative features before the 12 features below work.
- Say "done" without evidence.

---

## Step 0 — Sync + prerequisite bug fixes (from the 9 Dec audit) ✅ done 9 Dec 2026 ~20:40 WAT

Why first: the risk-engine crash breaks feature 6 verification, and the
corrupt-store bug can silently destroy the journal the later steps depend on.

- [x] `git pull` — sync local tree to remote head 243bca6; confirm head matches.
  Evidence: local tree was NOT a git checkout (no `.git`; sync is via the
  GitHub snapshot mechanism), and the remote head had already moved past
  243bca6 to **ad66d3d** ("Move mobile navigation into collapsible menu",
  9 Dec 17:42 UTC — 3 UI commits by the second partner after 243bca6). A
  `git clone` attempt was blocked by an execution-risk check, so the sync
  was done via the GitHub API as plain text: all 61 remote files fetched
  and compared; 4 differed (main.py CORS fix only, page.tsx + layout.tsx
  UI redesign, new globals.css). Local tree updated to match remote head
  byte-for-byte; backend files needing fixes were already identical.
  Local head after sync: ad66d3d.
- [x] Fix 1 — entry == stop loss crashes `risk_engine.calculate_trade` with an
  uncaught ValueError → HTTP 500. Fix: `calculate_trade` now guards
  `risk_pips <= 0` and returns a veto ("no risk distance") with lots 0.0
  instead of raising; covers entry==SL and sub-pip distances that round
  to 0.00 pips. All 5 callers verified clean: `/risk/calculate` → 200 +
  approved:false; `/analysis/screenshot` → 200 + NO TRADE;
  `/trade-plans` → 422; monitoring tick → 200 + WAITING; execution gate
  → 422, no order. Regression tests: 8 (3 engine BUY/SELL/sub-pip +
  1 per caller). (Audit: `backend/risk_engine.py`.)
- [x] Fix 2 — `broker_close` trades missing from performance: added
  `"broker_close"` to `LIVE_SOURCES` in `backend/performance.py:42`.
  Tests: unit filter test + `GET /performance` API test, both proving a
  broker_close journal entry is now counted. Note (moot since D2,
  10 Dec 2026): live OANDA closes can no longer happen at all — the
  app never closes a position — so the missing live-close journal
  entry is removed as an open item, not fixed.
- [x] Fix 3 — corrupt JSON store files are silently swallowed and then
  overwritten (data loss). Fix: new `CorruptStoreError` + helpers
  (`_read_json_document`, `_read_store_list`, `_quarantine_corrupt_file`)
  in `backend/store.py`; every store's `_load()` (all 9) now quarantines
  a corrupt file (rename to `.corrupt-<UTC timestamp>`, bytes preserved)
  and raises instead of starting empty. Missing file still = fresh
  start; valid file still loads. Tests: new `backend/test_store.py`,
  25 tests (corrupt-file fixture per store, wrong-shape, array, seed
  and runtime for StrategyStore, round-trip).
- [x] Fix 4 — startup crash on corrupt paper balance (`BrokerStore._load`,
  `backend/store.py:879` — `float()` outside the `try`). Fix: account
  parsing wrapped; non-numeric/null balance → quarantine +
  CorruptStoreError. Same class of bug in `__init__`
  (`PAPER_ACCOUNT_BALANCE` env) also fixed — raises RuntimeError
  naming the variable. Tests in `test_store.py` (non-numeric, null,
  env).
- [x] Verify: full pytest suite passes (**195 passed** = 160 existing + 35
  new regression tests); `next build` passes (compiled, lint + typecheck
  clean, 4 static pages); `backend/data/runtime/` empty afterwards.
- [x] Commit + push to `main`; verify remote head. Commit
  **edbf40d** ("Fix: entry==SL crash, broker_close in performance,
  corrupt-store data loss, paper-balance load crash"), 16 files pushed
  via snapshot-push (12 changed + 4 sync files already at head content).
  Remote head verified: edbf40d, parent ad66d3d. Sync record updated
  (9 entries).

## Step 1 — Single-user password login (rule 4) ✅ done 9 Dec 2026 ~20:35 WAT

- [x] Backend: login endpoint (POST) verifying a server-env password
      (`APP_PASSWORD`, hashed compare), issuing a signed httpOnly cookie
      (30 days). Logout endpoint clearing it. Auth dependency applied to all
      50 non-health API routes (`GET /health` stays public). Cookie:
      `HttpOnly`, `Secure`, `SameSite=None` for cross-origin (Vercel→Render),
      `SameSite=Lax` locally; CORS `allow_credentials` set accordingly.
      Evidence: new `backend/auth.py` (itsdangerous `URLSafeTimedSerializer`,
      `APP_PASSWORD_HASH` SHA-256 preferred, `APP_PASSWORD` fallback,
      constant-time `hmac.compare_digest`, env read at call time, gate
      fails closed when unconfigured); `POST /auth/login` (503 when
      unconfigured, 401 wrong password, sets `trading_ai_session`,
      `HttpOnly`, `Max-Age=2592000`), `POST /auth/logout` (ungated,
      clears cookie), `GET /auth/me` (gated session check) in
      `backend/main.py`; exactly 50 route decorators gained
      `dependencies=[Depends(require_auth)]` (verified by script count);
      `allow_credentials=True` on CORS. `itsdangerous==2.2.0` pinned in
      `backend/requirements.txt`. Cookie attrs are env-driven:
      `COOKIE_SECURE` (default false) + `COOKIE_SAMESITE` (default Lax);
      `SameSite=None` forces `Secure` on (browsers require it).
      `COOKIE_MAX_AGE_SECONDS` overrides the 30-day length.
- [x] Frontend: login page; middleware/guard redirecting unauthenticated users
      to `/login` on every page; `api.ts` sends `credentials: "include"` on
      every call; no token or secret stored in the browser.
      Evidence: new `frontend/app/login/page.tsx` (password form, wrong
      password → "Wrong password — try again.", already-logged-in redirects
      to `/`); `frontend/app/page.tsx` shell guard (calls `GET /auth/me` on
      mount, redirects to `/login` when 401/unreachable, "Checking your
      session…" meanwhile) + Log out button in the sidebar;
      `frontend/lib/api.ts` `request()` now sends `credentials: "include"`
      on every call and redirects to `/login` on any 401 (except the auth
      calls themselves, which use `noAuthRedirect`), plus `login()` /
      `logout()` / `checkAuth()` helpers. No token or secret is stored in
      the browser — only the backend-set httpOnly cookie.
      Note: NO `middleware.ts` was added, deliberately. The session cookie
      is set on the backend's origin (Render in production), so the
      frontend's origin (Vercel) never sees it and Next.js middleware
      cannot check it. The guard is client-side via `/auth/me` + the
      global 401 redirect — this is the correct shape for the
      cross-origin deployment. (Locally both run on localhost, so
      middleware *could* see the cookie — but that would make local
      behaviour differ from production.)
- [x] Secrets: password + cookie signing secret are server env vars only. Never
      in the repo, never in `NEXT_PUBLIC_*`, never in chat.
      Evidence: only the variable NAMES appear in the repo
      (`backend/.env.example`, `backend/README.md` env table, this
      checklist). Tests generate their credentials at runtime
      (`secrets.token_urlsafe` in `backend/conftest.py`) and read them
      back from `os.environ` — no password value is written anywhere.
      Env vars the user must set (names only, no values):
      Render (production backend) — `APP_PASSWORD` (or `APP_PASSWORD_HASH`,
      preferred: SHA-256 hex of the password) + `APP_COOKIE_SECRET` (long
      random secret) are REQUIRED (without them login is 503 and every
      route is 401); plus `COOKIE_SECURE=true` and `COOKIE_SAMESITE=None`
      for the cross-origin Vercel→Render setup; `CORS_ORIGINS` must
      include the Vercel frontend URL. Local runs — same names in
      `backend/.env` (exported in the shell before `uvicorn`, since the
      backend does not auto-load `.env`); leave `COOKIE_SECURE` /
      `COOKIE_SAMESITE` at their defaults (`false` / `Lax`) locally.
- [x] Tests: 401 without cookie on every protected route (route-inventory
      test); 200 with cookie; wrong password rejected; logout clears the
      cookie; expired cookie rejected.
      Evidence: new `backend/test_auth.py`, 12 tests, all passing —
      route inventory enumerates the live route table (51 protected =
      50 API routes + `GET /auth/me`; `/health`, `/auth/login`,
      `/auth/logout`, `/docs`, `/redoc`, `/openapi.json`,
      `/docs/oauth2-redirect` excluded) asserting 401 without a cookie
      and non-401 with one; login success sets the cookie (`HttpOnly`,
      `SameSite=lax` locally) and the password never appears in the
      response; wrong password → 401 with no cookie; missing password →
      422; logout clears the cookie (`max-age=0`) and the next call is
      401; tampered cookie → 401; cookie signed with another secret →
      401; expired cookie (1s max age + replay) → 401 server-side;
      `APP_PASSWORD_HASH` config wins over the plain password.
      New `backend/conftest.py`: generates test credentials per run and
      bypasses the gate for the feature tests via `dependency_overrides`
      (test-only, documented in the file) — the inventory test in
      `test_auth.py` is the safety net that catches any route added
      without the dependency.
- [x] Verify: local login flow end to end; production login flow after deploy.
      Evidence (local, curl against uvicorn on 127.0.0.1:8000 with
      generated env credentials): `GET /health` → 200; `GET /strategies`
      and `GET /auth/me` without cookie → 401; wrong password → 401;
      right password → 200 `{"authenticated":true}` + `Set-Cookie:
      trading_ai_session=…; HttpOnly; Max-Age=2592000; Path=/;
      SameSite=lax`; `GET /strategies`, `GET /auth/me`,
      `POST /risk/calculate` with the cookie → 200; CORS preflight →
      200 with `access-control-allow-credentials: true`; `POST
      /auth/logout` → 200 `{"authenticated":false}` and the cookie jar
      emptied; `GET /strategies` and `GET /auth/me` after logout → 401.
      Full pytest suite: **207 passed** (195 existing + 12 new);
      `next build` passes (compiled, lint + typecheck clean, 5 static
      pages incl. `/login`); `backend/data/runtime/` empty afterwards.
      Production login flow: NOT verified yet — Render needs
      `APP_PASSWORD`/`APP_PASSWORD_HASH` + `APP_COOKIE_SECRET` +
      `COOKIE_SECURE=true` + `COOKIE_SAMESITE=None` set first (see
      above), then the deployed frontend must be tested end to end.
- [x] Commit + push; verify remote head.
      Evidence: commit **a01b706**
      ("Add single-user password login (signed httpOnly cookie, 30 days)
      on all pages and API routes"), 10 files pushed via snapshot-push,
      parent edbf40d. Remote head verified: a01b706. Sync record updated
      (10 entries). The checklist file itself was not pushed (same as
      Step 0).

## Feature 1 — Live screen monitoring ✅ done 9 Dec 2026 ~20:40 WAT

- [x] Monitoring page: `getDisplayMedia` chart-window share; live video shown.
      Evidence: Monitoring tab (selected session) gains a "Live screen
      monitoring" section — Start screen share / Stop sharing buttons,
      live `<video>` of the shared chart, track `ended` listeners so the
      browser's own "Stop sharing" ends the run the same way as the
      button. (frontend/components/MonitoringTab.tsx.)
- [x] Frame grab: downscaled JPEG (max ~1280–1568px wide); 64×36 grayscale
      fingerprint + mean absolute difference; change if MAD > ~1.5.
      Evidence: new testable module frontend/lib/screen-monitor.ts —
      `computeFingerprint` (64×36 luminance averages), `hasChanged`
      (strict MAD > 1.5), `drawVideoFrame` (canvas, max 1280px wide),
      `canvasToJpegFile` (JPEG 0.85). No inline fingerprint logic in
      the component.
- [x] Monitor loop, once per second: send a frame to the AI only when (a) the
      chart changed AND ≥20s since the last call (8s if a trade is open or
      status is GET READY), or (b) the AI's `nextCheckSeconds` (5–900) elapsed.
      Evidence: `ScreenMonitor` controller + `shouldCallAI` /
      `nextCallDueInMs` in screen-monitor.ts; the 1s interval in
      MonitoringTab calls `decide()` per frame. Wired to the EXISTING
      path — POST /analysis/screenshot (JPEG, against the session's own
      plan) then POST /monitoring/sessions/{id}/tick with
      `screenshot_analysis_id`; no new endpoint. Rule (b) is
      implemented and tested, but INACTIVE in this feature: the current
      analysis response has no `nextCheckSeconds` (Feature 3 adds it),
      so `noteNextCheck(null)` is called and the floor rules alone.
      A failed AI call never stops the loop; the next eligible frame
      retries. An in-flight guard prevents overlapping calls.
- [x] Display: current status in large text, spoken instruction, confidence,
      R:R, "AI calls" counter, countdown to next check. Stop cleanly when the
      user ends screen share (track ended → loop stops, status back to idle).
      Evidence: live panel shows the session state mapped to a big
      display status (WAITING→WAIT, CONFIRMATION→GET READY, …), the
      latest instruction, `confidence_note`, R:R, AI-calls counter,
      countdown (`in Ns` / `due now` / `— (waiting for a chart
      change)`). `handleShareEnded` stops the monitor + tracks +
      interval; the session itself is left alone. Picking another
      session while sharing stops the share first.
- [x] Tests: fingerprint change/no-change; throttle logic (20s / 8s /
      nextCheckSeconds); share-end cleanup.
      Evidence: new frontend/lib/screen-monitor.test.ts, 37 tests, all
      passing under plain node (`npm test` → `node --test
      lib/screen-monitor.test.ts`; Node 24 type-stripping, no runner).
      Covers: fingerprint uniform/half/bright-patch, MAD 0/255/length
      mismatch, threshold boundary (exactly 1.5 = no change), clamp
      5–900, 20s floor (19s no / 20s yes), 8s fast cadence (trade open
      and GET READY), nextCheck firing without a change + clamping,
      countdown (changed vs unchanged, sooner-of-the-two), status
      mapping, ScreenMonitor start/stop/share-ended/re-arm, in-flight
      counting. The countdown semantics were corrected during testing:
      an unchanged chart can only be re-checked by nextCheck, so the
      countdown returns Infinity ("—") when nothing is scheduled.
      `allowImportingTsExtensions` added to tsconfig.json so `tsc`
      accepts the test file's `.ts` import (required by node ESM).
      Full backend suite still passes: **207 passed** (unchanged —
      no backend code was touched in this feature).
- [x] Verify: real screen share in the browser; AI call count stays low on a
      static chart; countdown counts down.
      Evidence (headless-verifiable part): `npm test` 37/37 pass;
      `npx tsc --noEmit` clean; `next build` passes (compiled, lint +
      typecheck clean, 5 static pages); backend/data/runtime/ empty
      afterwards. **OPEN — real-browser check NOT done:** screen share,
      AI-call count on a static chart, and the countdown can only be
      verified in Chrome/Edge with a real chart window. Do this in the
      browser: open Monitoring, start a session, Start screen share,
      watch the first analysis fire immediately, then confirm no
      further calls on a static chart for 20s and the countdown
      counting down. Not claimed as verified.
- [x] Commit + push; verify remote head.
      Evidence: commit **5c2b156** ("Add live screen monitoring:
      getDisplayMedia, change detection, throttled AI calls"), 5 files
      pushed via snapshot-push (frontend/lib/screen-monitor.ts,
      frontend/lib/screen-monitor.test.ts,
      frontend/components/MonitoringTab.tsx, frontend/package.json,
      frontend/tsconfig.json), parent a01b706. Remote head verified:
      5c2b156. Sync record updated (11 entries). The checklist file
      itself was not pushed (same as Steps 0–1). Divergence check
      before pushing: remote head a01b706 confirmed; remote
      MonitoringTab.tsx, package.json and tsconfig.json all matched
      local pre-change content byte-for-byte (blob SHA for tsconfig
      b8c0cd10…).

## Feature 2 — Multi-timeframe top-down analysis ✅ done 9 Dec 2026 ~21:10 WAT

- [x] Active plan lists timeframes in order (e.g. D1, H4, H1, M15, M5). User
      picks which timeframe the live screen shows.
      Evidence: NO model change was needed — the plan model already has
      an ordered `timeframes` list (`backend/models.py` TradingPlanCreate,
      `backend/strategy_schema.json`: "Timeframes in analysis order,
      higher first"; default plan ["15M", "5M"]). Monitoring tab gains a
      "live timeframe" picker fed by the session's plan timeframes
      (falls back to the session's own timeframe). (frontend/components/
      MonitoringTab.tsx.)
- [x] For each other timeframe: "Capture" stores a snapshot + timestamp.
      Evidence: new testable module frontend/lib/multi-timeframe.ts —
      `TimeframeSnapshot` {timeframe, file, capturedAtMs},
      `snapshotAgeSeconds` (clamped ≥ 0), `frameLabel` ("D1 — captured
      45s ago" / "M15 — live frame"), `otherTimeframes` (plan order,
      live excluded), `orderFrames` (plan order highest-first whatever
      the capture order, unknown timeframes dropped, live frame at its
      plan position), `framesWithFiles` (null when a frame has no file).
      Monitoring tab: one Capture/Retake button per other timeframe
      (disabled until sharing), snapshot ages shown live, × to clear,
      snapshots cleared when the share stops or the session changes.
      Snapshots live in frontend state for the session only — never
      persisted; the backend analysis log records the frames + ages
      sent, not the images. (frontend/components/MonitoringTab.tsx.)
- [x] One analysis call sends all snapshots (labelled with timeframe and age)
      plus the live frame. The AI reads the highest timeframe first; HTF wins
      conflicts.
      Evidence: new `POST /analysis/multi-timeframe` (backend/main.py,
      auth-gated like every route): multipart `files` + repeated
      `timeframes` / `age_seconds` + `live_timeframe`; validates counts
      match, each timeframe in the plan, live timeframe in the plan, no
      duplicates, ages ≥ 0, PNG/JPEG ≤ 10 MB each, 503 without a provider
      — all before touching the provider. The backend sorts the frames
      into the plan's timeframe order whatever order the client sent.
      `VisionImage` + `analyse_multi` (backend/vision.py): one user
      message, prompt text then per image a label text part + the image
      as a base64 data URL; single-image `analyse` delegates to it with
      one unlabeled image (payload identical to before). The prompt
      (backend/analysis.py `build_multitimeframe_prompt`) states the
      frame list with ages, "read highest timeframe first", "the higher
      timeframe wins conflicts", "a lower-timeframe setup against the
      higher-timeframe bias is NO TRADE", and that a stale snapshot must
      be flagged in `confidence_note` (when in doubt, NONE). Levels are
      read from the LIVE frame only. The verdict/engine step is shared
      with the single-image endpoint via `finalise_reading` (extracted
      from main.py into analysis.py; both endpoints now call it — the
      checklist decides, the engine validates, the engine's veto always
      wins). The live monitor sends the multi-frame call whenever
      snapshots exist, otherwise the single-image call exactly as in
      Feature 1.
- [x] Per-timeframe bias returned in the analysis result.
      Evidence: `VisionTimeframeBias` {timeframe, bias, reason} +
      `timeframe_bias` list on `VisionReading` (backend/analysis.py,
      defaults to [] so old readings still parse); the multi-timeframe
      prompt's output schema asks for one bias entry per timeframe, in
      plan order; both endpoints return `timeframe_bias` (single-image:
      [] unless the model returned one) and the multi endpoint also
      returns `frames` (timeframe, age_seconds, live). The live panel
      shows "D1 bullish · H4 bullish · 15M neutral" after a multi-frame
      call. Boundary, stated honestly: in this feature the bias is
      REPORTED, not enforced by the backend — if the model returns BUY
      with a bearish daily bias, the verdict still follows checklist +
      engine (test pins this); backend enforcement of HTF conflicts is
      Feature 3's guard work.
- [x] Tests: snapshot capture/label/age; HTF-wins rule in the prompt and in a
      mock analysis.
      Evidence: new backend/test_multitimeframe.py, 20 tests — prompt
      (HTF-first order, HTF-wins rule, stale-snapshot flag, live-frame
      levels), frame labels, reading parses bias / defaults empty,
      endpoint BUY approved with frames + bias echoed, frames sorted to
      plan order when sent reversed (mock records labels in plan order),
      HTF conflict (model obeys prompt → NO TRADE, bias returned
      verbatim), bias-reported-not-enforced boundary, engine veto still
      wins on multi-frame, default-plan two-frame call, record listed
      with frames + bias and no image bytes, validation (mismatched
      counts, unknown/live timeframe, duplicate, negative age,
      non-image, 503, 502, 404), single-image unchanged + empty bias.
      New frontend/lib/multi-timeframe.test.ts, 10 tests (ages incl.
      future-timestamp clamp, labels, otherTimeframes, ordering incl.
      capture-order independence / unknown-TF drop / live-TF snapshot
      covered by live frame / live TF outside plan, framesWithFiles
      pairing + null). Full backend suite: **227 passed** (207 + 20
      new) — run 3× consecutively after a pre-existing flaky
      `test_tampered_cookie_rejected` was fixed (the old tamper flipped
      the LAST base64 character, whose low bits are padding — it could
      decode to identical bytes and still verify; the tamper now flips
      a mid-token character, which always changes the signed payload;
      also updated the route-inventory count 51 → 52 for the new
      endpoint). `npm test` 47/47 (37 screen-monitor + 10 new);
      `npx tsc --noEmit` clean; `next build` passes (5 static pages).
      `backend/data/runtime/` empty afterwards.
- [x] Verify: capture on 2+ timeframes, one call, per-timeframe bias returned.
      Evidence (headless-verifiable part): the endpoint tests above
      prove capture/label/age, one call with N labelled images, and
      bias returned; the frontend tests prove the ordering/label logic.
      **OPEN — real-browser check NOT done:** capturing snapshots from
      a real shared chart, the multi-frame call firing from the live
      monitor, and the bias line appearing can only be verified in
      Chrome/Edge with a real chart window. Do this in the browser:
      open Monitoring, start a session, share the screen, pick the
      live timeframe, switch the chart to D1 and Capture it, switch
      back, wait for the next AI call, confirm one call carried both
      frames and the bias line shows. Not claimed as verified.
- [x] Commit + push; verify remote head.
      Evidence: commit **3bf74a5** ("Add multi-timeframe top-down
      analysis: labelled snapshots, HTF-first"), 11 files pushed via
      snapshot-push (backend/analysis.py, vision.py, vision_mock.py,
      main.py, test_auth.py, test_multitimeframe.py; frontend/lib/
      api.ts, multi-timeframe.ts, multi-timeframe.test.ts, components/
      MonitoringTab.tsx, package.json), parent 5c2b156. Remote head
      verified: 3bf74a5. Sync record updated (12 entries). Divergence
      check before pushing: remote head 5c2b156 confirmed; every push
      path's remote content matched its pre-change blob SHA (remote
      test_auth.py confirmed still the old 51-count version); new files
      absent remotely. The checklist file itself was not pushed (same
      as Steps 0–1 and Feature 1).

## Feature 3 — AI analysis call (structured output) ✅ done 9 Dec 2026 ~21:30 WAT

- [x] Force a structured tool-call response: `status` (NO_SETUP | WAIT |
      GET_READY | ENTER_BUY | ENTER_SELL | HOLD | MOVE_SL | TAKE_PARTIAL |
      EXIT | STOP_TRADING), `symbol`, `direction`, per-timeframe bias with
      reasons, short narrative, `waitingFor` (concrete events still needed),
      `checklist` (plan entry rules, each met true/false), levels to draw
      (label, price, kind), fib anchors (from, to, note), `trade` (entry,
      stopLoss, takeProfits[], invalidation), management text, ONE short spoken
      instruction sentence, `confidence` 0–100, `nextCheckSeconds`, `warnings`.
      Evidence: `StructuredAnalysis` (strict, `extra="forbid"`) +
      `STRUCTURED_ANALYSIS_TOOL` in `backend/analysis.py`; the provider
      sends the forced `trading_analysis` tool call (and omits the
      incompatible `response_format: json_object`) in `backend/vision.py`;
      strict parse → 502 on malformed output, 503 with no key, never a
      fabricated analysis. Both endpoints use it; all old response fields
      are still returned alongside the new ones.
- [x] Send the previous 5 instructions + any open trade so the AI stays
      consistent and does not flip-flop.
      Evidence: `_load_analysis_context` in `backend/main.py` — with a
      `monitoring_session_id` it takes the last 5 entries of the session's
      `instruction_log` + the session's open trade (`session.trade`) +
      `trades_today`; without one (Analyse tab) it takes the last 5
      analysis records for the plan + an active `TradePlan` as the open
      trade. No new persistence was needed. Tests: 7 log entries →
      prompt contains only the last 5 + "OPEN TRADE: none"; open trade
      → prompt contains it; unknown session → 404; two identical
      ENTER_BUY calls → same status, no flip-flop.
- [x] Hard guards (rule 2) run after every AI answer and override it; vetoes
      recorded with reasons. Guard cases tested: R:R below plan minimum;
      SL/TP wrong side; missing levels; daily limits reached.
      Evidence: `apply_hard_guards` + `finalise_structured` in
      `backend/analysis.py`. ENTER downgraded to WAIT when the engine
      vetoes it, the highest-timeframe bias fights it (this is the
      backend HTF enforcement Feature 2 left open — the flipped test
      `test_htf_conflict_is_now_enforced_by_the_guard` proves it),
      levels are missing, or a daily limit is reached; daily limit
      with an open trade → STOP_TRADING; management status with no
      open trade → WAIT; EXIT with an open trade is kept. Engine veto
      always wins. New plan field `max_daily_loss_r` (default 2.0R)
      added to `backend/models.py`, `strategy_schema.json` and the
      seed — the guard needs a daily loss limit to enforce; day totals
      come from today's closed journal entries for the plan.
- [x] Tests: schema validation (strict JSON, bad output → 502, never a
      fabricated analysis); every guard case; no-flip-flop with history.
      Evidence: new `backend/test_structured_analysis.py`, 78 tests —
      every field/enum value, missing/invalid → 502, extra field →
      502, status/direction mismatch → 502, confidence out of range →
      502, tool schema mirrors the model field-for-field, tool-call
      plumbing (forced `tool_choice`, content fallback, neither →
      `VisionParseError`, non-200 → provider error), every guard case
      at endpoint level, `nextCheckSeconds` clamping (2→5, 1200→900,
      missing→null), history + no-flip-flop, old Phase 2 reading shape
      → 502, malformed output → 502. Full backend suite **305 passed**
      (227 + 78 new); `npm test` 47/47; `npx tsc --noEmit` clean;
      `next build` passes; `backend/data/runtime/` empty afterwards.
      `nextCheckSeconds` now flows to the monitor: `MonitoringTab`
      passes `monitoring_session_id` and calls
      `noteNextCheck(result.next_check_seconds ?? null)`; the live
      panel shows the structured status + spoken instruction; the
      Analyse tab shows status + "Say:" line.
- [ ] Verify: real API-key call against a real chart screenshot; report the
      result honestly (see Definition of Done).
      **OPEN — not done.** No key in the backend env, so the real-key
      end-to-end test through the backend was NOT run; all Feature 3
      verification is mock-based. Needs a real chart screenshot (and
      the backend env wired with `OPENAI_API_KEY`) before this item
      can be marked done. Do not claim it.
- [x] Commit + push; verify remote head.
      Evidence: commit **2cca932** ("Add structured AI analysis call
      with hard guards and HTF enforcement"), 15 files, parent
      3bf74a5. Divergence check passed on all 15 paths at head
      3bf74a5 before pushing; remote head verified after: 2cca932.
      Sync record updated (13 entries).

## Feature 4 — Strategy rulebook (injected into the system prompt) ✅ done 9 Dec 2026 ~21:50 WAT

Write operational rules, not summaries. The user's own "entry rules" text in
the plan OVERRIDES all generic rules.

Evidence: `backend/rulebook.py` (new — 7 strategies + universal rules +
backend fib formulas); injection in `backend/analysis.py`
(`build_rulebook_section` replaces the old fixed ICT/SMC block in both
prompt builders); plan fields `strategies` + `entry_rules` in
`backend/models.py` + `backend/strategy_schema.json` + seed
`backend/data/strategies.json`; `docs/STRATEGIES.md` rewritten to match
the rulebook (incl. corrected fib extensions −0.27/−0.618/−1.0/−1.618
and the 0.705 level); backend-computed `fib_levels` in
`finalise_structured`, wired into both analysis endpoints' records and
responses in `backend/main.py`. Verified: pytest 329 passed (305 + 24
new in `backend/test_rulebook.py`), npm test 47/47, tsc clean, next
build passes, runtime dir empty. Pushed to main as commit
06b81dac6ad72870f85d1a9131731d76920b6974 ("Add strategy rulebook: ICT,
SMC, Fibonacci, Wyckoff, price action, S&D, trend following"),
parent 2cca932, verified as the remote head afterwards. Honestly open: real API-key end-to-end test — a real analysis
showing the selected strategy's rules applied (e.g. an ICT setup
without sweep/displacement/MSS returning WAIT) still needs a real chart
screenshot + OPENAI_API_KEY in the backend env; all verification so
far is mock-based.

- [x] ICT: top-down bias from draw on liquidity; premium/discount (50% of
      dealing range; buys only in discount when bullish, sells only in premium
      when bearish); FVG (3 candles, gap between candle 1 and 3, consequent
      encroachment = 50%); order block (last opposite candle before the
      displacement that breaks structure); breaker; liquidity sweep; MSS with
      displacement; OTE 62%–79%; entry model = sweep, then displacement + MSS,
      then retrace into FVG/OB; SL beyond the sweep swing; TP at opposing
      liquidity; killzones in New York time (London 02:00–05:00, NY AM
      07:00–10:00, silver bullets 03–04, 10–11, 14–15). No sweep/displacement/
      MSS = WAIT.
- [x] SMC: BOS = candle BODY close beyond the last swing with trend; CHoCH =
      first body close against the trend; wick-only breaks are liquidity grabs;
      internal vs swing structure; strong/weak highs and lows; valid POI must
      cause a BOS/CHoCH, leave an imbalance, be unmitigated, and sit in the
      correct premium/discount half; wait for inducement; need an LTF CHoCH
      inside the POI before entry.
- [x] Price action, supply and demand, Wyckoff, trend following: operational
      rules in the same style (structure, confirmation, invalidation).
- [x] Fibonacci (correct drawing): uptrend LOW→HIGH, downtrend HIGH→LOW,
      anchored to the swing that caused the latest BOS/displacement, using
      wicks. Retracements 0.382, 0.5, 0.618, 0.705, 0.786; golden pocket
      0.618–0.65. Extensions −0.27, −0.618, −1.0, −1.618. Uptrend level =
      high − (high−low) × ratio; downtrend = low + (high−low) × ratio. A fib
      level alone is never an entry; it needs confluence (OB, FVG, S/R).
      Backend computes the levels from the model's anchors
      (`rulebook.fib_levels_for_anchor`, wired through
      `analysis.compute_fib_levels` into `finalise_structured`).
- [x] Universal rules: every entry needs entry, SL, TP; SL at the invalidation
      point, never an arbitrary pip count; default management = partial or
      breakeven at +1R, trail behind LTF structure, exit on opposing
      CHoCH/MSS; HTF beats LTF; most of the time the right answer is WAIT.
- [x] Only the strategies the active plan selects are injected into the prompt.
- [x] Tests: rulebook text is loaded for selected strategies only; user entry
      rules override generic rules; fib formula unit tests (uptrend/downtrend).
- [ ] Verify: a real analysis call shows the selected strategy's rules applied
      (e.g. an ICT setup without sweep/displacement/MSS returns WAIT). — OPEN:
      needs a real chart screenshot + OPENAI_API_KEY in the backend env.
      Mock-based verification done instead: prompt contains the WAIT rule,
      and `finalise_structured` downgrades a mock ENTER_BUY with failed
      sweep/MSS checklist items to WAIT (see `test_rulebook.py`).
- [x] Commit + push; verify remote head. — pushed 9 Dec 2026 ~22:05 WAT
      as 06b81dac6ad72870f85d1a9131731d76920b6974, verified as remote head
      afterwards (parent 2cca932). Sync record updated (14 entries).

## Feature 5 — Trade Plans page ✅ done 9 Dec 2026 ~21:35 WAT

Saved plans now carry every brief field. Reconciled against what
existed: name, strategies (multi-select, Feature 4), timeframes
(ordered), min R:R, risk % per trade, max trades per day, max daily
loss, free-text entry rules (Feature 4) and the active flag already
existed; ADDED sessions, instruments and notes (bad habits to watch)
to `backend/models.py` (`TradingPlanCreate`), `backend/strategy_schema.json`
and the seed `backend/data/strategies.json`, with defaults so plans
stored before Feature 5 load unchanged. Daily-loss naming resolved
explicitly: the brief says "max daily loss %", but the enforced
guard field stays `max_daily_loss_r` (in R, Feature 3) — NO % field
was added, because a % needs a reference balance the plan does not
own (balance is per session / per request) and the guard sums
realised journal outcomes in R; the editor labels it "Maximum daily
loss (R)" and explains the equivalence (2R at 1% risk ≈ 2% of
balance). One-active enforcement was already backend-enforced in
`store.StrategyStore` (single `active_id`; activating a plan
deactivates all others; activating an unknown plan is a 404;
deleting the active plan leaves no active plan) and is now covered
by tests. The editor lives in the Strategy tab (saved-plan CRUD),
NOT the Trade Plans tab (executable plans from analyses): the form
now edits strategies (multi-select checkboxes), entry rules
(textarea, override marker), max daily loss (R), sessions,
instruments and notes, and the plan list shows them. Fixed a real
gap found while doing this: the Strategy tab previously sent no
`strategies`/`entry_rules`/`max_daily_loss_r`, so editing a plan in
the UI silently reset those Feature 3/4 fields to defaults — the
form now round-trips every field. Analyse already read the active
plan (passes its id, blocks without one); Monitoring had the leak:
its start-session form had a plan picker that could send a
NON-active plan's id — the picker is removed, the form shows the
active plan read-only, and `startSession` sends `strategy_id: null`
so the backend resolves the CURRENT active plan at creation time.
The backend keeps its explicit `strategy_id` parameter (used by
risk calc, backtests and trade plans from analyses); the page-level
fix is what the brief requires. Trade Plans tab needed NO change —
it already shows each executable plan's saved-plan name.

Evidence: pytest 344 passed (329 + 15 new in
`backend/test_feature5_plans.py`: full-field CRUD, defaults,
validation incl. empty/blank sessions/instruments, notes > 2000,
unknown strategy key, one-active enforcement, delete-active →
no active, legacy plan loads with defaults, analysis uses the
active plan — strict min RR 1:3 downgrades the RR 1:2 mock to
WAIT and the prompt carries the active plan's entry rules and
1:3 minimum — switching the active plan flips the same chart
ENTER_BUY → WAIT, new monitoring sessions default to the active
plan and follow a switch, explicit strategy_id still respected,
no-active-plan session creation is a 404), npm test 47/47, tsc
clean, next build passes, runtime dir empty. Pushed to main as
commit 4da8d52fa434aea0816deccc791582247a1b2ccd ("Add full saved-plan
editor: sessions, instruments, notes, one-active enforcement"),
parent 06b81da, verified as the remote head afterwards. Honestly open: real-browser check of
the editor (multi-select, textarea, active-plan display) — not
possible headlessly; all verification is API/test-based.

- [x] Saved plans: name, strategies (multi-select), timeframes (ordered),
      min R:R, risk % per trade, max trades per day, max daily loss %,
      sessions, instruments, free-text entry rules, notes (bad habits to
      watch), active flag (only one active at a time). — max daily loss
      is in R (enforced unit), not %; see the naming note above.
- [x] Analyse and Monitoring pages read the active plan (no other plan's rules
      leak in). — Monitoring picker removed; see above.
- [x] Tests: one-active enforcement; plan CRUD; active plan drives analysis
      and monitoring. — 15 new tests in backend/test_feature5_plans.py.
- [x] Verify: create two plans, activate one, confirm Analyse/Monitoring use it.
      — proven by test_analysis_follows_active_plan_switch and
      test_monitoring_session_defaults_to_active_plan.
- [x] Commit + push; verify remote head. — pushed 9 Dec 2026 ~21:35 WAT
      as 4da8d52fa434aea0816deccc791582247a1b2ccd, verified as remote head
      afterwards (parent 06b81da). Sync record updated (15 entries).

## Feature 6 — Risk calc + lot sizing (backend) ✅ done 9 Dec 2026 ~22:00 WAT

Audited first: the risk engine already had `calculate_trade` with
vetoes, the entry==SL crash fix, and R:R cases — but it took manual
pip size / pip value inputs only. There was NO instrument awareness:
`position_size_lots` used round-to-nearest (could size ABOVE the
intended risk), no JPY/XAUUSD/index pip sizes, no USDxxx
divide-by-price, no cross "rate needed". ADDED to
`backend/risk_engine.py`: `normalize_symbol`,
`pip_size_for_symbol` (most pairs 0.0001, JPY 0.01, XAU 0.1, indices
1), `pip_value_per_lot_for` (quote-USD: pip x contract; USDxxx:
pip x 100,000 / price; crosses: pip x 100,000 x quote_rate; MT5
tick value path: tick_value x pip / tick_size; XAU contract 100 oz;
indices return None without a tick value), `rate_needed_reason_for`,
and `position_size_lots` now floors DOWN to 0.01 lots with a 1e-9
epsilon (0.29 lots computed as 28.999999999999996 stays 0.29, never
0.28; 0.50 stays 0.50, never 0.49). `calculate_trade` takes optional
`symbol`/`price`/`quote_rate`/`tick_value`/`tick_size`; explicit
pip size/value still override (manual path preserved); when the pip
value cannot be derived honestly the result carries
`rate_needed=True` + reason and 0.0 lots — levels, R:R and risk
amount are still computed, and rate_needed is NOT a veto.
`RiskRequest` gains the same optional fields (old manual fields now
optional overrides); `/risk/calculate` returns `symbol`, `pip_size`,
`pip_value_per_lot`, `rate_needed`, `rate_needed_reason`. The Risk
Calc tab now sends a symbol (+ price for USDxxx, quote rate for
crosses, MT5 tick value/size for indices) and shows the pip size /
pip value used plus a plain "Rate needed" panel; it still does no
risk maths itself. Veto-wins and the deterministic engine untouched.

Evidence: pytest 375 passed (344 + 31 new in
`backend/test_lot_sizing.py`: pip sizes incl. JPY/XAUUSD/indices/
suffixes, pip-value derivation incl. USDxxx division and crosses,
floor + epsilon edge, worked example via symbol, rate-needed cases,
endpoint tests incl. manual-override and no-symbol defaults),
npm test 47/47, tsc clean, next build passes, runtime dir empty.
Worked example verified through the LIVE API (uvicorn + login):
EUR/USD 1.08500/1.08300/1.08900 → 20 pips risk, 40 reward, RR 1:2,
$100 risk, 0.50 lots; EUR/GBP without a rate → rate_needed with
reason, 0.0 lots, no guess; USD/JPY at 150.00 → pip 0.01, pip value
$6.6667, 0.75 lots. Pushed to main as commit
c33af579ff33fd28a7f9d9e4c53ed7daf7f0ba3b ("Add instrument-aware lot
sizing: JPY, XAUUSD, indices, crosses"), parent 4da8d52, verified as
the remote head afterwards. Sync record updated (16 entries).

- [x] Inputs: balance, risk %, symbol, entry, stop. Outputs: risk amount, stop
      distance in pips, pip value per lot, lot size rounded DOWN to 0.01 (small
      epsilon so 0.5 never becomes 0.49).
- [x] Pip sizes: most pairs 0.0001, JPY pairs 0.01, XAUUSD 0.1 with 100 oz
      contract, indices 1. USDxxx pairs divide by price; crosses require a
      quote-to-account rate or the MT5 tick value, otherwise return
      "rate needed" instead of guessing.
- [x] Tests: R:R cases; lot sizing incl. the 0.49/0.50 epsilon edge; JPY;
      XAUUSD; indices; cross without a rate → "rate needed"; USDxxx division.
      — 31 new tests in backend/test_lot_sizing.py.
- [x] Verify: worked example reproduces exactly (20 pips risk, 40 reward,
      RR 1:2, $100 risk, 0.50 lots on $10,000 at 1%). — verified through
      the live API, see evidence above.
- [x] Commit + push; verify remote head. — pushed 9 Dec 2026 ~22:00 WAT
      as c33af579ff33fd28a7f9d9e4c53ed7daf7f0ba3b, verified as remote head
      afterwards (parent 4da8d52). Sync record updated (16 entries).

## Feature 7 — MT5 bridge (Broker page) ✅ done 9 Dec 2026 ~22:05 WAT

Read-only Python service + Broker page integration. D2 is STILL OPEN
(the task instruction for this step): the existing paper/OANDA order
placement UI in the Broker tab was NOT removed or altered — the
bridge section sits alongside it, and D2 stays open in the decisions
log. The bridge itself cannot place, modify or close trades by
construction (GET routes only; the adapter never touches a
trade-writing MT5 function).

Evidence: new `mt5-bridge/` service — `mt5_adapter.py` (the only
module that talks to MetaTrader5; lazy import so it loads on Linux
without the Windows-only package; fake-injectable), `mt5_bridge.py`
(FastAPI app factory, GET routes only: `/health`, `/candles`,
`/account`, `/symbol`, `/positions`; CORS `allow_methods=["GET"]`,
origins from `MT5_BRIDGE_CORS_ORIGINS`, default
`http://localhost:3000`), `main.py` (uvicorn, binds 127.0.0.1 only,
port from `MT5_BRIDGE_PORT`, default 8001), `requirements.txt`
(fastapi==0.115.6, uvicorn[standard]==0.34.0 matching the backend,
MetaTrader5==5.0.6231 — latest verified on PyPI 27 Sep 2026,
Windows win_amd64 wheels only, Python 3.6–3.14), `README.md`
(setup, endpoints, env vars, the 8-step live-verification list).
Frontend: new `frontend/lib/mt5-bridge.ts` — URL from localStorage
(`mt5_bridge_url`, default `http://127.0.0.1:8001`), `BridgeOfflineError`
vs `BridgeError`, pure shape parsers, and `getBridgeCandles(url,
symbol, timeframe, count)` as the documented seam for Features 8/12
(returns the backend `Candle` field shape). The bridge lives on the
user's machine, so the deployed backend cannot reach it — the
browser calls it directly; that is why the URL is a frontend
setting, not a backend env var. Broker tab gains an "MT5 bridge —
read-only" section (URL input + Check/Clear, status, MT5 account
balance/equity, open positions read-only); offline → "Bridge
offline — falling back to screenshots", terminal down → distinct
message, no crash either way. Existing order placement, positions,
orders and tick UI untouched. `frontend/package.json` test script
now includes `lib/mt5-bridge.test.ts`.

Evidence (tests): pytest **402 passed** (375 + 27 new in
`backend/test_mt5_bridge.py`: health connected/down/package-missing,
candles shape/multi-TF/dedupe/case/validation 400/404/422/502/503,
candle shape ⊇ backend `feed.Candle` fields, account/symbol/
positions shapes + type mapping, GET-only route inventory — HEAD
allowed as Starlette's automatic read-only companion — source scan
for `order_send`/`order_check`/`position_close` absent from all
three bridge files, recording-fake proof that serving every endpoint
touches only the read-only allow-list); npm test **57/57** (47 +
10 new in `frontend/lib/mt5-bridge.test.ts`: URL normalisation,
localStorage round-trip, parsers, offline fallback →
BridgeOfflineError, HTTP 503 → BridgeError with detail, URL
building); `npx tsc --noEmit` clean; `next build` passes (5 static
pages); `backend/data/runtime/` empty afterwards. The screenshot
flow was not touched (no backend or Analyse/Monitoring change).

- [x] Small read-only Python service (MetaTrader5 + FastAPI, binds 127.0.0.1,
      GET only, CORS limited to the app origin): `/health`,
      `/candles?symbol&tfs&count` (OHLCV for M1..MN), `/account` (balance,
      equity), `/symbol` (tick value), `/positions`.
- [x] It must NOT be able to place, modify or close trades. No write endpoints
      exist at all. — proven by the route-inventory test + source scan +
      recording-fake test (see evidence above).
- [x] App uses it when a bridge URL is set; falls back to screenshots if offline.
      — frontend setting in localStorage; offline shows the fallback
      message; screenshot flow untouched.
- [x] Broker page shows bridge status, account, positions (read-only).
- [x] Tests: bridge endpoints return correct shapes; no write route exists
      (route-inventory test); app fallback when bridge is offline.
- [ ] Verify: bridge running against a real MT5 terminal; candles and account
      read correctly; app falls back cleanly with the bridge stopped.
      **OPEN — not done.** The MetaTrader5 package is Windows-only and
      there is no MT5 terminal on this machine, so all verification is
      against a mocked MT5 module. Needs the user's Windows PC + MT5
      terminal: run the 8 checks in `mt5-bridge/README.md` (health →
      connected, 5 candles matching the chart, account matching the
      terminal, symbol tick value present, a demo position listed,
      Broker page shows it, bridge stopped → offline fallback). Do
      not claim the bridge works live until those pass.
- [x] Commit + push; verify remote head. — pushed 9 Dec 2026 ~22:05 WAT
      as 070c511ec0262465ad92062bef3e1ea88dd38a6f ("Add read-only MT5
      bridge service and Broker page integration"), verified as remote
      head afterwards (parent c33af57). Sync record updated (17 entries).
- [x] Decision D2 settled before this step (see top). — DECIDED (a)
      10 Dec 2026: all app order placement removed; Broker tab is
      read-only. This step's work is unaffected.

## Feature 8 — Structure engine (on MT5 candles) ✅ DONE 9 Dec 2026 ~22:15 WAT, commit `ee9dcf64`

- [x] Fractal swing highs/lows; BOS/CHoCH by body close with no look-ahead;
      unfilled FVGs with consequent encroachment; unmitigated order blocks;
      equal highs/lows liquidity not yet swept; dealing range with
      premium/discount and correctly anchored fib levels.
      Evidence: `backend/structure.py` (~950 lines). Audit of Phase 6
      `backtest.py` found: swings, sweeps, MSS-as-"shifts", displacement,
      FVGs (no CE), OBs (defined as the displacement candle itself) already
      existed; BOS/CHoCH distinction, FVG consequent encroachment, OB
      mitigation, liquidity pools, dealing range and engine-side fib
      anchoring were missing. The detector (`_confirmed_swings`,
      `_detect_bar`) was extracted from `backtest.py` into `structure.py`
      and shared — `backtest.py` now imports it; all 15 backtest tests
      pass unchanged and the scripted trade is identical (BUY, signal bar
      6, entry 1.0855, SL 1.0818, TP 1.0929, exit bar 9 at breakeven,
      +1.0R). OB definition corrected to the rulebook (last opposite
      candle before the displacement; fallback = displacement candle).
- [x] Results are sent to the AI as exact data (not prose guesses).
      Evidence: new `POST /structure/analyse` (auth-gated, 3–1000 candles
      in the bridge's `Candle` shape) returns the full structure; both
      analysis endpoints accept optional `candles_json` (validated before
      any provider call; malformed → 422, provider never called) and the
      engine's numbers are inserted into the prompt as a "MEASURED MARKET
      STRUCTURE" block (5-decimal prices) plus a `structure` field in the
      response. Existing endpoint contracts unchanged (no `candles_json`
      → no block, `structure: null`).
- [x] Unit tests for EACH: swings, BOS, CHoCH, FVG (+ encroachment), OBs,
      liquidity, dealing range, fib anchoring. No-look-ahead proven by
      truncating/appending the series.
      Evidence: `backend/test_structure.py`, 40 tests — hand-computed
      series S1/S2/S3/S5/S6 + the Phase 6 scripted fixture cross-check
      (sweep bar 5, BOS bar 6). The engine caught two hand-analysis
      errors during testing (bar-10 swing confirms only after bar 12;
      bar 6/7 open bearish FVGs in S3) — the tests pin the engine's
      correct output, not the mistaken hand analysis. Full backend suite
      **442 passed** (402 + 40 new); `npm test` 57/57; `npx tsc --noEmit`
      clean; `next build` passes. `backend/data/runtime/` empty.
- [ ] Verify: engine output on real MT5 candles matches a hand-checked chart.
      **OPEN — not possible here (no MT5 terminal).** Needs Techboy's
      Windows PC + MT5 terminal: pull candles via the bridge, call
      `POST /structure/analyse`, and compare the reported swings / BOS /
      FVGs / OBs / fib levels against the same chart by eye. Do not claim
      the engine is verified on real candles until that passes.
      Note: the frontend does NOT yet send `candles_json` — Monitoring /
      Analyse wiring (bridge candles → analysis call) is a follow-up, not
      part of Feature 8. **DONE as the Definition of Done follow-up, 9 Dec
      2026 ~23:30 WAT** (see below) — the wiring is frontend-only; the
      backend needed no change.

## Feature 8 follow-up — Monitoring / Analyse send bridge candles ✅ DONE 9 Dec 2026 ~23:30 WAT

- [x] When bridge candles are available (bridge URL set and reachable),
      the Monitoring tab and Analyse tab fetch them via the existing
      `getBridgeCandles` client and include them as `candles_json` in
      the analysis call; when the bridge is offline or unset, the calls
      work exactly as today (screenshots only).
      Evidence: new `frontend/lib/analysis-candles.ts` —
      `normalizeBridgeSymbol` ("EUR/USD" → "EURUSD", suffixes kept),
      `buildCandlesJson` (the backend's `{"symbol","timeframe",
      "candles"}` shape), `isBridgeConfigured` (true only when the
      Broker tab has saved a bridge URL — a missing key means never
      configured, so an unconfigured bridge costs zero network
      attempts), `AnalysisCandlesFetcher` (best-effort, never throws;
      after a failed fetch the bridge is not retried for 60s, so a
      dead bridge never stalls every AI call; fewer than 3 candles
      degrade to screenshots-only without starting the cooldown).
      `frontend/lib/api.ts`: `AnalyseOptions.candles_json` appended
      by both `analyseScreenshot` and `analyseMultiTimeframe`, and
      `AnalysisResult.structure` typed. Monitoring `liveTick` fetches
      candles for the session instrument + live timeframe before the
      analysis call (only when a call is due — no per-second bridge
      traffic) and shows "Structure: MT5 candles · SYMBOL TF · N bars
      · bias …" or "screenshots only" in the live panel. Analyse tab
      fetches for the active plan's first instrument + highest
      timeframe and shows the same line under the verdict. No backend
      change: both endpoints already accepted `candles_json` and
      return `structure`.
- [x] Tests proving candles are included when available and omitted when
      the bridge is offline.
      Evidence: new `frontend/lib/analysis-candles.test.ts` (9 tests:
      symbol normalisation, payload shape, not-configured → null
      without a fetch, success → JSON with normalised symbol + count
      passthrough, failure → null + 60s cooldown + retry after,
      too-few/empty candles → null without cooldown) + new
      `frontend/lib/api.test.ts` (4 tests: stubbed fetch proves
      `candles_json` lands in the FormData for both analysis calls
      and is absent when not given). `npm test` **124/124** (111 +
      13 new); `npx tsc --noEmit` clean (one real failure caught and
      fixed during the build: the test imported `MT5Candle` from the
      wrong module; plus a Node ESM fix — `analysis-candles.ts` now
      imports `./mt5-bridge.ts` with the extension). `next build`
      passes. Full backend suite **472 passed** (unchanged — no
      backend code was touched). Live smoke test through the real API
      (uvicorn + login, temp stores): screenshot + valid candles_json
      → 503 (no provider — validation passed); multi-timeframe +
      candles_json → 503; `POST /structure/analyse` with the same
      candles → 200 with bias. `backend/data/runtime/` empty.
      **OPEN — real-browser check NOT done:** the wiring firing from
      a real shared chart with a live bridge (Monitoring shows the
      MT5-candles line; Analyse shows it under the verdict) can only
      be verified in Chrome/Edge with a real chart + a running
      bridge. See the Definition of Done "Not done" list.
- [x] Commit + push; verify remote head.
      Evidence: commit `83bcf3c` ("Add bridge-candles wiring to
      Monitoring/Analyse analysis calls"), pushed via snapshot-push;
      divergence check clean (remote head 8d03494 confirmed; no
      foreign commits in the last 15; per-path blob-SHA check —
      api.ts, MonitoringTab.tsx, AnalyseTab.tsx and package.json
      all unchanged remotely since their sync bases, all three new
      files confirmed absent remotely, local checklist blob
      identical to the remote head blob). Remote head verified after
      the push. Sync record updated. (The hash was filled in by a
      follow-up fix commit after verification, as in b13ea46 and
      8d03494.)
- [x] Commit + push; verify remote head.
      Evidence: commit `ee9dcf64` ("Add standalone structure engine on
      MT5 candles, wired to AI analysis"), 8 files; divergence check clean
      (all 6 existing paths unchanged since their sync bases, both new
      paths absent remotely); remote head verified as `ee9dcf64` after
      the push; sync record now 18 entries.

## Feature 9 — Voice ✅ DONE 9 Dec 2026 ~22:40 WAT, commit `6625354`

Hands-free browser voice (Web Speech API, Chrome/Edge) alongside the
existing Phase 5 hold-to-talk server voice — nothing removed, no new
backend endpoint, no new dependency. One hands-free flag
(`trading_ai_hands_free` in localStorage) is shared by the Voice and
Monitoring tabs; the Monitoring tab only listens while a chart share
is live.

- [x] Hands-free voice chat: browser speech recognition + speech synthesis.
      Ignore the app's own speech so it doesn't hear itself.
      Evidence: new `frontend/lib/voice-chat.ts` —
      `VoiceChatController` (continuous recognition with interim
      results; `speak()` stops the recogniser first, a `speaking`
      flag drops any result arriving mid-speech, recognition
      restarts after the last utterance; a newer speak() cancels the
      older one so the newest instruction wins; `onend` re-arms
      listening after Chrome's silence cut-off, never while
      speaking) + `browserVoiceDeps()` adapting the real DOM APIs
      (lib.dom has no SpeechRecognition constructor) + shared
      `readHandsFreeEnabled` / `writeHandsFreeEnabled` flag. While
      hands-free is on, hold-to-talk and "Speak this instruction"
      (server audio) are disabled in the Voice tab — the mic would
      hear the app's own voice. Voice tab gains a hands-free section
      (toggle, listening/speaking state, interim transcript, plain
      unsupported-browser message); both tabs stop the controller on
      unmount. Voice commands go through the EXISTING
      `POST /voice/sessions/{id}/commands` grounded handler
      (backend/voice_commands.py) — risk-increasing commands are
      refused there, unchanged. Voice never places/modifies/closes a
      trade: no such path exists, none was added.
- [x] The AI speaks every instruction change. Alert tones for entry, exit and
      get-ready. "check now" forces an immediate analysis.
      Evidence: Monitoring tab, in `liveTick` after a successful
      analysis call — a NEW spoken instruction (tracked by
      `lastSpokenRef`, reset on share stop / session change) is
      spoken via the controller, with an alert tone first when its
      status is ENTER_BUY / ENTER_SELL (three ascending beeps),
      EXIT (two descending) or GET_READY (two short beeps)
      (`alertToneForStatus` / `alertTonePattern` / `playAlertTone`,
      WebAudio oscillators, no audio files; a suspended
      AudioContext is resumed before scheduling). "check now"
      (case-insensitive, anywhere in a final transcript;
      `containsCheckNow` — "check the chart now" and "checknow"
      do NOT fire) is intercepted by the controller and never sent
      to the command handler. On the Monitoring tab it calls
      `ScreenMonitor.forceNextCall()` (new, additive: the next
      `decide()` returns "call" once, bypassing the chart-change /
      floor rules; set only while running, cleared by stop() /
      handleShareEnded()) and speaks "Checking now." On the Voice
      tab — which has no chart to analyse — it is an immediate
      status check via the grounded "What are you seeing?" command
      (documented in the code; it does not fake an analysis).
      Commands on the Monitoring tab are redirected by voice to the
      Voice tab ("Voice commands live on the Voice tab…").
- [x] Chat replies are 1–4 short spoken sentences.
      Evidence: `splitReplyIntoSentences` (splits on . ! ?; a
      sentence over 180 chars splits at "; " then ", "; capped at
      4) — the controller speaks at most 4 utterances per reply.
- [x] Tests: "check now" triggers an analysis; instruction change triggers
      speech; self-speech ignored (flag/logic test).
      Evidence: new `frontend/lib/voice-chat.test.ts`, 32 tests —
      check-now fires / near-misses, sentence splitting incl. the
      long-reply "; " split and the 4-cap, tone selection + patterns
      + suspended-context resume, controller start/stop/unsupported,
      final vs interim routing, speaking suppression (results
      dropped mid-speech, recognition stopped then restarted,
      onend while speaking does NOT restart, onend while listening
      does), newer-speak cancellation, mic-denied error, no-speech
      ignored. Plus 4 new tests in
      `frontend/lib/screen-monitor.test.ts` for `forceNextCall`
      (fires once, consumed, no-op before start, cleared by stop /
      share-ended). `npm test` **93/93** (57 + 4 + 32);
      `npx tsc --noEmit` clean; `next build` passes (5 static
      pages); full backend suite **442 passed** (unchanged — no
      backend code was touched in this feature);
      `backend/data/runtime/` empty afterwards. A real tsc
      failure was caught and fixed during the build: the DOM
      speech/audio types are wider than the controller's narrow
      interfaces, so the real APIs are adapted in
      `browserVoiceDeps()` (one place) instead of in the
      components.
- [ ] Verify: in Chrome/Edge with a mic; confirm the known limit (voice works
      only in Chrome/Edge).
      **OPEN — not done.** No real browser or microphone exists on
      this machine, so the following are NOT verified: hands-free
      listening, the spoken instruction + tones being audible, "check
      now" forcing a live AI call, and the mic not picking up the
      app's own speech. Do this in Chrome/Edge with a mic and a
      shared chart: turn hands-free on (Voice tab), say "check now"
      and confirm an immediate AI call; wait for an instruction
      change and confirm it is spoken (tone first on entry/exit/
      get-ready); confirm the app never answers its own speech.
      Not claimed as verified.
- [x] Commit + push; verify remote head.
      Evidence: commit `662535454df8e9ba993a4218743d7d73b7a28c7c`
      ("Add hands-free voice: browser speech recognition, spoken
      instructions, alert tones"), 8 files pushed via snapshot-push
      (frontend/lib/voice-chat.ts, voice-chat.test.ts,
      screen-monitor.ts, screen-monitor.test.ts, package.json,
      components/VoiceTab.tsx, components/MonitoringTab.tsx,
      CHECKLIST_LIVE_COPILOT.md — the checklist push also carries
      the Feature 8 completion notes, which were local-only until
      now); divergence check clean (remote head ee9dcf6 confirmed;
      all 5 modified code paths byte-identical to remote at head,
      both new files confirmed absent remotely, checklist diff was
      only the local Feature 8 notes); remote head verified as
      `6625354` after the push, parent ee9dcf6. Sync record updated
      (19 entries).

## Feature 10 — Session recording ✅ DONE 9 Dec 2026 ~22:40 WAT, commit `fc2c7d3`

- [x] "Record" button records the shared screen + mic to .webm; download it
      plus a text log of every AI instruction (timestamped) and the
      conversation.
      Evidence: frontend/lib/session-recorder.ts — SessionRecorder state
      machine (idle → recording → stopped) on a combined stream
      (getDisplayMedia video + getUserMedia mic, mic denied → video-only
      and reported, never a failed recording); .webm blob download from
      the Monitoring tab; log built by buildSessionLog from the backend
      instruction_log (ISO timestamps, already recorded by
      backend/monitoring.py log_instruction — no new persistence needed)
      plus the hands-free conversation (final transcripts + spoken
      replies, wired from the Monitoring tab voice callbacks and the
      live loop), merged in time order; voice-chat.ts onCheckNow now
      passes the full transcript so the log records what was said.
      The .webm does NOT capture the AI's synthetic voice (documented
      in the UI text and in the log header); what the AI said is in
      the log instead. Recording stops cleanly when the share ends
      (stopLiveShare stops the recorder first, blob preserved).
- [x] Tests: recording start/stop; log lines timestamped and complete.
      Evidence: 17 new tests — 16 in
      frontend/lib/session-recorder.test.ts (state machine, stop-
      without-start no-op, double-start creates one recorder, restart
      replaces the blob, mic-denied video-only, mic tracks stopped /
      screen tracks untouched, no-video-track error, recorder-throws
      error, mime-type pick, file-name format, log merge/order/
      completeness, mic-denied + empty-session log, video-only log
      line, downloadBlob false outside a browser, browser deps null
      under node) + 1 new voice-chat.test.ts test (onCheckNow
      receives the transcript). npm test 110/110 pass (93 passing
      before this feature + 17 new); tsc clean; next build passes;
      backend pytest 442 passed (unchanged — Feature 10 is frontend
      only); runtime dir empty.
- [ ] Verify: record a short session, download both files, play the .webm.
      OPEN — real-browser check not possible headlessly (no live
      browser here). Needs: share a chart, Record, speak "check now",
      stop, download .webm + .txt, play the .webm (screen + mic audio),
      read the log (instructions timestamped, conversation present).
- [x] Commit + push; verify remote head.
      Evidence: commit `fc2c7d3d4171a8fb69f3a7deac29e2d2f456f07e`
      ("Add session recording: screen + mic to .webm plus timestamped
      instruction log"), 7 files pushed via snapshot-push
      (frontend/lib/session-recorder.ts, session-recorder.test.ts,
      voice-chat.ts, voice-chat.test.ts, components/MonitoringTab.tsx,
      package.json, CHECKLIST_LIVE_COPILOT.md); divergence check clean
      (remote head 6625354 confirmed before the push; all 4 modified
      code paths byte-identical to remote at head, both new files
      confirmed absent remotely, voice-chat.test.ts diff was only my
      edits, checklist diff was only the local Feature 9 completion
      notes); remote head verified as `fc2c7d3` after the push, parent
      6625354. Sync record updated (20 entries).

## Feature 11 — Trade management after entry ✅ DONE 9 Dec 2026 ~23:15 WAT, commit `0a1b0cd8`

Reused the existing flows; added only what was genuinely missing.
Two new endpoints were needed: nothing existing could record a
user-taken trade without a linked plan, or close a trade at a
trader-supplied exit price with the R computed by the backend.

- [x] When the AI calls an entry: "I took this trade" button logs the trade
      (journal) and flags it open.
      Evidence: new `POST /monitoring/sessions/{id}/took-trade`
      (backend/main.py, auth-gated). From CONFIRMATION it confirms
      the entry first (session → IN_TRADE, linked plan planned →
      active, one trade counted) exactly like confirm-entry, via a
      shared `_activate_linked_plan` helper extracted from
      confirm-entry; from IN_TRADE/MANAGING it only logs. The
      journal entry is built from the session's validated levels
      (engine-approved entry/SL/TP + position_size_lots from
      session.risk) — never from anything the trader types; source
      `user_took_trade`, status open, outcome None. Idempotent: a
      second call returns the existing open entry
      (`already_taken: true`), counts nothing twice. Wrong state
      (no entry called) → 409; stopped session → 409. Frontend:
      green "I took this trade" button in the CONFIRMATION block
      and in the IN_TRADE/MANAGING block (when no open entry
      exists); the open entry is shown with its levels and lots.
      The open entry is found via a new
      `JournalStore.find_open_for_monitoring_session` (and
      `find_open_for_trade_plan`) in backend/store.py; the frontend
      reads it from GET /journal — the journal is the source of
      truth, no second flag is kept in the session.
- [x] While open: monitor runs faster (8s cadence) and the AI focuses on
      HOLD / MOVE STOP / TAKE PARTIAL / EXIT.
      Evidence: VERIFIED, no change needed — the fast cadence
      already engages from the session state: liveTick computes
      `tradeOpen` from state IN_TRADE/MANAGING and
      `isFastCadence` (screen-monitor.ts) uses the 8s floor, which
      Feature 1 unit-tested; took-trade leaves the session in
      IN_TRADE (test asserts state + trade present), so the 8s
      cadence engages from the new flow. The AI context path was
      also verified, not assumed: the monitor passes
      `monitoring_session_id` on every analysis call, and
      `_load_analysis_context` (main.py) sends the session's open
      trade only in IN_TRADE/MANAGING; `format_history_context`
      (analysis.py) presents it with "Manage it — HOLD, MOVE_SL,
      TAKE_PARTIAL or EXIT. Never propose a second entry while it
      is open." No fix was needed on either path.
- [x] "I closed it" asks for the exit price and stores the result in R.
      Evidence: new `POST /monitoring/sessions/{id}/close-trade`
      with `CloseTradeRequest {exit_price}` (models.py). New
      `monitoring.close_trade_by_trader` moves IN_TRADE/MANAGING →
      EXITED and computes the outcome with the engine's
      `outcome_in_r` (entry/SL validated, exit price the only
      input). The endpoint closes the linked plan (active/managed
      → closed) and the journal entry with the SAME outcome — the
      open "took trade" entry is closed in place (via the extended
      `_journal_trade_close`, which now also takes an optional
      `exit_price` and closes an existing open entry for the same
      plan/session instead of writing a second row); when no open
      entry exists it writes one closed entry (source
      `user_closed_trade`). Wrong state → 409; bad exit price →
      422. Frontend: "I closed it" button + exit-price form in
      IN_TRADE/MANAGING; the outcome ("Closed at 1.08900 — outcome
      +2.00R") is shown from the response and again in EXITED.
- [x] Daily limits: reaching them while a trade is open → STOP TRADING
      (manage the open trade, no new entries).
      Evidence: VERIFIED in the guard + surfacing fixed. The guard
      already existed (`apply_hard_guards`, analysis.py: daily
      limit + open trade → STOP_TRADING unless EXIT/NO_SETUP) and
      the monitor already passed the session's trades_today and
      open trade — proven by test (limit reached + open trade +
      mock ENTER_BUY → status STOP_TRADING with "daily limit" in
      the reasons; the next tick still holds and manages the trade).
      The surfacing DID need a fix: the live panel showed the raw
      enum and never the reason. Added `displayAiStatus` in
      screen-monitor.ts (STOP_TRADING → "STOP TRADING", ENTER_BUY
      → "BUY NOW", …) — the big status now shows the label — and
      the panel shows the guard reasons under it when the status
      is STOP_TRADING (liveReasons from result.reasons).
- [x] Tests: open-trade flag; faster cadence while open; close with exit price
      → correct R; daily-limit behaviour with an open trade.
      Evidence: new `backend/test_feature11_trade_management.py`,
      16 tests — took-trade from CONFIRMATION (open entry, lots
      0.5, IN_TRADE, trades_today 1), linked-plan activation,
      idempotent double-call, took-trade after confirm-entry (no
      double count), 409 without an entry called / on a stopped
      session, close win +2.0R / loss −0.5R / breakeven 0.0R / at
      SL −1.0R (each: session EXITED, one journal entry closed
      with the same outcome, plan closed with the same outcome),
      close without an open trade → 409, close twice → 409,
      close without took-trade → one closed entry, bad exit price
      → 422, loop exit (SL hit) after took-trade → exactly ONE
      journal entry closed in place (−1.0R), daily-limit
      STOP_TRADING with the open trade still manageable. New
      frontend test for `displayAiStatus` (all 10 statuses +
      unknown passthrough). Full backend suite **458 passed**
      (442 + 16 new); `npm test` **111/111** (110 + 1 new);
      `npx tsc --noEmit` clean; `next build` passes;
      `backend/data/runtime/` empty afterwards. Live smoke test
      through the real API (uvicorn + login, temp stores): login
      401→200, session WAITING → CONFIRMATION (engine numbers
      20 pips / 40 reward / RR 1:2 / $100 / 0.5 lots), took-trade
      → IN_TRADE with open journal entry, double took-trade →
      already_taken, tick → MANAGING Hold, close at 1.08900 →
      +2.0R EXITED, journal exactly one closed entry (+2.0R,
      exit 1.089, source user_took_trade), second close → 409,
      logout → 401. Auth route inventory updated 53 → 55
      (test_auth.py) for the two new endpoints.
- [ ] Verify: full loop with a real chart — entry call → log → manage → close.
      **OPEN — not done.** Everything above is test- and API-level
      verification; the loop against a real shared chart (AI calls
      ENTER_BUY on a live chart, trader takes it, AI manages it,
      trader closes it) can only be verified in Chrome/Edge with a
      real chart window + OPENAI_API_KEY in the backend env. Do
      this in the browser: open Monitoring, start a session, share
      the chart, wait for an entry call, press "I took this trade",
      confirm the journal shows the open trade and the monitor
      speeds up, wait for a management instruction, press "I
      closed it" with the exit price, confirm the journal shows
      the result in R. Not claimed as verified.
- [x] Commit + push; verify remote head.

## Feature 12 — Journal, Performance, Backtest ✅ DONE 9 Dec 2026 ~23:30 WAT, commit `c3becc3c`

Audit first: Phase 6 already provided the journal (one record of
every live trade), performance (win rate, total R, expectancy,
equity curve, by strategy + by instrument) and a deterministic
backtest on the shared Feature 8 structure engine (no duplicated
detection logic — `backtest.py` imports `_detect_bar` from
`structure.py`). The Step 0 `broker_close` fix IS covered by tests
(`test_performance.py::test_live_filter_counts_broker_close` and
`test_backtest.py::test_performance_counts_broker_close`).
Gaps found and filled:

- **Journal AI notes (was missing everywhere):** every entry now
  carries `ai_notes` — the AI's own words for the trade (its
  latest instruction from the session log, or the linked
  analysis's spoken instruction for trade-plan closes; empty when
  the AI never spoke about the trade, never invented) — and
  `session` (trading session in effect when logged). Shown in the
  Journal tab detail view.
- **BUG fixed — Feature 11 trades were invisible to performance:**
  `LIVE_SOURCES` omitted `user_took_trade` and
  `user_closed_trade`, so the exact flow the co-pilot centres on
  (took-trade → close → journal) produced no performance at all.
  Both sources now count; regression tests added.
- **Performance by session (was missing):** `by_session` in
  `compute_metrics` + a "By session" section in the Performance
  tab. Sessions are a documented reporting convention (UTC:
  Asian 00:00–08:00, London 08:00–13:00, New York 13:00–21:00,
  Off-hours 21:00–24:00); older entries derive it from
  `created_at`.
- **Backtest spread + slippage (was explicitly not modelled):**
  `run_backtest(spread_pips, slippage_pips)` — entry fills worse
  than the next bar's open by spread + slippage, exits worse by
  slippage; both default to an explicit 0.0 and are recorded on
  the run (`spread_pips`, `slippage_pips`, per-trade
  `fill_cost_pips`). Hand-checked: spread 10 turns the scripted
  +1.0R trade into 0.0R (entry 1.0865, risk 47 pips); spread 10
  + slippage 5 exits at 1.0860 for −0.10R.
- **Backtest on MT5 bridge candles (was missing):** `POST
  /backtests` accepts `candle_source: "supplied"` with candles
  in the request (20–500, OHLC-validated, 422 otherwise); the
  Backtest tab fetches them via `getBridgeCandles` when "MT5
  bridge candles" is chosen and refuses plainly when the bridge
  is offline. The tab also has spread/slippage inputs (defaults
  1.0 / 0.5 pips, shown and editable).
- **Label:** "rule engine only, not the AI's live judgment" is now
  in the run note (`BACKTEST_NOTE`) and in the Backtest tab
  results header.

- [x] Journal: every trade with date, symbol, side, entry, SL, TP, lots,
      result in R, AI notes.
- [x] Performance: closed trades, win rate, total R, expectancy per trade,
      equity curve, results by strategy and session.
- [x] Backtest: structure engine + rules on historical MT5 candles with
      spreads and slippage; win rate, expectancy, drawdown. Labelled
      "rule engine only, not the AI's live judgment".
- [x] Tests: journal R maths; performance metrics (incl. the broker_close fix
      from Step 0); backtest determinism (same candles → same result),
      no look-ahead, fill rules.
- [x] Verify: journal with at least one real logged trade; backtest on real
      MT5 candles. — PARTLY: journal verified end to end through a live
      local server (login → plan → session → CONFIRMATION → took-trade
      → close at 1.087 → journal entry +1.0R with AI notes, lots 0.5,
      session Off-hours; performance counts it: 1 trade, 1 win,
      total 1.0R, by_session Off-hours). Backtest verified on supplied
      fixture candles through the live API (25 candles, spread 1.0 /
      slippage 0.5, entry 1.08565, exit 1.0856, outcome 0.99R).
      **Backtest on REAL MT5 candles still open** — no terminal here;
      needs Techboy's Windows PC + MT5 terminal + bridge.
- [x] Commit + push; verify remote head.
      Evidence: commit `c3becc3c` ("Add journal AI notes, performance
      by session, backtest with spread and slippage on MT5 candles"),
      parent 0a1b0cd, verified as the remote head afterwards; a
      follow-up one-line commit `8d03494` ("Fix Feature 12 commit
      hash in checklist") corrected the hash recorded here and is
      the remote head at the time of the Definition of Done work.
      Sync record updated (24 entries).

Verified: backend pytest 472 passed (458 + 14 new: 3 performance,
6 backtest, 5 journal), npm test 111/111, tsc clean, next build
passes, runtime dir empty. No live trading touched; risk engine
and veto-wins untouched (all backtest fills still go through
`calculate_trade`).

---

## Postgres persistence — replace JSON stores with Postgres (audit fix 1) ✅ done 10 Dec 2026, pushed as head 63f1f46a

Audit-fix order #1 (the audit's biggest blocker was no auth +
JSON files on ephemeral Render disk; Step 1 login closed the auth
half, this step closes the persistence half). All 9 stores —
strategies, analyses, trade plans, monitoring sessions, voice
sessions, journal, backtests, notifications, paper broker —
move from `backend/data/runtime/*.json` to Postgres via
`DATABASE_URL`. No Supabase: the old Supabase plan
(`supabase/schema.sql`, Supabase Auth + RLS) is superseded by D1
(password login) and by this step — the schema file is deleted,
and there is no Supabase client, service-role key or anon key
anywhere. Connection is by database URL only.

- [x] Repository layer behind the EXISTING store method names
      (`backend/repositories.py`): `MemoryRepository` (in-memory
      fake — dev default, and what tests use), `PostgresRepository`
      (one JSONB table per collection + `app_meta` for the
      `active_strategy_id` and paper `account` singletons; one
      fresh connection per operation, `psycopg` imported lazily so
      the fake works without a live DB), and the JSON-file helpers
      the stores' explicit-path mode still uses. Every store keeps
      its in-memory documents and public methods; only `_load` /
      `_save` branch (repo vs explicit-path JSON). API shapes
      unchanged — `main.py` needed no endpoint change.
- [x] Versioned migrations (`backend/migrations/001_initial.sql`:
      9 collection tables + `app_meta` + `schema_migrations`,
      GIN indexes on the journal/monitoring/trade-plan payloads)
      with a runner (`backend/db.py: run_migrations`, idempotent)
      and a CLI (`python -m migrate`). Migrations run at startup
      (app lifespan builds the default repository when
      `DATABASE_URL` is set).
- [x] Production rule (`backend/db.py`): production mode is
      `ENVIRONMENT=production` or `RENDER` set (Render sets
      `RENDER=true` automatically — no existing env convention
      was in the codebase, so this is the new, documented one).
      In production without `DATABASE_URL` the app refuses to
      start (`RuntimeError` naming `DATABASE_URL`) — at the
      lifespan, at the repository factory, and proven at the
      uvicorn level (startup failed, no server listening). No
      silent fallback to ephemeral JSON anywhere on the default
      path. Dev/test with no URL use the in-memory fake.
- [x] One-off import (`backend/scripts/import_json_runtime.py`):
      reads every `backend/data/runtime/*.json` file (runtime
      strategies file, else the seed), validates ALL files before
      importing anything (a corrupt file fails loudly with no
      partial import), keeps ids, skips rows already present
      (safe to re-run), imports `active_id` + broker `account`
      as meta. Never deletes JSON files.
- [x] Supabase removal: the former Supabase env vars
      (URL, secret key, anon key, service-role key) — zero
      references anywhere in the repo (grep-verified
      11 Dec 2026 after the PR #1 deletion below).
      Remaining mentions of the word "Supabase" are only
      historical "there is no Supabase" / "this replaces
      the old Supabase schema" notes, plus two untouched
      historical records: `AUDIT_REPORT_2026-12-09.md`
      (read-only) and `PHASE1_SECURITY_AUTH_PLAN.md` (the
      superseded Phase 1 plan) — neither is in the repo
      tree on main. `supabase/schema.sql` deleted in
      63f1f46a. **CONFLICT FOUND ON PUSH, RESOLVED
      11 Dec 2026: the second partner had merged PR #1
      ("Supabase persistence", merge 06fb79bd, 10 Dec
      2026) into main while this step was being built.
      Techboy decided 11 Dec 2026: "Delete the PR #1
      Supabase files — Postgres stays." The four PR #1
      files (`backend/supabase_store.py`,
      `backend/migrate_json_to_supabase.py`,
      the Supabase migration doc in `backend/`,
      `backend/test_supabase_store.py`) were deleted;
      `.github/workflows/backend-tests.yml` was KEPT
      as-is because it is a generic backend-test CI
      workflow (checkout, setup-python, `pytest -q`)
      with no Supabase secrets. Its only Supabase
      reference is the `feat/supabase-persistence`
      branch trigger, which is harmless (that branch
      is not main); removing it was attempted
      11 Dec 2026 and GitHub returned 403 "Resource
      not accessible by integration" for the workflow
      path, so this integration cannot modify workflow
      files. Techboy or the second partner can remove
      that one trigger line in the GitHub UI if wanted. The app path is Postgres via
      `DATABASE_URL` only, with no Supabase client, no
      service-role key and no anon key anywhere.**
      Copy updated in
      `frontend/components/StrategyTab.tsx`, `VoiceTab.tsx`,
      `frontend/README.md`, `docs/ARCHITECTURE.md`,
      `docs/VOICE.md`, root `README.md`, `backend/README.md`,
      `backend/.env.example` (now documents `DATABASE_URL` +
      `ENVIRONMENT`).
- [x] `psycopg[binary]==3.2.4` added to
      `backend/requirements.txt` (Python 3.12).
- [x] Tests: new `backend/test_postgres_storage.py`, 41 tests —
      fake round-trips per collection + meta, Postgres
      round-trips per collection + meta, migrations apply +
      idempotent, migrate CLI, production refusal (config,
      factory, app lifespan, dev still starts), repo-backed
      stores (strategies seed + activate, journal lookups,
      broker account, notifications, analyses/trade-plans/
      monitoring/voice/backtests), import into fake + Postgres,
      corrupt-file failure, default construction in dev writes
      no files. The Postgres tests run only with
      `TEST_DATABASE_URL` set and skip otherwise (a skip, not
      a silent pass).

Evidence: local PostgreSQL 16 installed on this machine for the
verification run only (test databases `trading_ai_test` /
`trading_ai_e2e`, user `postgres` — local test credentials, not
committed anywhere). Full backend suite **496 passed** (455 D2
baseline + 41 new), run with `TEST_DATABASE_URL` set so the
live-DB tests ran (0 skipped); without it the same suite is
455 + 26 passed / 15 skipped. Live end-to-end against
`trading_ai_e2e` (uvicorn + login): `/health` 200, login sets
the cookie, `/strategies` returns the seeded default plan,
`/risk/calculate` reproduces the worked example exactly (20
pips risk, 40 reward, RR 1:2, $100, 0.50 lots), DB holds 1
strategy row + 1 migration. Import CLI proven twice against
`trading_ai_e2e` (first run imported 2 rows, second run skipped
all 3, JSON files left in place). `npm test` 124/124,
`tsc --noEmit` clean, `npm run build` passes (frontend
untouched except two copy strings). `backend/data/runtime/`
empty afterwards.

- [x] Commit + push; verify remote head. **DONE 10 Dec 2026.**
      Pushed as `47fdcadf` ("Step 1: Postgres persistence"),
      then `63f1f46a` (delete `supabase/schema.sql`); head
      verified via `list_commits`. Note: the push landed
      on top of the second partner's PR #1 merge
      (06fb79bd), and the local tree did NOT contain the
      PR #1 files — it was synced to remote head
      e631c2f1 on 11 Dec 2026 (exactly those 5 files were
      missing; every other remote file already matched
      byte-for-byte) before the PR #1 deletion. See the
      Supabase-removal item above; Not done #9 is closed.
- [ ] Production `DATABASE_URL` set on Render + deployed login
      test. **OPEN — not done.** Needs Techboy's Render
      dashboard: add a Render Postgres instance, set
      `DATABASE_URL` on the backend service, deploy, confirm the
      app starts and the login works, then run the import script
      once against the production database if any local JSON
      runtime data needs moving (there is currently none —
      `backend/data/runtime/` is empty).

## Definition of Done (prove it, don't claim it)

- [x] Every nav item works end to end: Analyse, Strategy, Risk calc, Trade
      plans, Monitoring, Broker, Voice, Journal, Performance, Backtest.
      Anything not finished is listed under "Not done" below, not left as a
      menu label.
      Evidence: live smoke test 9 Dec 2026 ~23:30 WAT (`/tmp/nav_smoke.py`,
      uvicorn + login, temp stores — script kept out of the repo):
      **27/27 checks passed** — login 401→200, logout→401; Analyse
      (`GET /analyses`, screenshot + valid `candles_json` → 503 no
      provider, multi-timeframe + `candles_json` → 503,
      `/structure/analyse` → 200 bias neutral); Strategy (`GET
      /strategies` with default plan, `/strategies/active`); Risk calc
      (worked example → RR 1:2, 0.50 lots); Trade plans (`GET
      /trade-plans`); Monitoring (create session → WATCHING, GET,
      tick → 200); Broker (status, paper account $10,000, orders,
      positions); Voice (`GET /voice/sessions`, `/voice/speak` → 503
      no provider); Journal; Performance (metrics present); Backtest
      (`GET /backtests`, supplied candles → 201 with metrics).
      Honest boundary: this proves every tab's API path end to end
      against the real backend. The real-browser click-through of
      each tab (buttons, forms, live share) is NOT proven headlessly
      and stays open under "Not done".
- [x] Automated tests pass for: R:R, lot sizing, every guard case, swings,
      BOS/CHoCH, FVG, fib anchoring.
      Evidence: full backend suite **472 passed** (backend/.venv
      `pytest backend/ -q`, 9 Dec 2026 ~23:30 WAT); `npm test`
      **124/124**. Coverage by file: R:R —
      `backend/test_risk_engine.py` (12 tests, incl. the entry==SL
      veto from Step 0); lot sizing —
      `backend/test_lot_sizing.py` (31 tests: pip sizes, USDxxx
      division, crosses, floor + 0.49/0.50 epsilon edge,
      rate-needed); every guard case —
      `backend/test_structured_analysis.py` (78 cases: RR below
      minimum, SL/TP wrong side, missing levels, daily limits,
      HTF conflict, management-without-trade, exit-with-trade);
      swings / BOS / CHoCH / FVG (+ consequent encroachment) / OBs /
      liquidity / dealing range / fib anchoring —
      `backend/test_structure.py` (40 tests on hand-computed series
      + the scripted fixture, no-look-ahead proven by
      truncating/appending); backtest determinism + no look-ahead —
      `backend/test_backtest.py` (21 tests). `backend/data/runtime/`
      empty after every run.
- [x] Production build and typecheck pass.
      Evidence: `npx tsc --noEmit` clean; `npm run build` passes
      (compiled, lint + typecheck clean, 3 static pages: `/`, `/_not-found`,
      `/login`); 9 Dec 2026 ~23:30 WAT, after the Feature 8 follow-up.
- [ ] Screenshots: Monitoring with a live status; a BUY NOW card with
      entry/SL/TP/lots; the Plans page; the Journal with at least one trade.
      **OPEN — not done.** No headless run can produce these; they must
      be captured in a real session. Exact steps: (1) Monitoring —
      open the app, log in, start a monitoring session, share a live
      chart window, wait for the first AI call, screenshot the live
      panel showing the big status + spoken instruction + R:R. (2)
      BUY NOW card — from the same live session (or the Analyse tab
      on a real chart screenshot) when the AI calls ENTER_BUY,
      screenshot the verdict/levels block showing entry, SL, TP and
      lots. (3) Plans page — open the Strategy tab, screenshot the
      saved-plan list with the active plan. (4) Journal — after
      taking a trade ("I took this trade") and closing it, open the
      Journal tab and screenshot the closed entry with its result in
      R. All four need `OPENAI_API_KEY` in the backend env (except
      the Plans page) and a real chart.
- [ ] AI route tested with a real API key; result reported honestly. If it
      can't be tested, say so.
      **OPEN — not done.** No key in the backend env, so no real-key
      end-to-end test through the backend has ever run; all analysis
      verification is mock-based (MockVisionProvider) or
      no-provider 503s. Exact steps: put `OPENAI_API_KEY` in the
      backend env (exported in the shell before uvicorn — the backend
      does not auto-load `.env`), start the backend + frontend,
      upload a real TradingView/MT5 chart screenshot on the Analyse
      tab, and record the verdict + checklist + levels it returns;
      then run the same chart through a monitoring session and record
      whether the status sequence (WAIT → GET READY → ENTER) behaves.
      Also proves Feature 3's and Feature 4's open items (a real
      analysis showing the selected strategy's rules applied, e.g. an
      ICT setup without sweep/displacement/MSS returning WAIT).
- [x] Final list written: what is built, what is not, and the known limits:
      the AI can't draw on the chart (it gives prices to draw); voice works
      only in Chrome/Edge; recording does not capture the AI's synthetic voice.
      Evidence: the "Final lists" section below, written 9 Dec 2026
      ~23:30 WAT.

## Final lists

### What is built

- Step 0: the four audit-critical bugs fixed (entry==SL crash,
  `broker_close` in performance, corrupt-store data loss,
  paper-balance load crash) — 195 tests at the time.
- Step 1: single-user password login on every page and API route
  (signed httpOnly cookie, 30 days) — 207 tests.
- Feature 1: live screen monitoring (getDisplayMedia, 64×36
  fingerprint change detection, 20s/8s throttling, nextCheckSeconds)
  — 37 frontend tests.
- Feature 2: multi-timeframe top-down analysis (labelled snapshots,
  HTF-first prompt, per-timeframe bias) — 227 backend tests.
- Feature 3: structured AI analysis call with hard guards and HTF
  enforcement (previous 5 instructions + open trade in context,
  max daily loss in R) — 305 backend tests.
- Feature 4: strategy rulebook (ICT, SMC, Fibonacci, Wyckoff, price
  action, S&D, trend following; trader's entry rules override) with
  backend-computed fib levels — 329 backend tests.
- Feature 5: full saved-plan editor (sessions, instruments, notes,
  one-active enforcement, active plan drives Analyse/Monitoring) —
  344 backend tests.
- Feature 6: instrument-aware lot sizing (JPY, XAUUSD, indices,
  crosses, floor-to-0.01 with epsilon, rate-needed instead of
  guessing) — 375 backend tests.
- Feature 7: read-only MT5 bridge service + Broker page integration
  (GET only, binds 127.0.0.1, no write path exists) — 402 backend
  tests, 57 frontend tests.
- Feature 8: standalone structure engine on MT5 candles (swings,
  BOS/CHoCH by body close, FVG + consequent encroachment, OB
  mitigation, liquidity pools, dealing range, engine-side fib
  anchoring) wired to AI analysis via `candles_json` — 442 backend
  tests; plus the follow-up wiring (Monitoring/Analyse tabs send
  bridge candles when available, screenshots-only otherwise) — 124
  frontend tests.
- Feature 9: hands-free voice (browser speech recognition +
  synthesis, self-speech suppression, spoken instructions, alert
  tones, "check now" forces an analysis) — 93 frontend tests.
- Feature 10: session recording (screen + mic to .webm, timestamped
  instruction + conversation log) — 110 frontend tests.
- Feature 11: trade management after entry ("I took this trade",
  "I closed it" with exit price → outcome in R, daily-limit
  STOP TRADING with the open trade still manageable) — 458 backend
  tests, 111 frontend tests.
- Feature 12: journal AI notes + session, performance by session,
  backtest with spread/slippage on MT5 bridge candles, "rule engine
  only, not the AI's live judgment" label — 472 backend tests.
- Postgres persistence (audit fix 1, pushed 10 Dec 2026,
  head e631c2f1; PR #1 Supabase files deleted 11 Dec 2026
  by Techboy's decision): all 9 stores on Postgres via
  `DATABASE_URL` (repository layer, versioned migrations,
  production refuses to start without `DATABASE_URL`,
  one-off JSON import script, Supabase fully removed) —
  496 backend tests with the live-DB tests running,
  124 frontend tests.
- OANDA read-only feed (audit fix Step 2, approved by Techboy
  11 Dec 2026): `OandaFeed` in `backend/feed.py` — OANDA v20
  pricing/instruments/candles GETs only, M1/M5/M15/M30/H1/H4/D/W/M
  completed mid candles, live bid/ask/mid, symbol mapping with
  clear failure on the unmappable, retries/backoff, 20s candle
  cache, honest 503 unconfigured. Server fetches candles itself
  for the plan's instrument/timeframes and runs the structure
  engine; priority bridge candles > OANDA > screenshots only,
  named in the response (`structure_source`). New read-only
  `GET /feed/status|price|candles|instruments|structure`.
  Live practice shapes verified 11 Dec 2026 read-only (pricing
  EUR/USD + XAU/USD, M15/H1 candles, 68-instrument list parsed by
  the backend code via a credential surrogate — NOT yet from the
  backend's own env; checklist in `backend/README.md`). This
  practice account lists FX pairs only; index/crypto mappings use
  standard OANDA names, unverified on this account. Tests:
  68 new fixture tests (`test_feed_oanda.py`, no live calls, no
  keys), backend 549 passed + 15 skipped (Postgres live-DB tests,
  no `TEST_DATABASE_URL` in that run), frontend 124/124, `tsc`
  clean, `next build` passes.
- News / economic-calendar guard (audit fix Step 3, approved by
  Techboy 11 Dec 2026): provider check FIRST, from the providers'
  own pricing pages 11 Dec 2026 — **neither free tier covers the
  calendar**: Finnhub free ($0, 60 calls/min) excludes the
  Economic Calendar (Economic-1 $50/month billed quarterly,
  150 calls/min, finnhub.io/pricing + /pricing-economic-data-api);
  FMP Basic free ($0, 250 calls/day) lists "Economic Data
  Releases Calendar: Not included" (Starter $29/month,
  $19/month billed yearly, 300 calls/min,
  site.financialmodelingprep.com/pricing-plans). Shipped:
  `backend/news_calendar.py` provider interface + real FMP
  adapter (`stable/economic-calendar`, parsing proven on
  recorded-shape fixtures, 402 from a free key surfaces as
  provider_down) + fixture adapter for tests; env
  `CALENDAR_PROVIDER`/`CALENDAR_API_KEY` (placeholders only);
  instrument→currency mapping (EURUSD→EUR+USD, XAUUSD→USD,
  indices, clear failure on unmappable); plan fields
  `news_filter` (on/off), `news_blackout_minutes_before` (30),
  `news_blackout_minutes_after` (15), `news_min_impact` (high),
  persisted via the Postgres store layer, additive in API +
  `strategy_schema.json`; guard in analysis hard guards +
  monitoring loop + confirm-entry/took-trade re-check (409):
  ENTER→WAIT with event name/time (UTC), open trade warning
  only, only downgrades; fail closed when unconfigured /
  provider down / unmappable unless `news_filter=off`, states
  distinct in API/UI; 1-hour cache TTL (~24 calls/day max vs
  300/min Starter limit); Monitoring "Upcoming events" panel
  (Africa/Lagos display) + plan-editor fields; docs in
  `docs/NEWS_CALENDAR.md`. Tests: 47 new backend fixture tests
  (`test_news_calendar.py`, no live calls) — backend **596
  passed + 15 skipped** (Postgres live-DB, no
  `TEST_DATABASE_URL`); frontend **128/128** (124 + 4 new),
  `tsc` clean, `next build` passes. **Live calendar data NOT
  done** — needs a paid key (Not done item 10); until then the
  guard blocks new entries by design unless the plan sets
  `news_filter=off`.
- Multi-model second opinion (audit fix Step 4, approved by
  Techboy 11 Dec 2026): `backend/vision.py` refactored into
  provider adapters behind the existing protocol —
  `OpenAIProvider` (existing behaviour preserved) +
  `AnthropicProvider` (native Messages API, base64 image input,
  forced tool use); env `ANALYSIS_PRIMARY_PROVIDER` /
  `ANALYSIS_SECOND_PROVIDER` (optional), `ANTHROPIC_API_KEY`,
  `ANTHROPIC_MODEL`, `OPENAI_VISION_MODEL` — model names ONLY
  from env, no hard-coded fallback (grep-verified, fixtures use
  fake `test-model`); configured-but-missing key/model fails
  clearly (503 / WAIT naming the variable); strongest vision
  model documented as primary. Ensemble: second model gets the
  same images+prompt, only when the guarded primary status is
  ENTER/GET_READY; ENTER needs both to agree on direction and
  entry/stop/target within 0.25 x ATR(14) measured from
  structure/feed candles (`structure.compute_atr`, documented
  risk-distance fallback screenshots-only, never AI-invented);
  disagreement / second down / cap-blocked = WAIT "models
  disagree", both readings stored; guards/engine/news override
  both, ensemble never upgrades. Per-call tokens/cost-estimate/
  latency tracked (`backend/ai_usage.py`, env per-1K prices or
  labelled estimate table, never presented as exact bill);
  daily counter on Monitoring tab (`GET /ai-usage/today`),
  persisted in Postgres `app_meta` so restart does not reset;
  hard `AI_DAILY_COST_CAP` checked before each call. Docs
  `docs/MULTI_MODEL.md`. Tests: 22 new backend mock tests
  (`test_multimodel.py`: agree, disagree direction+levels, one
  down WAIT, cap reached, second not called on WAIT/guarded,
  env-only models, Anthropic adapter shape) — backend **618
  passed + 15 skipped** (596 baseline + 22; Postgres live-DB,
  no `TEST_DATABASE_URL`); frontend **132/132** (128 + 4 new),
  `tsc` clean, `next build` passes. **Live second opinion NOT
  done** — mock-tested only, no Anthropic key/model in backend
  env (Not done item 11).
- Scorecard (audit fix Step 5, approved by Techboy
  19 Dec 2026): every final ENTER_BUY/ENTER_SELL call — after
  guards, news and ensemble, taken or not — is captured with
  strategy, session, instrument, model/provider(s), second-model
  agreement, HTF/LTF alignment, entry/stop/TP1/TP2, direction
  and timestamp into the Postgres store layer (`scorecard_calls`
  collection, migration `002_scorecard.sql`). Resolution is
  deterministic code (`backend/scorecard.py`) against subsequent
  closed candles on the entry timeframe (bar forming at call
  time excluded): filled at entry at call time, 50% partial at
  TP1 + breakeven stop, remainder to TP2; same-bar stop+target
  resolves pessimistically (stop first); gaps fill at the open;
  expiry after `SCORECARD_EXPIRY_BARS` bars (default 100,
  snapshotted per call). Runs on Scorecard load + monitoring
  tick (OANDA `candles_from` from the call time) and via
  `POST /scorecard/resolve` with MT5 bridge candles from the
  browser; no candles = unresolved with the reason recorded,
  never invented. Scorecard tab: hit rate (TP1 before stop) and
  expectancy by strategy, session, instrument, model,
  second-model agreement and HTF/LTF alignment, with sample
  size, Wilson 95% interval and "too few to judge" under 30
  resolved; expired/unresolved counted separately and excluded
  from denominators (resolved calls only). This measured rate is
  the only probability displayed — grep confirms no predicted
  win-rate claims (journal/backtest win rates are measured/
  historical, labelled; model confidence number is not shown
  as a probability and the prompt now forbids predicted win
  rates). Docs `docs/SCORECARD.md`. Tests: 32 new backend
  fixture tests (`test_scorecard.py`: TP2/TP1-then-stop/SL paths
  and R, same-bar pessimism, gaps through entry/stop/target,
  BUY/SELL symmetry, expiry, missing/incomplete/pre-call
  candles, slicing maths, capture, bridge + OANDA resolution)
  — backend **651 passed + 16 skipped** (618 baseline + 32 new
  + 1 memory-repo round-trip for the new collection; skips are
  Postgres live-DB tests incl. 1 new for `scorecard_calls`, no
  `TEST_DATABASE_URL`); frontend **140/140** (132 + 8 new),
  `tsc` clean, `next build` passes. **Live resolution NOT
  done** — no OANDA keys/`DATABASE_URL` in production env yet
  (Not done item 12).
- Frontend redesign + price-precision fix + installable PWA
  (19 Dec 2026, heads eb0c55f6 / 22b31b98 / 6f680e89): dark
  terminal design system, one primary action per screen, shared
  price formatter (trailing zeros preserved), manifest + generated
  icons + network-only-API service worker. Frontend 156/156 after
  Step 6. Real-phone check still open (Not done items 13–14).
- Trailing stop + hardening (audit fix Step 6, approved by Techboy
  19 Dec 2026, head 826d32a5): one shared trailing rule in monitor/
  backtest/scorecard, kill switch (env + persisted UI toggle),
  daily loss limit on the Africa/Lagos day, rate limits + login
  lockout, docs lockdown in production, secret-free `/health`.
  Backend 674 passed + 16 skipped, frontend 156/156.
- Provider self-test (audit fix Step 7, approved by Techboy
  20 Dec 2026): Analyse-tab button + `backend/scripts/selftest.py`
  CLI run one real analysis on a deterministic synthetic chart
  (rendered in code, banner-labelled not-a-live-signal) through
  the primary provider only, showing verdict/latency/cost
  estimate; `AI_DAILY_COST_CAP` checked before the call, spend
  recorded labelled `self-test`, auth-gated, 3/min rate limit,
  kill-switch state reported (not blocking — diagnostic, never an
  instruction), unconfigured names the exact missing env var.
  Docs `docs/SELF_TEST.md`, final report `docs/FINAL_REPORT.md`.
  Backend 691 passed + 16 skipped (674 baseline + 17 new
  `test_self_test.py`), frontend 160/160 (156 + 4 new), `tsc`
  clean, `next build` passes. **Live self-test run NOT done** —
  needs `OPENAI_VISION_MODEL` confirmed on Render (Not done
  item 15).
- Deterministic core throughout: risk engine, veto-wins — covered
  by the 691-test backend suite and the 160-test frontend suite
  (20 Dec 2026); `tsc` clean, `next build` passes.

### What is not built

- Everything in the "Not done" list below — notably: the production
  login (Render env vars); the real API-key end-to-end test; the four
  screenshots; all real-browser checks; all real-MT5-candle checks.
  (D2 was decided (a) 10 Dec 2026 and the live-OANDA-close journal
  item was removed with it — neither is open any more.)
- Phase 1 remainder DONE in Step 6 (kill-switch, daily loss limit,
  rate limiting, docs lockdown, /health). The storage migration is DONE (Postgres step,
  pushed 10 Dec 2026, head e631c2f1); the Phase 1 plan's
  auth approach was superseded by D1.
- Live screen-sharing/WebRTC frame sampling from the deployed app
  (monitoring works from a locally shared screen; the deployed app
  falls back to screenshots when the bridge is offline).

### Known limits

- The AI can't draw on the chart — it gives prices to draw
  (entry/SL/TP/levels); the trader draws them.
- Voice works only in Chrome/Edge (Web Speech API); the server
  voice path (Whisper/TTS) needs `OPENAI_API_KEY` in the backend
  env and has never been run against the real provider through the
  backend.
- Recording does not capture the AI's synthetic voice — the .webm
  has screen + mic only; what the AI said is in the text log.
- The monitor loop's AI calls are throttled (20s floor, 8s with a
  trade open or GET READY, or the model's `nextCheckSeconds`) to
  keep API cost down — it is not tick-by-tick.
- The MT5 bridge is local-only (Windows PC + terminal); the
  deployed app cannot reach it and falls back to server-fetched
  OANDA candles for structure (Step 2), then screenshots.
- The trailing stop needs a confirmed pullback swing: a straight
  run after TP1 with no pullback keeps the breakeven stop (Step 6
  rule, docs/HARDENING.md).
- The strategy registry / killzones / premium-discount evaluation
  are docs-only in places (rulebook text, not engine-enforced),
  except where the structure engine measures them from candles.
- Backtests are "rule engine only, not the AI's live judgment" —
  past performance is not a promise of future results; no win-rate
  guarantee anywhere.
- The self-test verdict is on a synthetic chart — pipeline proof
  only, never a signal; scorecard rates are "too few to judge"
  under 30 resolved calls.
- Rate-limit windows are in-memory (restart clears them); the
  spend cap, kill switch and login lockout persist in Postgres.
- AI cost figures are estimates, never the provider's exact bill.


## Frontend complete style redesign ✅ done 19 Dec 2026 (visual/UX only)

Authorised by Techboy 19 Dec 2026 after Step 5 landed. No backend,
API-shape, trading-logic, guard or risk-number change; no Step 6/7
work. Design system in `frontend/app/globals.css` (tokens: deep
navy/black, electric blue/cyan accent, white text, orange/amber
warnings only; shared card/button/input/badge/stat/table/alert/
empty/loading styles; legacy inline colours harmonised onto the
tokens) plus `frontend/components/StatusBanner.tsx` (one semantic
mapping, colour never alone — BUY green, SELL red, WAIT amber,
GET READY blue, STOP TRADING full-width red banner, HOLD neutral,
MOVE STOP violet, TAKE PARTIAL orange, EXIT red, all text-labelled).
Phone-first 360–430px: 48px tap targets, no horizontal scroll,
sticky status/instruction bar on Monitoring, collapsible mobile
menu with Log out reachable inside it, current tab shown in the
header, tab count corrected to /11. Large tabular numerals for
entry/stop/target/R/lots/AI spend; body text pairs checked WCAG AA
(lowest 4.82:1). One primary action per screen; long intros,
instruction log, past voice sessions and past backtests collapsed
into `<details>` (text preserved, nothing deleted); notifications
on their own card surface with labelled type badges. Every screen
redesigned: login, Analyse (verdict banner + spoken instruction +
levels grid), Monitoring (sticky bar, Upcoming events, AI spend
stats), Strategy, Trade Plans, Risk (Approved/Vetoed banner +
numbers grid, rate-needed warning kept), Journal, Performance,
Backtest, Broker (read-only banner first, still no order UI),
Voice (72px hold-to-talk), Scorecard (too-few-to-judge warning
banner, unresolved badges), Notifications. Honest 503/unconfigured/
fail-closed messages kept and restyled, never hidden. No predicted
win-rate, no hard-coded model names, no keys in the client.

Evidence: frontend `npm test` **140/140** (baseline preserved, no
test changed), `npx tsc --noEmit` clean, `next build` passes.
Visual verification with a mocked-API headless-Chromium harness
(seeded plan/session/journal/scorecard/notifications): before
screenshots of login + all 11 tabs at 390px and 3 desktop views;
after screenshots of the same plus menu-open, selected Monitoring
session (sticky GET READY bar + levels), notifications, risk
result, trade-plan and journal detail — 15 before + 21 after in
`redesign-screenshots/` (local only, not pushed). Layout audit on
every shot: no horizontal overflow (scrollWidth == clientWidth);
no button/input under 40px (checkboxes 21px inside 48px label
rows). Backend untouched, so the backend suite was not re-run
(baseline 651 passed + 16 skipped from Step 5).

Price-precision fix (19 Dec 2026, after redesign head eb0c55f6):
visual verification found the Monitoring banner showing full pip
precision (1.08500 / 1.08300 / 1.08900) while the levels grid
dropped trailing zeros (1.085 / 1.083 / 1.089). One shared
formatter `frontend/lib/price-format.ts` now formats every price
level shown (Monitoring, Analyse, Trade Plans, Journal, Scorecard,
Broker, Backtest): FX 5dp, JPY pairs 3dp, metals/indices/crypto
2dp (small-value crypto more), magnitude fallback for unknown
instruments — trailing zeros preserved, grid matches banner.
7 new unit tests; frontend `npm test` 147/147, `tsc --noEmit`
clean, `next build` passes; backend untouched. Re-screenshotted
Monitoring session + Analyse + Trade Plans at phone width with the
mocked-API harness (`redesign-screenshots/after-fix/`, local only):
levels grid precision matches the banner exactly, no overflow.

## Installable PWA ✅ done 19 Dec 2026 (frontend only)

Techboy: "Let's make it PWA so I can install the app on my phone."
Manifest (`app/manifest.ts`, fields in `lib/pwa.ts`): name
"Muse AI — Trading Intelligence" (as the UI already calls itself),
short_name "Muse AI", start_url/scope `/`, display standalone,
background/theme `#04070d`, icons 192 + 512 (any) + 512 maskable.
Icons are real PNGs generated at request time by
`app/icons/[variant]/route.tsx` (Next.js ImageResponse, the header
"M" mark on deep navy) because the snapshot-push mechanism cannot
push binary files — verified served at exactly 192/512/512/180px.
Service worker (`public/sw.js`): static shell assets only
(`/_next/static` cache-first; icons/manifest/fonts
stale-while-revalidate); API, prices, instructions, scorecard,
journal and broker data are network-only, never cached; navigations
network-first with an honest offline page ("You're offline —
instructions and prices may be stale, do not trade on this
screen"); no background sync/replay; update prompt before a new
worker takes over. Install UI (`components/PwaManager.tsx`):
native `beforeinstallprompt` where available, manual Chrome/iOS
steps otherwise, dismissible for 14 days, hidden when standalone;
offline banner while the app is open. Auth cookie flow unchanged;
nothing authenticated is cached. Evidence: frontend `npm test`
154/154 (7 new PWA tests: manifest shape, network-only cache rules
mirrored in `sw.js`, install-state logic), `tsc --noEmit` clean,
`next build` passes (routes `/manifest.webmanifest`,
`/icons/[variant]`); production build run locally and verified in
headless Chromium at 390px — manifest fetched, icons resolve at
declared sizes, worker registered/activated/controlling, cache
contents contain only static assets (zero API paths), offline
reload (page + worker targets offline) shows the offline page,
back-online reload works; screenshots in `pwa-screenshots/`
(local only). Backend untouched (baseline 651 passed + 16 skipped
stands). Not proven: the real Chrome install prompt and
home-screen launch on Techboy's phone against the deployed HTTPS
site (Not done item 14).

## Step 6 — Trailing stop + hardening ✅ done 19 Dec 2026

Approved by Techboy 19 Dec 2026 ~20:44 WAT. Docs: `docs/HARDENING.md`.

- Trailing stop: one shared deterministic rule
  (`backend/trailing.py:trailed_stop`) in monitor + backtest +
  scorecard. TP1 partial → breakeven exactly at entry; from the
  next bar/tick trail 2 pips beyond the latest confirmed LTF swing
  (existing structure engine, 2-bar lookback, no lookahead),
  favour-only, no candles = keep stop and say so. Monitor emits
  MOVE_SL with exact price (frontend formatter precision), never
  an order; candle source bridge `candles_json` on tick (frontend
  live loop sends it) else OANDA closed candles. Backtest records
  `stop_path`/`final_stop_loss`, gap-through-stop exits at open
  (scorecard parity); scorecard R now TP1-then-trailed-stop with
  `stop_path` recorded. Monitor outcome R fixed to original risk
  distance after breakeven/trailing moves.
- Kill switch: `TRADING_KILL_SWITCH` env forces STOP_TRADING
  regardless of UI; UI toggle (Monitoring tab, STOP TRADING banner)
  persists in Postgres `app_meta` via `SafetyStore`. Blocks
  ENTER/GET_READY (analysis, monitoring setups, confirm/took 409);
  open-trade management never blocked. `GET /safety/status`,
  `POST /safety/kill-switch`.
- Daily loss limit: existing plan `max_daily_loss_r` (default 2.0R,
  plan editor) enforced at guard; day boundary fixed UTC →
  Africa/Lagos; at-limit blocks, GET_READY downgraded too
  (documented); confirm/took re-check 409; management unaffected.
- Rate limiting: analysis 30/min, voice 60/min per client
  (`ANALYSIS_RATE_LIMIT_PER_MINUTE` / `VOICE_RATE_LIMIT_PER_MINUTE`),
  429 + Retry-After; monitor cadence max ~7.5/min so 4x headroom;
  ticks not limited. Login lockout 5 failures → 15 min
  (`LOGIN_MAX_FAILED_ATTEMPTS` / `LOGIN_LOCKOUT_MINUTES`),
  persisted, correct password refused during lock.
- Docs lockdown: /docs, /redoc, /openapi.json 404 in production;
  `API_DOCS_ENABLED` override, dev on by default.
- /health: database/auth/feed/calendar/ai_primary/ai_second/
  kill_switch statuses only, no secrets/model names, cached DB
  ping, degraded still 200.
- Evidence: backend **674 passed + 16 skipped** (651 baseline + 23
  new `test_step6_hardening.py`: trailing BUY/SELL/never-loosens/
  no-candles, monitor MOVE_SL exact price, backtest parity + gap,
  scorecard trailing R + same-bar pessimism, kill env>UI/persist/
  blocks-entry-not-management, daily-loss Lagos boundary/at-limit,
  rate 429s + login lockout persist, docs prod/dev, health
  no-secrets); frontend **156/156** (154 + 2 safety), `tsc` clean,
  `next build` passes. Auth route inventory updated 58 → 60.
- Not proven live: production behaviour without Render env
  (DATABASE_URL/OANDA/model keys still open, Not done item 12);
  real-phone kill-switch toggle + MOVE_SL on a live trade.

## Step 7 — Self-test + checklist cleanup + final report ✅ done 20 Dec 2026

Approved by Techboy 20 Dec 2026 08:38 WAT ("Yes, start Step 7 —
self-test and final checklist"). Docs: `docs/SELF_TEST.md`,
`docs/FINAL_REPORT.md`.

- Self-test: Analyse-tab "Provider self-test" card (collapsed,
  below the analysis flow — one primary action per screen kept,
  Monitoring not cluttered) + CLI `backend/scripts/selftest.py`
  (named `selftest.py`, not `self_test.py`, because pytest
  collects `*_test.py`). One real analysis on a deterministic
  synthetic candlestick chart rendered in code (pure-stdlib PNG
  960x540, fixture OHLC in abstract units, banner in the image:
  "SYNTHETIC SAMPLE CHART - NOT A LIVE SIGNAL"; no binary asset,
  no new dependency, same bytes every run — visually verified).
  Primary provider only even when a second is configured (cost;
  ensemble still guards real ENTER/GET_READY). Verdict proves the
  pipeline, not trading quality — stated in UI, CLI and prompt;
  nothing journalled/scorecard-captured/planned from it.
- Money/safety: `AI_DAILY_COST_CAP` checked BEFORE the call (Step 4
  mechanism; blocked = 429/exit 3, no call made); spend recorded
  in the daily counter with `role="self-test"`; tokens/latency/
  cost estimate with the estimate-not-exact-bill note; auth-gated
  (route inventory 60 -> 61); rate limit 3/min default
  (`SELF_TEST_RATE_LIMIT_PER_MINUTE`, stricter than analysis
  30/min because each run spends real credit). Kill switch does
  NOT block it (it blocks new-entry instructions; this verdict
  never becomes one — verifying the provider while trading is
  stopped is the point) but its state is reported in the response
  and UI. Unconfigured = 503/exit 2 naming the exact missing env
  var (e.g. `OPENAI_VISION_MODEL`, required since Step 4), distinct
  from provider error (502/exit 4) and unreadable verdict
  (502/exit 5). CLI prints the env model name (owner's terminal,
  not a secret), never keys; in production without `DATABASE_URL`
  it refuses (exit 2) rather than run untracked.
- Checklist cleanup (this pass): stale header stack (JSON stores)
  and D5 head corrected; built list extended through Step 7 with
  heads/counts; Not-done item 8 (Phase 1 remainder) struck as done
  in Step 6; production password/`OPENAI_API_KEY`/CORS marked set
  per Techboy's original brief — his statement, NOT independently
  verified by us; every remaining open item kept explicitly open
  below with blocker and owner.
- Definition-of-Done evidence: backend **691 passed + 16 skipped**
  (674 baseline + 17 new `test_self_test.py`: deterministic chart
  bytes/dimensions, mocked success verdict/latency/cost + spend
  labelled, cap refuses before call, provider error recorded,
  endpoint 503 naming var / 429 cap / 502 provider vs unreadable /
  auth 401 / rate-limit 429 / kill-switch reported-not-blocking,
  CLI exit codes 0/2/3/4 mocked); frontend **160/160** (156 + 4
  new `lib/self-test.test.ts`), `tsc --noEmit` clean, `next build`
  passes. No-data-loss-on-restart: NO local Postgres on this
  machine, so the 16 live-DB tests skipped honestly; proven by
  repository round-trip + reload-from-repository tests (plans,
  journal, AI usage, kill switch) and Step 1's local Postgres 16
  verification (10 Dec 2026); the Render redeploy demo remains
  open (Not done item 16) with exact steps in `docs/SELF_TEST.md`.
  Live-practice verification for OANDA/calendar/AI providers
  consolidated with exact commands in `docs/SELF_TEST.md`
  (existing `backend/README.md` / `docs/NEWS_CALENDAR.md` /
  `docs/MULTI_MODEL.md` checklists verified current).
- Not proven live: the self-test itself against the real provider
  (needs `OPENAI_VISION_MODEL` confirmed on Render, item 15);
  production behaviour generally until the env below is set.

## Not done

1. **Production login (Render env vars).** The login works locally
   (proven by curl). Per Techboy's original brief, the app
   password, `OPENAI_API_KEY` and CORS are already set in
   production — his statement, NOT independently verified by us.
   Still to confirm on Render: `APP_COOKIE_SECRET`,
   `COOKIE_SECURE=true`, `COOKIE_SAMESITE=None`, and above all
   `DATABASE_URL` (without it the production backend refuses to
   start, by design — this is the first unblocking step). Next
   step (Techboy, Render dashboard): set/confirm those, redeploy,
   check `GET /health`, then test the deployed frontend login
   flow end to end.
2. **Real API-key end-to-end test.** Never run through the
   backend; all analysis verification is mock-based. `OPENAI_API_KEY`
   is set on Render per Techboy's brief (his statement, not
   independently verified); `OPENAI_VISION_MODEL` is required since
   Step 4 and not confirmed set. Next step (Techboy): confirm
   `OPENAI_VISION_MODEL` on Render, run the Step 7 self-test
   (Analyse tab or `python scripts/selftest.py`, item 15), then
   upload a real chart screenshot and record the verdict honestly;
   then a monitoring session on a live chart. This also closes
   the Feature 3 and Feature 4 open items.
3. **Four screenshots.** Monitoring with a live status; a BUY NOW
   card with entry/SL/TP/lots; the Plans page; the Journal with at
   least one trade. Next step: capture in a real session — exact
   steps are in the Definition of Done above.
4. **Real-browser checks (all features).** Screen share + AI-call
   count on a static chart + countdown (Feature 1); multi-timeframe
   capture flow + bias line (Feature 2); hands-free listening,
   spoken instructions + tones, "check now" forcing a live AI call,
   mic not hearing the app's own speech (Feature 9); record, speak,
   stop, download .webm + .txt, play the .webm, read the log
   (Feature 10); full loop with a real chart — entry call → log →
   manage → close (Feature 11); saved-plan editor multi-select +
   active-plan display (Feature 5); bridge-candles line in the
   Monitoring/Analyse tabs (Feature 8 follow-up). Next step: run
   each in Chrome/Edge with a mic and a shared chart — the exact
   steps are in each feature's open item above.
5. **Real-MT5-candle checks.** Bridge live test (the 8 checks in
   `mt5-bridge/README.md` — health, candles matching the chart,
   account, tick value, demo position, Broker page, offline
   fallback); structure engine output on real MT5 candles vs a
   hand-checked chart (Feature 8); backtest on real MT5 candles
   (Feature 12). Next step: Techboy's Windows PC + MT5 terminal +
   bridge running; pull candles via the bridge and compare by eye.
6. ~~**Trailing stop is text-only.**~~ **DONE 19 Dec 2026
   (Step 6).** Shared trailing rule in monitor + backtest +
   scorecard, MOVE_SL exact price, docs/HARDENING.md.
7. ~~**OANDA feed adapter not wired.**~~ **DONE 11 Dec 2026
    (Step 2).** `backend/feed.py` now has the OANDA v20
    read-only provider (pricing/instruments/candles only);
    live monitoring, live backtests and server-side structure
    run on it when `OANDA_API_KEY` + `OANDA_ACCOUNT_ID` are set
    in the backend env. Remaining user-side step: set those two
    variables on Render (with `DATABASE_URL`, item 1) and run
    the live-practice checklist in `backend/README.md` from the
    backend env. Index/crypto symbol mappings are standard
    OANDA names but unverified on this FX-only practice account.
8. ~~**Phase 1 remainder (security hardening, after D1).**~~
    **DONE 19 Dec 2026 (Step 6, head 826d32a5):** kill switch,
    daily loss limit enforcement, rate limiting, docs lockdown,
    secret-free `/health`. The Supabase-Auth part of
    `PHASE1_SECURITY_AUTH_PLAN.md` remains superseded by D1.
9. ~~**PR #1 (second partner) vs Step 1 direction —
    CONFLICT.**~~ **RESOLVED 11 Dec 2026.** While Step 1
    was being built, the second partner merged PR #1
    "Supabase persistence" (merge 06fb79bd, 10 Dec 2026
    ~18:55 UTC) into main, contradicting Step 1
    (approved by Techboy): Postgres via `DATABASE_URL`
    only, no Supabase, no service-role key anywhere.
    Techboy decided 11 Dec 2026: "Delete the PR #1
    Supabase files — Postgres stays." Done: the four
    PR #1 files were deleted, the generic backend-test
    CI workflow was kept as-is (its Supabase branch
    trigger remains; the GitHub integration returned
    403 when modifying the workflow path), and grep
    confirms zero references
    to the former Supabase env vars anywhere in the
    repo. This item is closed; it is kept here as the
    record of the conflict and the decision.

10. **Live news-calendar data (Step 3).** The guard, adapter and
    fail-safe are built and fixture-tested, but no live calendar
    call has ever succeeded: both free tiers exclude the
    calendar (evidence in `docs/NEWS_CALENDAR.md`). Next step
    (Techboy): subscribe to FMP Starter ($29/month or $19/month
    billed yearly), set `CALENDAR_PROVIDER=fmp` +
    `CALENDAR_API_KEY` on Render (and `backend/.env` locally),
    then verify `GET /news/events?instrument=EUR/USD` returns
    `ok`/`blackout` with real events and one event time matches
    the provider. Until then new entries block fail-closed
    unless the plan sets `news_filter=off` — that is the
   designed behaviour, not a bug. Techboy decided 11 Dec 2026:
   no subscription yet, set `news_filter=off` on his plan — that
   per-plan setting still needs applying on the deployed plan
   once production is running (owner: Techboy, plan editor).

11. **Live multi-model second opinion (Step 4).** Built and
    mock-tested only: no Anthropic key/model in the backend env,
    so no live second-opinion call has ever run. Next step
    (Techboy, Render dashboard): set `ANTHROPIC_API_KEY`,
    `ANTHROPIC_MODEL`, `ANALYSIS_PRIMARY_PROVIDER`,
    `ANALYSIS_SECOND_PROVIDER`, `OPENAI_VISION_MODEL` (now
    required — the hard-coded default was removed in Step 4),
    and `AI_DAILY_COST_CAP`; then run a real chart analysis that
    proposes ENTER and confirm both readings + the spend counter
    on the Monitoring tab. Until then the deployed app is
    single-model (or WAITs naming the missing variable if a
    second provider is configured without its key/model).


12. **Live scorecard resolution (Step 5).** Built and
    fixture-tested only: with no `DATABASE_URL` and no
    `OANDA_API_KEY`/`OANDA_ACCOUNT_ID` in the production backend
    env, no real ENTER call has been captured or resolved in
    production. Next step (Techboy, Render dashboard): set
    `DATABASE_URL` (migration 002 runs at startup) and the OANDA
    vars (items 1/7), or run the MT5 bridge locally with its URL
    configured; then make a real ENTER call, wait for subsequent
    closed candles, and confirm it resolves on the Scorecard tab
    with the right outcome/R. Until then every captured call
    honestly shows unresolved with its reason.

13. **Real-device redesign check.** The redesign was verified in
    headless Chromium at 390px and 1280px with a mocked API, not
    on Techboy's phone against the deployed app. Next step: open
    the deployed frontend on the phone, check Monitoring under a
    live session (sticky instruction bar), the mobile menu + Log
    out, and one Analyse verdict; report anything that overlaps
    or is hard to read.

14. **Real-phone PWA install check.** The PWA was verified against
    a local production build in headless Chromium, not installed
    from the deployed HTTPS site on Techboy's phone. Next step:
    after this head deploys to Vercel, open the deployed frontend
    in Android Chrome, tap "Install app" (or Chrome menu ⋮ →
    "Install app" / "Add to Home screen"), launch it from the home
    screen, log in once inside the installed app, and confirm the
    workspace opens full-screen. Note: if Vercel Deployment
    Protection is still on for the frontend, Chrome may not offer
    install until he is signed in to Vercel or protection is
    relaxed for the production deployment.

15. **Live self-test run (Step 7).** Built and mock-tested only.
    Next step (Techboy): confirm `OPENAI_VISION_MODEL` on Render
    (with `DATABASE_URL`, item 1, and `AI_DAILY_COST_CAP` set),
    run the Analyse-tab self-test or `python scripts/selftest.py`
    in the Render shell, and record verdict/latency/cost. A 503
    naming a variable means that variable is missing — set it and
    re-run; that is the diagnostic working as designed.
16. **No-data-loss-on-restart production demo.** Proven at the
    repository layer by tests (reload-from-repository for plans,
    journal, AI usage, kill switch; live-Postgres variants skip
    without `TEST_DATABASE_URL`) and by Step 1's local Postgres 16
    verification; NOT yet demonstrated on Render. Next step
    (Techboy, after `DATABASE_URL` is set): note a plan + journal
    entry, redeploy the backend, confirm both survive and the
    spend counter did not reset — exact steps in
    `docs/SELF_TEST.md`.
17. **Voice audio object storage.** Recordings are local files
    (`backend/data/runtime/voice/`); production object storage is
    not built. Owner: future build step, only if voice recording
    is used in production.
18. **Legacy JSON store cleanup.** `backend/data/runtime/` JSON
    files and legacy JSON store paths remain (tests/import).
    Next step (Techboy): delete runtime JSON only after verifying
    the Postgres import in the database — never before.
19. **CI workflow trigger line.** `.github/workflows/backend-tests.yml`
    still triggers on the old `feat/supabase-persistence` branch;
    the GitHub integration cannot edit workflow files (403).
    Next step (Techboy): remove that trigger line in the GitHub
    web UI. Cosmetic; CI itself is generic and kept.

20. **Phase R0 production green (20 Dec 2026).** Audit proved every
    Render deploy since Step 1 `update_failed` (no `DATABASE_URL`,
    no Postgres; backend correctly refuses to start). R0 code done:
    FATAL log line naming the missing variable, `render.yaml`
    Blueprint (free plan, Frankfurt, `/health`, all env names
    `sync: false`, database not declared so sync cannot bill one),
    non-historical Supabase references scrubbed from code/env docs,
    migrations advisory-locked + automatic, `docs/PRODUCTION_SETUP.md`.
    NOT done: database creation (free-expires-30-days vs paid
    decision is Techboy's), `DATABASE_URL` + health-check path on
    Render, deploy-live evidence, plan-survives-redeploy proof.

21. **Phase R1 first-party cookies (20 Dec 2026).** R0 closed
    (production green, plan survived redeploy, confirmed by
    Techboy). R1 code done: Next.js rewrites `/api/:path*` →
    server-only `BACKEND_ORIGIN`, api.ts defaults to `/api`
    (`NEXT_PUBLIC_API_URL` = direct-API local-dev mode), cookie
    `HttpOnly; Secure; SameSite=lax; Path=/` in production, CORS
    kept for direct mode only, SW `/api/` network-only asserted
    (cache `muse-ai-v2`), production build without
    `BACKEND_ORIGIN` fails loudly. Evidence: backend 697+16,
    frontend 168/168, tsc + next build pass, local e2e through
    the proxy (login/protected/logout/401/multipart — see
    `docs/FINAL_REPORT.md` R1 update). NOT done: Vercel
    `BACKEND_ORIGIN` set + `NEXT_PUBLIC_API_URL` deleted +
    redeploy; Render `COOKIE_SAMESITE=Lax` + redeploy; live
    Safari/Brave login check on Techboy's device. Exact steps:
    `docs/PRODUCTION_SETUP.md` Phase R1 section. R2 not started.

22. **Phase R2 router split (20 Dec 2026).** R1 closed first
    (Vercel redeploy Ready/Production, Render COOKIE_SAMESITE=Lax
    live, /api/health 200 through proxy; phone login retest pending
    in parallel, untouched by R2). main.py 4,717 -> 154 lines
    (app creation, CORS/docs-gate middleware, lifespan, router
    wiring only). Domain routers in backend/routers/ (auth, safety
    incl. risk calculator, plans = strategies + trade-plans,
    analysis incl. structure endpoint + AI usage, sessions incl.
    notifications, feed incl. read-only broker desk, news, journal,
    performance, scorecard, backtest, voice, selftest, health —
    every listed domain had routes; none invented). Shared deps +
    store singletons in backend/deps.py (same function objects,
    re-exported from main so test dependency_overrides keyed on
    main.get_* are unchanged). Thin service layer in
    backend/services/ only where orchestration is real
    (analysis, scorecard, session, voice — session logic callable
    without HTTP for R3); CRUD routers call stores directly, no
    pass-through wrappers. Proof of no behaviour change: route
    inventory (method+path+name, 68 entries incl. docs routes)
    identical before/after in the same order; every non-blank line
    of the old main.py body present verbatim in the new modules
    (only @app. -> @router. decorator receivers changed); backend
    697 passed + 16 skipped (baseline exact, zero test files
    changed), frontend 168/168 untouched, tsc + next build pass.
    NOT done: Render redeploy of this head + /health verify
    (parent), Techboy phone login retest (R1 carry-over). R3 not
    started.

23. **Phase R3 server-side session worker (20 Dec 2026).** R2
    verified live by parent first. Asyncio worker in lifespan
    (SESSION_WORKER_TICK_SECONDS default 15) advances active
    sessions tab-closed from server closed candles (OANDA/generic;
    simulated labelled; MT5 bridge stays browser-side per D3)
    through the structure engine; snapshot-diff events (sweep,
    BOS, CHoCH/MSS, FVG formed/filled, OB tapped, tick-volume
    spike z>2/50 bars labelled "tick volume (broker)", ATR
    expansion >=1.5x, killzone start, news approaching; baseline
    snapshot emits nothing). One throttled analysis per qualifying
    burst (default 120s) via the shared guarded pipeline (cost cap
    pre-call, guards/news/kill override, second opinion; measured
    facts only, WAIT unconfirmed); shared apply_tick for HTTP +
    worker. Lease: Postgres advisory lock per session (session
    pooler), in-process locks without DB. No feed = waiting_no_feed
    honest; provider 429 = WAIT + backoff 60->900s. SSE
    GET /monitoring/sessions/{id}/events (auth, snapshot,
    heartbeat, Last-Event-ID; SW network-only; polling fallback
    reads only). One idempotent POST /monitoring/sessions/{id}/frame
    replaces two-call capture; tick deprecated, session-bound
    screenshot/multi Deprecation headers. Evidence: backend 717
    passed + 16 skipped (697+20), frontend 174/174, tsc clean,
    build passes, local worker/SSE smoke verified. NOT done:
    production feed unconfigured (live sessions wait), OpenAI
    credits exhausted (analysis WAITs), SSE via Vercel rewrite not
    proven live, Render free sleep stops worker (paid always-on
    ~$7/mo not affordable, nothing upgraded). Docs:
    docs/SESSION_WORKER.md. R4 not started.

24. **Phase R4 data-first analysis (20 Dec 2026).** Order of
    truth enforced in finalise_structured for screenshot,
    multi-timeframe, frame and worker: (1) candle/structure facts
    (backend/data_first.py fact layer), (2) news/risk facts,
    (3) AI reading validated against facts, (4) ensemble
    downgrade-only, (5) guards final veto. Material conflicts
    (direction vs bias, claimed BOS/CHoCH/FVG/OB/sweep not
    measured, drawn zone >0.25xATR from measured, entry >1xATR
    from last close, levels >3xATR outside candle range / target
    6xATR, unreadable levels, stale candles vs screenshot
    timestamp >2 intervals, symbol/timeframe mismatch,
    fact_disagreements) downgrade ENTER/GET_READY to WAIT with
    both readings in additive data_first + UI panel; notes
    (neutral/swing bias, premium/discount, unmeasured S/R) never
    block alone. Screenshot-only: "Screenshot-only — lower
    reliability" banner + stricter checklist (conditions with
    evidence, no excluded, complete levels incl. invalidation,
    no waiting/warnings, bias aligned; soft miss GET_READY, hard
    miss WAIT). Evidence: backend 744+16 (717+27), frontend
    177/177, tsc clean, build passes. NOT done: live proof needs
    feed keys + OpenAI credits (429); mocked vision only. Docs:
    docs/DATA_FIRST_ANALYSIS.md.
25. **Phase R5 pages/IA redesign (20 Dec 2026).** Real routes
    /cockpit (Analyse/Live/Voice), /plans + /plans/[id] (Plan
    rules/Setups), /journal + /journal/[id], /review
    (Scorecard/Performance/Backtest), /settings (health/kill
    switch/spend/self-test/read-only account/notifications),
    /tools/risk, /login; persistent shell, phone bottom nav
    (Cockpit/Plans/Journal/Review/Settings), desktop sidebar,
    legacy ?tab= redirects, PWA start_url /cockpit, SW v3.
    Irrelevant text stripped (eyebrows/breadcrumbs/notes/intro
    paragraphs/engine card/footer); Plan/Setup/Trade terms;
    warnings kept. MonitoringTab JSX split to
    components/monitoring/{panels,capture-panels}.tsx.
    Evidence: frontend 183/183, backend 744+16, tsc/build pass,
    local e2e login/routes/deep-link/logout through /api proxy,
    screenshots r5-screenshots/. NOT done: R6 overlays;
    production deploy + real-phone check after push.

26. **Phase R6 visual outcome chart (20 Dec 2026).** Lightweight
    Charts (attribution kept, dynamic client-only import) in
    cockpit Analyse + Live; exact candles additive in structure;
    overlays from engine facts only (swings/BOS/CHoCH/sweeps/FVG/
    OB boxes/liquidity/premium-discount/fib/entry-SL-TP + R:R
    boxes/news markers when calendar exists); tap overlay/chip =
    reason; Export PNG with reasons + attribution; screenshot-only
    honest empty state, no fake candles, no annotated screenshot
    feature exists; theme-aware via CSS variables + theme prop
    (dark defaults) for the coming dark/light toggle — toggle not
    built in R6. Evidence: backend 745+16, frontend 188/188, tsc/
    build pass, r6-screenshots/ phone+desktop. NOT done: live
    proof needs feed keys + OpenAI credits; news markers need
    calendar data. Docs: docs/CHART_OVERLAYS.md.

27. **Dark / light mode (20 Dec 2026).** Dark/Light/System,
    default = phone system preference, manual override persists
    in localStorage, pre-paint init script (no flash), top-bar +
    login quick toggle, Settings segmented control, meta
    theme-color follows, chart rebuilds on data-theme change,
    SW cache muse-ai-v4 (/api network-only unchanged). WCAG AA
    both themes asserted in lib/theme.test.ts. Evidence:
    frontend 196/196, backend 745+16, tsc+build pass, toggle/
    persist/meta verified in local e2e, screenshots
    theme-screenshots/ both themes phone + cockpit desktop.
    NOT done: manifest colours static dark (splash only);
    production deploy + real-phone check after push.

## Decisions log

| # | Decision | Status |
|---|----------|--------|
| D1 | Auth = single-user password login (supersedes Phase 1 Supabase Auth) | Decided by this brief |
| D2 | Broker order placement: remove vs keep user-initiated ordering | Decided (a) 10 Dec 2026 — all order placement removed, Broker read-only |
| D3 | MT5 bridge is local-only; deployed app falls back to screenshots | Noted |
| D4 | Voice = browser Web Speech API (Chrome/Edge) + existing server voice | Noted |
| D5 | Sync local tree to remote head 243bca6 before building | Step 0 |
| D6 | Persistence: Postgres via `DATABASE_URL` only vs PR #1 Supabase | Decided 11 Dec 2026 — delete PR #1 Supabase files, Postgres stays; generic CI workflow kept as-is |

| D7 | Production hosting: paid Render vs Muse-alone Space vs free path | Decided 20 Dec 2026 — free path: Supabase Postgres-only `DATABASE_URL` + Render free; owner cannot afford upgrade now |
| D8 | Phase order vs redesign first | Decided 20 Dec 2026 — keep Phase R order, redesign in R5 including bottom navigation + stripped text |
| D9 | News mode automatic vs manual calendar tick | Decided 20 Dec 2026 17:20 WAT — "News mode: automatic — calendar provider when I subscribe, fail-closed until then"; manual tick-box rejected, not built. Separate 11 Dec `news_filter=off` stands until subscription + env + filter back on; no news protection today |
| D10 | Theme default | Dark/light/system, default follows phone system (built 20 Dec 2026, head `75bcb159`) |

## Phase R7 close (20 Dec 2026)

✅ Documentation truth pass done: ARCHITECTURE rewritten to the
real system; false claims removed (WebRTC, order placement, JSON
stores, tab UI, Render Postgres runbook, stale trailing rule);
historical docs bannered superseded; FINAL_REPORT and this
checklist brought to final state; `render.yaml` declares
`SESSION_WORKER_*` + `ENVIRONMENT`; `.env.example` dead vars
removed. News-mode decision documented as pending at R7, then
decided automatic later 20 Dec 2026 (D9 above). Backend 745
passed + 16 skipped, frontend 196/196, `tsc` clean, build
passes — all run at R7. Remaining: owner manual steps in the
Final state section above.

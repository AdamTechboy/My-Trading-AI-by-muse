# Trading AI — frontend

Next.js + TypeScript app. Phase 1 built the Strategy and Risk calc
tabs; Phase 2 built the Analyse tab; Phase 3 built the Trade plans
tab; Phase 4 built the Monitoring tab; Phase 5 built the Voice tab
and the notifications panel inside Monitoring. Journal and
Performance are placeholders until Phase 6.

## Run

```bash
npm install
npm run dev
```

Then open http://localhost:3000.

The backend must be running for the Analyse, Strategy, Risk calc
and Trade plans tabs to work — they call the FastAPI backend for
everything. Start it with:

```bash
cd ../backend
uvicorn main:app --reload
```

If the backend is not reachable, the tabs show a clear on-screen
message with the backend URL and the command to start it. They do not
crash.

## Backend URL — /api proxy (Phase R1, first-party cookies)

By default the browser calls `/api/*` on this app's own origin and
Next.js rewrites (`next.config.mjs`) proxy to the backend, so the
session cookie is first-party and `SameSite=Lax` works in
production (Safari/Brave/strict-Chrome third-party-cookie blocking
no longer breaks login).

- **Production (Vercel):** set server-only
  `BACKEND_ORIGIN=https://my-trading-ai-by-muse.onrender.com` and
  leave `NEXT_PUBLIC_API_URL` **unset** (if set, the browser
  bypasses the proxy and cookies are third-party again). A
  production build/start without `BACKEND_ORIGIN` fails with a
  clear error — it never silently proxies to localhost.
- **Local dev (default):** nothing to set; the rewrite proxies to
  `http://localhost:8000` (override with `BACKEND_ORIGIN`).
- **Direct-API mode (local dev escape hatch):** set
  `NEXT_PUBLIC_API_URL=http://localhost:8000` in `.env.local` and
  the browser calls the backend cross-origin as before R1
  (backend CORS applies; over HTTPS that mode needs
  `COOKIE_SAMESITE=None`).

Never put secrets in this frontend — API keys stay on the server.
`BACKEND_ORIGIN` is not a secret, but it is server-only by design:
that is what makes the cookie first-party.

## What is here

- `app/page.tsx` — eight-tab shell: Analyse, Strategy, Risk calc,
  Trade plans, Monitoring, Voice, Journal, Performance. The active tab state lives
  here. Creating a trade plan from an approved analysis switches to
  the Trade plans tab with the new plan open.
- `components/AnalyseTab.tsx` — chart screenshot upload (file input
  and drag-and-drop, in-browser preview), analysis against the active
  plan via `POST /analysis/screenshot`, and a results panel with the
  verdict, per-rule checklist, levels, engine numbers and vetoes. If
  the backend has no vision provider configured (HTTP 503) it says so
  plainly instead of showing a fake verdict. Recent analyses are
  listed from `GET /analyses`. An approved BUY/SELL result has a
  **Create trade plan** button that calls `POST /trade-plans` with
  the analysis id and the same balance and risk % the analysis used.
- `components/TradePlansTab.tsx` — executable trade plans: a list
  (direction, instrument, RR, status), a detail view (levels, engine
  numbers, invalidation, management rules, status history), status
  actions (activate, mark managed, close with an outcome in R),
  delete, and a manual create form. All numbers come from the
  backend; the frontend computes none.
- `components/MonitoringTab.tsx` — the live monitoring loop: start a
  session (plan, optional linked trade plan, instrument, timeframe,
  simulated or live feed), the current state badge and instruction
  (with the rule that triggered it), the WAITING panel (what is
  missing, what it is watching for, what would kill the setup),
  levels and engine numbers once confirmed, a tick form (price from
  the feed when blank, per-rule checkboxes, direction, levels, HTF
  bias, invalidation, or pull the observation from a screenshot
  analysis), confirm / decline / reset / stop actions, and the
  append-only instruction log. Simulated prices are labelled as
  simulation, plainly. All numbers come from the backend; the
  frontend computes none. The notifications panel (below) sits at the
  bottom of this tab.
- `components/VoiceTab.tsx` — push-to-talk voice: start a voice
  session (optional linked monitoring session, recording opt-in with
  a clearly visible RECORDING ON / off indicator), hold-to-talk
  recording (MediaRecorder, webm/opus), the transcript of trader +
  assistant turns, playback of the assistant's audio reply, quick
  command buttons for the four known commands, and a “speak this
  instruction” action per assistant turn. If the backend is
  unreachable or the voice provider is not configured (HTTP 503) it
  says so plainly instead of showing a fake transcript. End and
  delete (delete removes the transcript, recordings and journal link).
- `components/NotificationsPanel.tsx` — in-app notifications:
  newest-first list with read/unread state, mark-read and mark-all
  read actions, and the related session / plan / analysis id shown
  for each notification. Self-contained: it fetches and refreshes
  from `GET /notifications` on its own.
- `components/StrategyTab.tsx` — create, edit, delete and activate
  trading plans. Form defaults are the brief's example plan (scalping,
  Forex, 15M/5M, market structure + liquidity + order blocks).
- `components/RiskCalcTab.tsx` — risk calculator wired to the active
  plan. It shows the active plan's minimum RR and maximum risk, sends
  the inputs to `POST /risk/calculate`, and displays the engine's
  approval or vetoes.
- `lib/api.ts` — typed API client. All risk numbers come from the
  backend (`backend/risk_engine.py`); the frontend computes no risk
  figures of its own.
- `app/layout.tsx` — root layout.

## Installable PWA

The frontend is an installable PWA ("Muse AI — Trading
Intelligence", standalone display, deep-navy theme). Open the
deployed HTTPS site in Android Chrome and tap **Install app** (or
Chrome menu ⋮ → "Install app" / "Add to Home screen"); on iOS
Safari use Share → "Add to Home Screen". Log in once inside the
installed app; the session cookie then works as usual.

- `app/manifest.ts` + `lib/pwa.ts` — manifest fields and the pure
  install/cache-rule logic (unit-tested in `lib/pwa.test.ts`).
- `app/icons/[variant]/route.tsx` — 192/512/maskable-512/180 PNG
  icons generated at request time from a text source (the repo push
  mechanism cannot carry binary icon files).
- `public/sw.js` — service worker. **Hard safety rule:** static
  shell assets only are cached; API calls, prices, instructions,
  scorecard, journal and broker data are network-only, never served
  from cache. Offline navigations show `public/offline.html`
  ("do not trade on this screen"), never a stale instruction.
  No background sync or request replay. A new version prompts
  before taking over.
- `components/PwaManager.tsx` — registration, update prompt,
  offline banner, install action (native prompt where available,
  manual steps otherwise, dismissible, hidden when standalone).

## What is not here yet

- The Journal and Performance tabs (Phase 6).
- WebRTC screen share and live voice (later phases). The Voice tab is
  HTTP-based push-to-talk, not a live voice call, and the Monitoring
  tab works from ticks, not from a live screen share.

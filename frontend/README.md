# Trading AI — frontend

Next.js + TypeScript app. Phase 1 built the Strategy and Risk calc
tabs; Phase 2 built the Analyse tab. Journal and Performance are
placeholders until Phase 6.

## Run

```bash
npm install
npm run dev
```

Then open http://localhost:3000.

The backend must be running for the Analyse, Strategy and Risk calc
tabs to work — they call the FastAPI backend for everything. Start it
with:

```bash
cd ../backend
uvicorn main:app --reload
```

If the backend is not reachable, the tabs show a clear on-screen
message with the backend URL and the command to start it. They do not
crash.

## Backend URL

Set `NEXT_PUBLIC_API_URL` in `.env.local` to point at the backend:

```bash
NEXT_PUBLIC_API_URL=http://localhost:8000
```

It defaults to `http://localhost:8000` when unset. Never put secrets
in this frontend — API keys stay on the server.

## What is here

- `app/page.tsx` — five-tab shell: Analyse, Strategy, Risk calc,
  Journal, Performance. The active tab state lives here.
- `components/AnalyseTab.tsx` — chart screenshot upload (file input
  and drag-and-drop, in-browser preview), analysis against the active
  plan via `POST /analysis/screenshot`, and a results panel with the
  verdict, per-rule checklist, levels, engine numbers and vetoes. If
  the backend has no vision provider configured (HTTP 503) it says so
  plainly instead of showing a fake verdict. Recent analyses are
  listed from `GET /analyses`.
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

## What is not here yet

- The Journal and Performance tabs (Phase 6).
- Supabase auth and data fetching.
- WebRTC screen share and voice (Phases 4–5).

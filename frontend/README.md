# Trading AI — frontend

Minimal runnable Next.js + TypeScript shell. This is a starting point,
not the finished UI.

## Run

```bash
npm install
npm run dev
```

Then open http://localhost:3000.

## What is here

- `app/page.tsx` — placeholder home page describing the five tabs:
  Analyse, Strategy, Risk calc, Journal, Performance.
- `app/layout.tsx` — root layout.
- `package.json`, `tsconfig.json` — Next.js 15 + React 19 + TypeScript.

## What is not here yet

- The real tab UIs (Phase 1–3 work).
- API calls to the FastAPI backend (`backend/`).
- Supabase auth and data fetching.
- WebRTC screen share and voice (Phases 4–5).

Set `NEXT_PUBLIC_API_URL` to point at the backend when the API client
is added. Never put secrets in this frontend — API keys stay on the
server.

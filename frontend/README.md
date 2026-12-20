# Trading AI — frontend

Next.js 15 + React 19 + TypeScript. Phone-app shell with bottom
navigation, real routes, dark / light / system theme, installable
PWA. It never places orders; it displays backend verdicts, reasons
and risk numbers exactly as computed server-side.

## Routes

| Route | Contents |
|---|---|
| `/` | Redirect to `/cockpit`; legacy `?tab=` maps to its route |
| `/cockpit` | Analyse / Live / Voice segments + Risk chip; status banner, capture (upload/paste, screen share, recording), exact-candle chart with engine overlays, Why column, sticky controls, SSE event feed, worker status |
| `/plans`, `/plans/[id]` | Plan rules and setups (Plan / Setup / Trade terms) |
| `/journal`, `/journal/[id]` | Closed-trade journal |
| `/review` | Scorecard / Performance / Backtest |
| `/settings` | Data sources and health, kill switch, AI spend, provider self-test, read-only broker account, notifications, theme, log out |
| `/tools/risk` | Risk calculator |
| `/login` | Single-user password login |

Phone bottom bar: Cockpit, Plans, Journal, Review, Settings
(icons + labels, safe-area padding). Desktop: sidebar equivalent.
Deep links, back button and refresh preserve location. The
authenticated shell checks `/api/auth/me` once; a 401 anywhere
redirects to `/login`; logout is reachable from the top bar,
sidebar and Settings.

## API access — first-party proxy (Phase R1)

Production: the browser calls `/api/*` on the frontend origin;
`next.config.mjs` rewrites to `${BACKEND_ORIGIN}/:path*`.
`BACKEND_ORIGIN` is server-only and required in production —
build/start fails loudly without it; in dev it defaults to
`http://localhost:8000`. The session cookie is therefore
first-party (`HttpOnly; SameSite=Lax; Secure`).

`NEXT_PUBLIC_API_URL` switches to direct cross-origin API calls
for local development only. **It must be unset on Vercel**: with it
set, the browser bypasses the proxy and logout does not stick
under `SameSite=Lax` (observed live 20 Dec 2026).

Live session state arrives over SSE (`EventSource` on
`/api/monitoring/sessions/{id}/events`) with a polling fallback
that reads server state only. Screen-share frames are captured
with `getDisplayMedia` and submitted over HTTPS to the idempotent
frame endpoint. There is no WebRTC. Session recording
(screen + mic, `.webm`) stays in the browser and is never
uploaded.

## Theme

Dark / Light / System preference in localStorage
(`muse-ai-theme`), default follows the phone system, pre-paint
init script in the root layout prevents flash and sets the
theme-color meta. Quick toggle in the top bar and on `/login`;
segmented control in Settings. Status colours are always
text-labelled in both themes; WCAG AA contrast is asserted in
`lib/theme.test.ts`. The chart rebuilds on theme change.

## Chart

TradingView Lightweight Charts (`lightweight-charts` ^5.4.0),
dynamically imported client-only (`components/SetupChart.tsx`,
overlay mapping in `lib/chart-overlays.ts`). Attribution logo and
printed attribution line are kept, including in PNG export.
Overlays come only from engine facts; screenshot-only mode shows
an honest empty state, never fake candles. Prices use the shared
formatter (`lib/price-format.ts`, trailing zeros preserved).

## PWA

Manifest `start_url` `/cockpit`, standalone, portrait, icons
generated at request time (`app/icons/[variant]`). Service worker
(`public/sw.js`, cache `muse-ai-v4`) caches the app shell and
static assets only; `/api/*` and all trading data are
network-only; navigations are network-first with an honest
offline page. Updates wait for the user's prompt. Real-phone
install from the deployed site is an open manual check.

## Run and test

```bash
npm install
npm run dev        # BACKEND_ORIGIN defaults to localhost:8000
npm test           # node --test over lib/*.test.ts
npx tsc --noEmit
BACKEND_ORIGIN=https://example.invalid npm run build
```

No secrets belong in the frontend. The only browser-visible API
variable is `NEXT_PUBLIC_API_URL` (local dev only, unset in
production).

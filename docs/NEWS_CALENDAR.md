# News / economic-calendar guard (audit fix Step 3)

Deterministic backend code (`backend/news_calendar.py`), never the
model. Around a qualifying scheduled release, a blackout window
opens: a new ENTER downgrades to WAIT with the event name and time
in the instruction; an open trade gets a warning, never a forced
exit. The guard composes with the existing hard guards / engine
veto and only ever downgrades — a WAIT is never upgraded.

## Provider check — no free tier covers the calendar

Confirmed 11 Dec 2026 from the providers' own pricing pages:

| Provider | Free tier | Economic calendar on free? | Cheapest tier with calendar |
|---|---|---|---|
| Finnhub | $0, 60 API calls/min, personal use | **No** — Economic Calendar is blank on the Free column of https://finnhub.io/pricing | Economic-1: **$50/month billed quarterly**, 150 calls/min, 10 years of calendar (https://www.finnhub.io/pricing-economic-data-api) |
| Financial Modeling Prep (FMP) | Basic $0, 250 calls/day, 500MB/30 days | **No** — "Economic Data Releases Calendar (Basic): Not included" on https://site.financialmodelingprep.com/pricing-plans | Starter: **$29/month** ($19/month billed yearly), 300 calls/min, calendar range up to 1 year (same page) |

Conclusion: neither free tier actually covers the economic
calendar endpoint, so no live adapter is faked. The repo ships:

- the provider interface (`CalendarProvider`) and guard logic,
- a real FMP adapter (`FmpCalendarProvider`, the cheaper unlock)
  against `GET https://financialmodelingprep.com/stable/economic-calendar`
  (`from`/`to` YYYY-MM-DD UTC + `apikey`; the legacy
  `api/v3/economic_calendar` endpoint was retired 2025-08-31),
  with parsing proven against recorded-shape fixtures in
  `backend/test_news_calendar.py` (no live calls in tests),
- a recorded-fixture adapter for tests,
- fail-closed behaviour until a key exists (below).

**Live verification is Not done** (checklist): it needs a paid
FMP Starter (or Finnhub Economic-1) key. A free FMP Basic key
will return HTTP 402 on the calendar endpoint; the adapter
surfaces that as `provider_down` with the reason named — never
as an empty calendar.

## Configuration (server env only)

```
CALENDAR_PROVIDER=fmp
CALENDAR_API_KEY=<your paid FMP key>   # Render env / backend .env, never committed
```

No key in the repo, client, or fixtures; `.env.example` carries
placeholders only.

## Fail-safe (fail closed)

- `unconfigured` — no `CALENDAR_API_KEY`, or an unknown
  `CALENDAR_PROVIDER`.
- `provider_down` — configured, but the call failed (network,
  HTTP error, 401/402/403 = plan without calendar access).
- `unmappable` — instrument cannot be mapped to currencies.
- `blackout` — inside a qualifying event's window.
- `ok` / `off` — clear, or the plan disabled the guard.

In `unconfigured` / `provider_down` / `unmappable` / `blackout`,
new ENTERs are blocked (WAIT, reason named) unless the plan sets
`news_filter=off`. The Monitoring "Upcoming events" panel shows
"news data unavailable" with unconfigured vs provider-down
worded distinctly. Open trades only ever get a warning.

## Plan fields (additive, persisted via the Postgres store layer)

| Field | Default | Meaning |
|---|---|---|
| `news_filter` | `"on"` | `"off"` disables the guard entirely |
| `news_blackout_minutes_before` | `30` | window opens this long before the release |
| `news_blackout_minutes_after` | `15` | window closes this long after |
| `news_min_impact` | `"high"` | `high` / `medium` / `low` minimum impact |

Window maths: an event at T (UTC) blocks the inclusive interval
[T − before, T + after]. Event times are UTC end to end; the UI
renders Africa/Lagos (WAT).

## Instrument → currencies

EURUSD / EUR/USD / EUR_USD → EUR+USD; GBP/JPY → GBP+JPY;
XAUUSD → USD; US30/NAS100/SPX500 → USD; GER40 → EUR; UK100 →
GBP; BTCUSD → USD; broker suffixes (EURUSDm, EURUSD.pro) are
stripped. Anything else fails clearly (`unmappable`, fail
closed) rather than guessing.

## Cache

One provider response covers yesterday through +7 days and is
cached in-process for 1 hour (`CACHE_TTL_SECONDS = 3600`):
at most ~24 provider calls/day, far inside FMP Starter's
300 calls/min (and Finnhub Economic-1's 150 calls/min). The
monitoring loop therefore never hammers the provider per tick.

## Where the guard runs

- `analysis.apply_hard_guards` — ENTER_BUY/SELL → WAIT;
  GET_READY keeps its status with the blackout named; open
  trade → warning reason only. Analysis responses gain an
  additive `news` object.
- `monitoring.advance` — WAITING cannot reach CONFIRMATION in a
  blackout; an open CONFIRMATION is withdrawn to WAITING;
  IN_TRADE/MANAGING get the warning appended, state unchanged.
- `POST /monitoring/sessions/{id}/confirm-entry` and
  `took-trade` (from CONFIRMATION) re-check at entry time: 409
  WAIT while blocked.
- `GET /news/events?instrument=EUR/USD` — status, blackout
  event, upcoming events (UTC), plan window; feeds the
  cockpit Live segment.

## Unlocking live data (user-side)

1. Subscribe to FMP Starter ($29/month, or $19/month billed
   yearly) — or Finnhub Economic-1 ($50/month quarterly) and
   ask for a Finnhub adapter behind the same interface.
2. Set `CALENDAR_PROVIDER=fmp` and `CALENDAR_API_KEY` in the
   Render backend environment (and `backend/.env` locally).
3. Verify: `GET /news/events?instrument=EUR/USD` returns
   `status: "ok"` (or `"blackout"`) with real upcoming events;
   compare one event time against the provider's calendar.
   Until that check passes, live calendar data stays Not done.

## News mode — decided: automatic (20 Dec 2026)

**Decision, 20 Dec 2026 17:20 WAT** (owner tapped option
verbatim): "News mode: automatic — calendar provider when I
subscribe, fail-closed until then". This resolves the Phase R
news-filter decision. Manual tick-box mode ("I checked the
economic calendar") was rejected and is **not to be built**.

Two separate things, do not conflate them:

- **News mode = automatic.** When a calendar provider is
  subscribed and configured (`CALENDAR_PROVIDER=fmp` +
  `CALENDAR_API_KEY`), the guard runs automatically. Until then
  it is fail-closed: calendar unconfigured/provider-down/
  unmappable blocks new entries unless the plan sets
  `news_filter=off`. The UI states this plainly today
  (`frontend/lib/news-calendar.ts`: "News data unavailable —
  calendar not configured… New entries are blocked unless the
  plan sets news_filter=off").
- **Recorded 11 Dec 2026 (separate choice):** no calendar
  subscription yet; `news_filter=off` on the owner's plan, so
  entries run with no news protection by conscious choice until
  he subscribes, sets the env vars, and turns the filter back
  on. Applying `news_filter=off` on the deployed plan is still
  an open manual step. **No news protection exists today** —
  automatic mode is the chosen design, not a live guard, until
  that subscription + configuration + filter-on sequence is
  done.

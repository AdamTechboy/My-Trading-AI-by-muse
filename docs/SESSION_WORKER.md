# Server-side session worker (Phase R3)

Before R3 the browser drove monitoring with a 1-second timer and
closing the tab stopped the loop. R3 moves the engine to the server:
sessions advance tab-closed, the browser is a viewer plus an
optional frame-capture source, and reload resumes from server state.

The co-pilot still never places, modifies or cancels orders. Risk
numbers are deterministic backend maths, guards/vetoes override the
AI, and WAIT is the answer when a setup is unconfirmed.

## How it works

An asyncio task started in the FastAPI lifespan
(`backend/session_worker.py`) wakes every
`SESSION_WORKER_TICK_SECONDS` (default **15**) and processes every
active session (not stopped, not paused, not IDLE):

1. **Lease** the session (below) so two instances never
   double-process.
2. Fetch closed candles server-side: OANDA read-only feed when
   configured, else the generic feed; simulated sessions use the
   labelled simulated feed. The MT5 bridge lives on the trader's PC
   and the deployed backend cannot reach it (Decision D3), so bridge
   candles still arrive only with a browser frame — server-side
   bridge polling is **Not done** for that reason.
3. Run the deterministic structure engine and diff successive
   snapshots into market events (`backend/session_events.py`). The
   first snapshot is a baseline and emits nothing, so starting the
   worker never fires stale events or a paid analysis.
4. Record events on the session (capped at 50) and push them to the
   browser over SSE.
5. On a burst of qualifying events, run **one** throttled analysis
   through the same guarded pipeline as HTTP analysis: daily cost
   cap checked before the call, strict structured parse, hard
   guards + news guard + kill switch override the model, second
   opinion when configured. There is no screenshot server-side; the
   prompt carries measured structure facts and says so, requiring
   WAIT when the facts do not confirm the plan's conditions.
6. Advance the state machine through the shared
   `services/tick_service.apply_tick` — the exact code path the HTTP
   tick/frame endpoints use, so kill switch, daily-loss limit and
   news guard are enforced identically. Open-trade management ticks
   on new closed bars, or immediately when price breaches a
   stop/target/breakeven trigger.

Worker errors never crash the API; one bad session never stops the
others. Shutdown is graceful (signal + bounded wait).

### No feed = honest waiting

Production currently has no OANDA/feed keys configured, so a live
session's worker status is `waiting_no_feed` with the reason named.
Candles, prices and events are never fabricated. Simulated sessions
advance on the labelled simulated feed.

### Provider failure = WAIT + backoff

A provider error (for example HTTP 429 `credit_balance_exhausted`)
records a WAIT instruction with the reason and backs off
exponentially: 60s, 120s, 240s … capped at 900s. No retry storm, no
invented verdict. The daily cost cap likewise yields
`wait_cost_cap` before any call is made.

## Lease design

With `DATABASE_URL` set, the per-session lease is a Postgres session
advisory lock — `pg_try_advisory_lock(727273, crc32(session_id))` —
held on a dedicated connection for one session tick. Chosen over a
lease-row with heartbeat/expiry because it gives exact mutual
exclusion across instances, auto-releases if the process or
connection dies, needs no heartbeat tuning and no schema migration.
It requires the **session-mode pooler** (port 5432), the same
requirement migrations already impose; never the transaction pooler
(6543), which breaks session advisory locks.

Without a database (dev/tests, in-memory stores) an in-process lock
registry gives the same guarantee within the one process that owns
the data.

Known limit, pre-existing: stores cache collections in memory and
save whole collections, so running two backend instances against
one database can still clobber each other's HTTP writes. The lease
prevents worker double-processing (double spend/transitions); it
does not make multi-instance HTTP safe. Production runs one Render
instance.

## Event catalogue

| Event | Source | Threshold | Analysis? |
|---|---|---|---|
| `liquidity_sweep` | structure engine | wick beyond prior swing, close back inside | qualifying |
| `bos` | structure engine | body close beyond swing, with trend | qualifying |
| `choch` | structure engine | first body close against trend (CHoCH/MSS) | qualifying |
| `fvg_formed` | structure engine | 3-candle fair value gap opens | qualifying |
| `order_block_tapped` | structure engine | later bar returns into OB zone (touches increase) | qualifying |
| `tick_volume_spike` | candle statistic | latest bar volume z-score **> 2** vs previous **50** bars; labelled **"tick volume (broker)"** — tick count, not traded volume; bars without volume produce no event | qualifying |
| `atr_expansion` | candle statistic | ATR(14) now **>= 1.5x** ATR(14) 14 bars ago | qualifying |
| `fvg_filled` | structure diff | FVG gone AND close through its far edge (window slide alone is not a fill) | informational |
| `killzone_start` | clock (rulebook, NY time) | entering London 02:00–05:00, NY AM 07:00–10:00, silver bullets 03–04 / 10–11 / 14–15 | informational |
| `news_approaching` | news guard upcoming list | plan-minimum-impact event for the instrument's currencies within the plan's blackout-before window (default 30 min) | informational; the guard itself blocks entries in the blackout |

Every event carries type, instrument, timeframe, timestamp, price
(from the engine/candles), a human reason, and a server sequence
number. Statistic detectors fire once per closed bar, not per poll.

**Throttle:** one analysis per burst window,
`SESSION_WORKER_ANALYSIS_THROTTLE_SECONDS` (default **120**).
Qualifying events inside the window accumulate as pending and the
whole burst produces exactly one analysis when the window opens.
Informational events never spend AI credit.

## Frame endpoint (replaces the two-call capture path)

`POST /monitoring/sessions/{id}/frame` — multipart `files` (one live
frame, or live + timeframe snapshots with `timeframes` /
`age_seconds` / `live_timeframe`), `client_timestamp` (ISO-8601,
required), `idempotency_key` (optional; default is client timestamp
+ SHA-256 of the frame bytes), optional `candles_json`.

It analyses and advances the session in one call, returning
`{analysis, session, verdict, status, transition, duplicate,
idempotency_key, frame_hash}`. Auth, analysis rate limit, cost cap
and kill switch are exactly the screenshot path's (shared code). A
duplicate key returns the recorded analysis/transition with
`duplicate: true` — no second provider call, spend or transition. A
crash between analysis and tick resumes from the recorded analysis.
Frame outcomes are kept on the session (last 20).

Deprecated wrappers, delegating to the same services until removed:
`POST /monitoring/sessions/{id}/tick` (`deprecated` in OpenAPI +
`Deprecation: true` header) and session-bound
`POST /analysis/screenshot` / `/analysis/multi-timeframe`
(`Deprecation: true` header when `monitoring_session_id` is given;
standalone Analyse-segment use in /cockpit remains supported).

## SSE

`GET /monitoring/sessions/{id}/events` — auth-gated; the first-party
cookie rides the `/api` proxy and EventSource sends same-origin
cookies. Snapshot on connect (full session + event feed), then
`session_event` and `session` frames as the worker writes, heartbeat
comment every 15s, `Last-Event-ID` resume by event sequence (the
snapshot always re-syncs, so a missed event cannot leave stale
instructions). `?snapshot_only=true` returns snapshot + heartbeat
and closes (connectivity probe).

The service worker treats `/api/` as network-only, so the stream is
never cached. The Live segment in /cockpit subscribes with EventSource and
falls back to 5-second polling reads if SSE errors; polling only
reads server state, it never drives ticks. The screen-share timer
now only paces optional frame capture.

**Proxy limits, honestly:** Vercel external rewrites are not a
purpose-built SSE proxy. Long-lived streams can be buffered or cut
by platform timeouts (the R1 note already flags ~120s rewrite
timeout risk on a sleeping free Render instance), and a cut stream
is exactly what the heartbeat + snapshot-on-reconnect + polling
fallback are for. Treat SSE as best-effort live push over a
correct-by-snapshot design, not as a guaranteed channel. This has
not been proven live through Vercel yet.

## Free-tier limits (known, accepted)

Always-on needs a paid Render instance (~$7/mo). Techboy cannot
afford that now, so **nothing is upgraded** and the limit is stated
plainly: on Render free the instance sleeps after ~15 minutes idle
and the worker stops with it — sessions do not advance while the
instance sleeps. On wake (~1 minute cold start) the worker resumes
from persisted session state (baseline structure, throttle and
backoff bookkeeping are on the session document). Tab-closed
continuation is therefore real while the instance is awake, and
paused — not lost — while it sleeps.

## Environment variables

| Name | Default | Meaning |
|---|---|---|
| `SESSION_WORKER_ENABLED` | on | `false`/`0`/`off`/`no` disables the worker task |
| `SESSION_WORKER_TICK_SECONDS` | `15` | poll interval, clamped 2–300 |
| `SESSION_WORKER_ANALYSIS_THROTTLE_SECONDS` | `120` | one analysis per burst window, clamped 0–3600 |

Feed/provider/news/cost-cap variables are unchanged
(`OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, `CALENDAR_*`,
`AI_DAILY_COST_CAP`, `TRADING_KILL_SWITCH`, …).

## Log lines

One structured line per session per cycle, e.g.:

```
session_worker started interval=15s analysis_throttle=120s
session_worker session=<id> status=watching events=none transition=WATCHING->WATCHING analysis=none price=1.091 source=oanda reason=no qualifying event
session_worker session=<id> status=analysed events=bos,fvg_formed transition=WATCHING->WAITING analysis=<id> price=1.0902 source=oanda reason=event analysis <id>: WAIT (bos, fvg_formed)
session_worker session=<id> status=waiting_no_feed events=none transition=WATCHING->WATCHING analysis=none price=none source=none reason=WAIT — no server candle source configured. ...
session_worker session=<id> status=wait_provider_backoff ... reason=WAIT — provider failed: ... 429 ...; backoff 60s
```

Tab-closed proof: start a session, close the tab, and watch these
lines continue in the Render logs with `transition=` changes and
event types as structure forms.

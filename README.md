# Trading AI

A personal AI trading assistant. It reads a trader's live chart, checks the
market against the trader's own saved trading plan, and gives clear
instructions — including telling the trader to wait when the setup is not
there yet.

It is **not** a signal seller, **not** a guaranteed-profit system, and **not**
financial advice.

## What it does

- **Reads the screen** — TradingView, MetaTrader 5, or any trading platform
  the trader shares. The AI analyses the live chart top-down, from higher
  timeframes down to lower ones.
- **Checks the trader's own rules** — every setup is judged against a saved
  trading plan: strategy (ICT, SMC, and others), risk-to-reward, maximum
  account risk, maximum trades per day.
- **Calculates risk deterministically** — entry, stop loss, take profit,
  position size and risk-to-reward are computed by code, never guessed by
  the AI. If the numbers fail the plan, the setup is vetoed.
- **Monitors continuously** — after a "wait", the AI keeps watching and
  speaks up when confirmation appears. After a BUY/SELL instruction, it
  keeps monitoring and instructs the trader on what to do next: hold, move
  the stop loss, take partial profit, or exit.
- **Says "no trade"** — when conditions are incomplete, the assistant
  refuses the setup. Knowing when not to trade is the core discipline.
- **Voice-to-voice** — the trader talks to the AI and the AI talks back.
  Sessions can be recorded (audio + transcript) and linked to journal
  entries.
- **Trade journal + performance dashboard** — every analysed setup and its
  outcome is recorded. Performance is measured from the trader's own
  logged trades only.

## Honest disclaimers — read these first

- **No guaranteed win rate.** No system — AI or human — can guarantee a
  win rate or profitable trades. Any claim otherwise is false. This product
  must never be marketed with a promised win rate.
- **Paper trading and backtesting before any real money.** Do not trade
  live capital with this assistant until it has been backtested, paper
  traded, latency tested, and checked against false signals.
- **This is not financial advice.** The assistant analyses charts against
  the trader's own rules; it does not advise anyone else what to buy or
  sell.
- **Selling signals or advice to the public may be regulated.** Before
  taking money from users for trading signals, analysis, or advice, check
  the financial-advice and licensing rules in every jurisdiction where
  users live.
- **TradingView terms.** TradingView's terms restrict automated extraction
  and machine-driven processing of its chart content and market data
  without appropriate authorisation. This product's data foundation is an
  authorised broker or licensed market-data feed, with screen analysis as
  an additional visual input — it is not built around scraping TradingView.

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full system design.

| Layer | Technology |
| --- | --- |
| Frontend | Next.js + TypeScript |
| Backend | Python + FastAPI |
| Database | Supabase (Postgres) |
| AI vision | Multimodal vision model |
| Live communication | WebRTC |
| Market data | Licensed broker / exchange API |
| Chart analysis | Python |
| Risk calculations | Deterministic Python engine (`backend/risk_engine.py`) |
| Deployment | Vercel (frontend) + Render (backend) |

## The 7 phases

| Phase | What | Status |
| --- | --- | --- |
| 1 | Trading strategy configuration | ✅ Built — strategy API + JSON store + frontend Strategy and Risk calc tabs |
| 2 | Chart screenshot analysis | ✅ Built — vision read against the active plan, engine-validated verdict, frontend Analyse tab |
| 3 | Automated entry, SL, TP and RR calculations | ✅ Built — approved setups become executable trade plans with management rules and a lifecycle; engine wired to the active plan in Phase 1 and to screenshot analysis in Phase 2 |
| 4 | Live screen-sharing and continuous analysis | ✅ Built — monitoring loop state machine + price feed (simulated, labelled, or live via FEED_API_KEY) + frontend Monitoring tab. Live screen-sharing/WebRTC frame sampling is later work, not faked here; broker execution arrived in Phase 7 (paper by default, live gated) |
| 5 | Voice interaction and notifications | ✅ Built — HTTP-based voice (browser recording + provider STT/TTS) with a grounded command handler, safety rule, opt-in recording, and in-app notifications for monitoring events and analysis verdicts; frontend Voice tab + notifications panel in Monitoring. Full WebRTC live voice/screen-sharing is a later phase, not faked here |
| 6 | Backtesting and performance tracking | ✅ Built — deterministic backtest engine (no lookahead, next-bar-open fills, Phase 3 management) + journal as the one record of live trades + performance computed only from logged trades; frontend Journal, Performance and Backtest tabs |
| 7 | Optional broker integration | ✅ Built — broker abstraction (PaperBroker + OANDA v20 practice adapter), execution gate (risk engine re-validates every order, veto = no order), paper default with live gated on credentials + explicit enable + per-order confirmation, frontend Broker tab; OANDA calls not yet verified against a real practice account |

Phases 1–3 first. Do not attempt a fully autonomous real-time trading
agent on day one.

## Phase 1: how strategy enforcement works

1. The trader saves a trading plan on the Strategy tab (or via
   `POST /strategies`): style, market, timeframes, strategy, entry
   conditions, stop-loss rule, minimum risk-to-reward, maximum account
   risk, maximum trades per day.
2. One plan is active at a time. Activate a plan on the Strategy tab
   (`POST /strategies/{id}/activate`).
3. Every risk calculation can name the active plan (`strategy_id`).
   The backend then enforces that plan's minimum RR and maximum
   account risk % instead of the request's own values, and the response
   names the plan in `strategy_enforced`.
4. If the setup breaks the plan — RR below the minimum, risk above
   the cap, or invalid level geometry — the engine vetoes it with a
   reason. A vetoed response must never be presented as a valid trade.

Plans are stored in a JSON file in local dev
(`backend/data/strategies.json` seed + `backend/data/runtime/` writes)
and move to Supabase when the database is connected — see
[backend/README.md](backend/README.md). The API rejects invalid plans:
minimum RR below 1.0, risk above 100%, or empty entry conditions.

## Phase 2: how chart analysis works

1. The trader uploads a chart screenshot (PNG/JPEG, max 10 MB) on
   the Analyse tab, or calls `POST /analysis/screenshot` directly.
2. The backend builds the vision prompt **from the active plan** —
   strategy, entry conditions, stop-loss rule, minimum RR — so the
   model checks the trader's rules, not generic signals. The prompt
   also carries the strategy rulebook from
   [backend/rulebook.py](backend/rulebook.py) (see
   [docs/STRATEGIES.md](docs/STRATEGIES.md)): only the strategies
   the plan selects are injected, the trader's own entry-rules text
   overrides the generic rules, and Fibonacci levels are computed
   by the backend from the swing anchors the model gives — the
   model never invents a level price.
3. The vision model returns strict JSON: instrument, timeframe,
   market structure, zones, a per-rule checklist, a direction
   (BUY / SELL / NONE) and proposed levels. Malformed output is a
   502 — no verdict is produced.
4. If the direction is NONE or any required rule failed, the verdict
   is **NO TRADE** with itemised reasons and `levels: null`.
5. Otherwise the proposed levels go to the deterministic risk engine
   with the plan's minimum RR and maximum risk enforced. If the
   engine vetoes the setup, the verdict is **NO TRADE** — the engine's
   veto always wins over the model's proposal.
6. Every analysis is logged as metadata only (filename, size,
   verdict, checklist, engine numbers) in
   `backend/data/runtime/analyses.json`. The image bytes are never
   stored. `GET /analyses` lists recent analyses.

### Vision provider setup

The provider is any OpenAI-compatible chat-completions endpoint,
configured only by environment variables in the backend's `.env`:

| Variable | Default | What it does |
| --- | --- | --- |
| `OPENAI_API_KEY` | — (required) | API key. Absent → analysis returns HTTP 503 |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Chat-completions endpoint |
| `OPENAI_VISION_MODEL` | `gpt-4o` | Model used for chart reading |

No key is ever committed — see `backend/.env.example` (placeholders
only). **Without a configured provider, analysis refuses to run.**
It returns HTTP 503 with a clear message; it never returns a
fabricated verdict. Tests use a mock provider (`backend/vision_mock.py`)
injected through FastAPI's dependency override, so they need no key.

## Phase 3: how trade plans work

Phases 1–2 already compute the numbers. Phase 3 turns an approved
setup into a complete, saved trade plan — the thing the Phase 4
monitoring loop will act on.

1. On the Analyse tab, an approved BUY/SELL result has a **Create
   trade plan** button (or call `POST /trade-plans` with
   `analysis_id`). A manual plan can also be created from levels on
   the Trade plans tab. Exactly one source — both is a 422.
2. The backend **re-validates the levels** through the deterministic
   risk engine under the enforcing plan's minimum RR and maximum
   risk. A vetoed setup (a NO TRADE analysis, or levels that fail
   the plan's rules) is a 422 — it can never become a plan.
3. The saved plan holds the direction, instrument, timeframe, entry,
   stop loss, take profit (plus an optional TP2 with its own RR),
   the engine numbers (risk/reward pips, RR, risk amount, position
   size), the invalidation level (defaults to the stop loss), and
   deterministic **management rules**:
   - **Breakeven** — at entry ± 1R, move the stop loss to entry.
   - **Partial** — close 50% (configurable) at TP1.
   - **Trailing** — after TP1, move the stop loss to lock in +1R,
     then trail it behind the latest structure. Never further from
     entry.
   - **Exit** — a close beyond the invalidation level ends the
     setup's premise.
4. The plan moves through its lifecycle —
   `planned -> active -> managed -> closed` (active may close
   directly) — on the Trade plans tab or via
   `POST /trade-plans/{id}/status`. Closing records the outcome in
   R (e.g. `+1.5`, `-1.0`); an invalid transition is a 409. Every
   transition is timestamped in `status_history`.

Live monitoring (Phase 4) will act on these plans: watching for the
breakeven trigger, the partial target and the invalidation level as
the market moves.

## Phase 4: how the monitoring loop works

A session watches one instrument and timeframe against one trading
plan, continuously, through the states in
[docs/MONITORING_LOOP.md](docs/MONITORING_LOOP.md):

`WATCHING -> WAITING -> CONFIRMATION -> IN_TRADE -> MANAGING -> EXITED`
(then back to WATCHING for the next setup).

1. Start a session on the Monitoring tab (or `POST
   /monitoring/sessions`): pick a plan, optionally link a trade
   plan, pick the instrument and timeframe, and pick the feed —
   **simulated** (deterministic, labelled `SIMULATED — not live
   market data`) or **live** (requires `FEED_API_KEY` on the
   backend; without it the session refuses with HTTP 503).
2. Feed the loop one tick at a time (`POST
   /monitoring/sessions/{id}/tick`): a price (blank = taken from the
   feed — the simulated feed steps its script or seeded walk
   forward), the per-rule conditions you can see on the chart, the
   direction, proposed levels, HTF bias, invalidation — or pull the
   whole observation from a Phase 2 screenshot analysis. The loop
   re-evaluates from scratch on every tick.
3. **WAITING is where the loop earns its keep.** While WAITING it
   says what is missing, what it is watching for, and what would
   kill the setup — and it never upgrades a partial setup because
   time passed or the move "looks good".
4. When every entry condition is true and the risk engine approves
   the levels, the loop issues the BUY/SELL instruction
   (CONFIRMATION). The trader confirms (→ IN_TRADE, the linked
   trade plan activates, one trade counted toward the daily limit)
   or declines (→ WATCHING, no chasing).
5. While the trade is open, each tick checks the plan's rules in
   order: stop loss hit, close beyond invalidation, second target,
   first target (take the partial, move the stop loss to breakeven),
   +1R reached (move the stop loss to breakeven), otherwise hold.
   The stop loss is never moved further from entry. On exit the
   outcome in R is computed from the exit price, the linked trade
   plan closes with it, and the next tick returns the loop to
   WATCHING.
6. Every instruction is written to the session's append-only log,
   naming the rule that triggered it. A veto always carries a
   reason. The daily trade limit blocks new setups but never
   abandons an open trade.

**What Phase 4 is not:** live screen-sharing over WebRTC (the
frames the loop would sample in live mode) is later work. The loop
works from ticks, and it never executes a trade on its own — the
only execution from a monitoring session is the trader's explicit
confirm with "place a paper order on confirm" ticked (Phase 7,
paper only). Simulated prices are labelled simulation everywhere —
they are never presented as live market data.

## The monitoring loop

The assistant runs a continuous loop, not a one-shot analysis. States:

`IDLE → WATCHING → WAITING → CONFIRMATION → IN_TRADE → MANAGING → EXITED`

- **WAITING** — conditions are only partial. The AI tells the trader to
  wait, and keeps monitoring.
- **CONFIRMATION** — all conditions met. The AI gives the BUY/SELL
  instruction with entry, stop loss and take profit.
- **MANAGING** — while the trade is open, the AI keeps watching and
  instructs: hold, move the stop loss, take partial profit, exit.

Full state machine: [docs/MONITORING_LOOP.md](docs/MONITORING_LOOP.md)

## Strategy library

ICT and SMC are documented first: market structure, liquidity sweeps,
order blocks, fair value gaps, market structure shifts, invalidation
points, and correct Fibonacci usage. New strategies plug into a JSON
registry without code changes.

See [docs/STRATEGIES.md](docs/STRATEGIES.md) and
[backend/strategy_schema.json](backend/strategy_schema.json).

## Phase 5: how voice + notifications work

Voice is the primary interface during live monitoring — the trader
speaks, the assistant answers out loud, and monitoring events become
spoken alerts. This phase is **HTTP-based voice, not WebRTC**: the
browser records audio (MediaRecorder, push-to-talk), the backend
transcribes it (provider STT), the grounded command handler answers
from live state, and the reply is synthesised (provider TTS) and
returned as audio alongside the reply text. Full WebRTC live
voice/screen-sharing is a later phase and is **not faked here**.

### Voice sessions

1. Start a session on the Voice tab (`POST /voice/sessions`),
   optionally linked to a monitoring session. Recording is **off by
   default** — opt-in only — and the session shows a clearly visible
   RECORDING ON / off indicator.
2. Hold the button to talk (`POST /voice/sessions/{id}/turns` —
   multipart audio, webm/mp3/wav/ogg/m4a, max 10 MB), or send a
   quick command as text (`POST /voice/sessions/{id}/commands`).
   `POST /voice/speak` synthesises any instruction text (spoken
   alerts).
3. Every turn returns the transcript, the reply text, and the reply
   audio. The transcript is always kept on the session and shown on
   screen — **voice is never the only record of an instruction**.
4. End a session (`POST /voice/sessions/{id}/end`, idempotent).
   Delete it (`DELETE /voice/sessions/{id}`) and the transcript, the
   recordings and the journal link are deleted; the journal entries
   themselves survive.

### The command handler (grounded, not free-form)

The assistant's reply comes from a small command handler
(`backend/voice_commands.py`) built from live state — the linked
monitoring session, its plan, and its trade plan. It is never a
free-form model answer:

| Command | Reply |
| --- | --- |
| "What are you seeing?" | Bias, key levels, loop state, last price |
| "Why no trade?" | The current veto reason(s), in plain language |
| "What are you waiting for?" | The missing condition(s), what to watch for, what kills the setup |
| "Explain the setup" | The per-rule checklist, levels, risk numbers, vetoes |
| "Pause monitoring" / "Resume monitoring" | Pauses / resumes the linked loop (ticks are refused with a 409 while paused) |
| "Log this trade" / "Mark exit" | Journal actions — creates / closes a journal entry for the open trade |

Unknown speech gets a plain "I didn't understand that" — never an
invented answer.

**Safety rule, tested:** the assistant NEVER accepts a voice command
that increases risk. "Widen my stop", "double my size", "enter now
anyway", "remove the stop loss", "risk more" are refused — the reply
names the rule (the stop loss is fixed by the plan, size comes from
the risk engine, entry needs every condition plus engine approval)
and offers the compliant alternative (change the plan on the Strategy
tab first).

**Honesty rules:** without `OPENAI_API_KEY`, voice turns, commands
and `/voice/speak` return HTTP 503 — never a fabricated transcript
or fake audio. The voice provider shares that key with vision
(`VOICE_STT_MODEL` default `whisper-1`, `VOICE_TTS_MODEL` default
`tts-1`, `VOICE_TTS_VOICE` default `alloy`).

**Recording privacy:** audio files are stored only when recording is
enabled, under `backend/data/runtime/voice/<session_id>/`
(gitignored, local dev). Production storage is the trader's private
Supabase storage bucket (see [docs/VOICE.md](docs/VOICE.md)).

### Notifications

In-app by default, created inline where the events happen — never by
a separate polling job. A notification is raised when a monitoring
tick issues a CONFIRMATION, when it issues a management instruction
(partial, breakeven, stop loss hit, invalidation, TP2), when a
session exits (outcome in R), and when a chart analysis returns a
verdict. A plain "hold" tick is not a notification. The panel inside
the Monitoring tab lists them newest first, with read/unread state,
mark-read actions, and the related session / plan / analysis shown.
`GET /notifications` (`?unread_only=1`), `POST
/notifications/{id}/read`, `POST /notifications/read-all`.

An optional webhook (`NOTIFY_WEBHOOK_URL`) forwards every
notification as JSON. When unset, notifications are in-app only. A
failed webhook delivery is logged and never breaks the request that
produced the notification.

See [docs/VOICE.md](docs/VOICE.md) and
[backend/README.md](backend/README.md).

## Phase 6: how backtesting + performance work

The trader can test a saved plan against history and see honest
performance numbers — computed only from their own logged trades,
never seeded, simulated, or presented as a promise.

**The journal is the one record of every live trade.** Closing a
trade plan, a monitoring session reaching EXITED, and voice "log
this trade" / "mark exit" all write to the same journal
(`GET /journal`, newest first, `?strategy=` and `?instrument=`
filters, `GET /journal/{id}`, `DELETE /journal/{id}`). A close is
recorded once — the loop and the status endpoint both observe it,
and the journal dedupes on the trade plan id. There is no endpoint
to invent a journal entry. The Journal tab lists live trades only:
backtest trades are never shown there.

**Performance (`GET /performance`, the Performance tab) is computed
only from closed live journal entries**: total trades, wins, losses,
win rate, total/average R, average win/loss R, max drawdown in R,
max consecutive losses, per-strategy and per-instrument breakdowns,
and a cumulative-R curve (plain SVG). An empty journal returns all
zeros, an empty curve and the note "no trades logged yet". Backtest
trades are never counted — they live in their own store, and the
filter refuses any entry marked as a backtest.

**The backtest engine (`backend/backtest.py`, the Backtest tab)
replays a saved plan bar by bar over historical candles.**
Structure detection is deterministic code — swing highs/lows,
liquidity sweeps, market structure shifts, displacement, fair value
gaps, order blocks — so the plan's entry conditions can be evaluated
on each bar using only candles up to and including that bar: a
signal never uses a future candle. When all conditions are true,
the engine proposes levels and passes them through the risk engine
under the plan's minimum RR and maximum risk — a veto means no trade
on that bar, and the veto is recorded on the signal. **Fills are at
the next bar's open** (the price the trader could actually have
got), with no slippage or commission modelled. Management follows
the Phase 3 rules: breakeven at +1R, a 50% partial at TP1, exit at
the stop loss, TP or invalidation. Each completed backtest trade
records entry/exit bars, levels, outcome in R and the exit reason.

Candle sources: `"simulated"` (the deterministic simulated feed —
labelled on the run as simulated, never live market data) or
`"live"` (the configured price feed's candles; without
`FEED_API_KEY` the run is refused with a 503, never silently
simulated). **Backtest results describe the tested history only —
past performance is not a promise** — and are labelled as such on
the run record and in the UI.

See [backend/README.md](backend/README.md).

## Phase 7: how broker integration works

The product can place and manage orders through a broker — with the
risk engine as the gate and paper trading as the safe default.

**The broker abstraction (`backend/broker.py`).** One interface,
two implementations, mirroring the feed provider pattern:

- **PaperBroker** — deterministic simulated execution, persisted in
  `backend/data/runtime/broker.json`. Market orders fill immediately
  **at the requested price** (the documented simulation assumption —
  a real market fill is never at a guaranteed price); limit orders
  fill at their limit price only when a price tick crosses them
  (BUY: price at or below the limit; SELL: at or above it). No
  partial fills, no slippage, no commission. Positions track entry,
  stop loss, take profit, last price, unrealised P&L in R, and close
  at the exit price the trader gives. Every paper order and position
  is labelled **PAPER — simulated execution, not a real broker**,
  and the paper account (starting balance `PAPER_ACCOUNT_BALANCE`,
  default $10,000) moves only by realised paper closes.
- **OandaBroker** — an adapter skeleton for the OANDA v20 REST API
  on the practice host (`api-fxpractice.oanda.com`), configured only
  by `OANDA_API_KEY` and `OANDA_ACCOUNT_ID`. It maps the interface
  onto the real v20 calls (`POST /v3/accounts/{id}/orders`,
  `PUT .../orders/{id}/cancel`, `GET .../orders`,
  `GET .../openPositions`, `PUT .../positions/{instrument}/close`,
  `GET .../summary`); units are base-currency units, signed
  (positive BUY, negative SELL), 1 lot = 100,000 units, and
  instruments are converted (`EUR/USD` ↔ `EUR_USD`).

**Safety rules — non-negotiable, tested:**

- **Paper is the default.** A real order needs ALL of: broker
  credentials configured, live trading explicitly enabled
  (`LIVE_TRADING_ENABLED=true` on the backend), AND the order coming
  from an approved trade plan (or manual levels re-validated the same
  way) with an explicit live-trading confirmation on the order
  itself. A real order attempted without any of those is refused
  with a clear error — never silently downgraded to paper, never
  silently executed live.
- **The risk engine gates every order.** `backend/execution.py`
  re-validates the levels through `risk_engine.calculate_trade`
  under the enforcing plan's minimum RR and maximum account risk
  before anything is placed. A veto means no order, and the veto is
  returned. Position size comes from that calculation, never from
  the request.
- **Nothing auto-executes.** The loop proposes and instructs; an
  order is placed only when the trader asks for it — from the Broker
  tab, or by ticking "place a paper order on confirm" when
  confirming a monitoring CONFIRMATION (paper only, never live from
  a confirm). A tick never places an order.
- **A plan is executed once.** A plan that already has an order
  linked returns that order instead of placing a second one; a
  closed plan cannot be executed again.

**The API (`GET /broker/status`, `POST /broker/orders`,
`GET /broker/orders`, `GET /broker/orders/{id}`,
`POST /broker/orders/{id}/cancel`, `GET /broker/positions`,
`POST /broker/positions/{id}/close`, `GET /broker/account`,
`POST /broker/tick`).** Closing a paper position writes the outcome
in R into the one journal (source `broker_close` — exactly once)
and closes the linked trade plan with it. `POST /broker/tick` feeds
one explicit price tick to the paper broker (fills crossing limit
orders, updates unrealised P&L in R); the monitoring loop never
calls it on its own.

**OANDA practice setup:**

1. Create a practice account at OANDA.
2. In the OANDA Hub, generate a personal access token (Manage API
   Access) and note the account id (format `101-001-1234567-001`).
3. Set `OANDA_API_KEY` and `OANDA_ACCOUNT_ID` in the backend's
   `.env` (placeholders only in `.env.example` — never commit a real
   token).
4. Only when you want real orders to be possible at all, set
   `LIVE_TRADING_ENABLED=true`. Even then, each live order still
   needs its own explicit confirmation in the Broker tab.

**What remains unverified against a real OANDA practice account:**
no live OANDA call has been made from this code yet. The exact v20
response shapes (OANDA returns transactions, not a flat order
object, so the parsing in `OandaBroker.place_order` is the part
most likely to need adjustment), the cancel response shape, the
open-positions shape for a hedged account, and error bodies for
rejected orders (insufficient margin, instrument halted) all need
a live practice run — see the checklist in
[backend/README.md](backend/README.md). Until then, use paper.

## MT5 bridge (Feature 7) — read-only, local-only

A small FastAPI service in `mt5-bridge/` reads candles, account
state, symbol info and open positions from a MetaTrader 5 terminal
on the user's own Windows PC. It binds to 127.0.0.1 only and has GET
routes only — it can never place, modify or close a trade (see
`mt5-bridge/README.md`). The deployed backend cannot reach it; the
frontend calls it directly from the browser when a bridge URL is set
in the Broker page (default `http://127.0.0.1:8001`, stored in
`localStorage`). When the bridge is offline the app falls back to
chart screenshots. Candles use the backend `Candle` field shape, so
the structure engine (Feature 8) and backtest (Feature 12) will
consume them through `getBridgeCandles` in
`frontend/lib/mt5-bridge.ts`.

**Not yet verified live:** the bridge has only been tested against a
mocked MT5 module. A real-terminal check (health, candles, account,
positions, offline fallback) needs the user's Windows PC + MT5.

## Project layout

```text
trading-ai/
├── README.md
├── docs/
│   ├── ARCHITECTURE.md
│   ├── MONITORING_LOOP.md
│   ├── STRATEGIES.md
│   └── VOICE.md
├── backend/            # FastAPI + deterministic risk engine
│   ├── main.py         # health, strategy routes, risk route, analysis routes, trade plan routes, monitoring session routes, voice routes, notification routes, journal + performance + backtest routes, broker routes
│   ├── models.py       # Pydantic models (mirror strategy_schema.json) + trade plan + monitoring session models + voice session + notification models + backtest request model + broker order models
│   ├── store.py        # JSON-file plan store (seed + runtime) + analysis log + trade plan store + monitoring session store + voice session store + notification store + journal store + backtest store + broker store
│   ├── risk_engine.py
│   ├── broker.py       # broker abstraction: PaperBroker (deterministic simulated execution) + OandaBroker (v20 practice adapter skeleton)
│   ├── execution.py    # execution gate: re-validates levels through the risk engine, idempotency, routes paper/live
│   ├── performance.py  # performance metrics as pure functions over the journal (live trades only)
│   ├── backtest.py     # deterministic backtest engine: candle structure detection, signals, next-bar-open fills, Phase 3 management
│   ├── analysis.py     # vision prompt, strict reading parser, rule evaluation
│   ├── vision.py       # vision provider abstraction (OpenAI-compatible)
│   ├── vision_mock.py  # mock provider for tests / offline demos
│   ├── trade_plans.py  # trade plan management rules + status lifecycle
│   ├── monitoring.py   # monitoring loop state machine — states, transitions, vetoes, management
│   ├── feed.py         # price-feed interface + deterministic simulated feed + REST adapter skeleton
│   ├── voice.py        # voice provider abstraction — STT + TTS (OpenAI-compatible)
│   ├── voice_mock.py   # mock voice provider for tests / offline demos
│   ├── voice_commands.py  # grounded voice command handler — replies from live state, risk-increase refusal
│   ├── notifications.py   # notification emit + optional webhook delivery (best-effort)
│   ├── test_risk_engine.py
│   ├── test_strategies.py
│   ├── test_analysis.py
│   ├── test_trade_plans.py
│   ├── test_monitoring.py
│   ├── test_voice.py
│   ├── test_notifications.py
│   ├── test_backtest.py    # backtest engine (scripted candles, exact trades, no-lookahead, vetoes) + journal/performance/backtest API tests
│   ├── test_performance.py # performance metric math on a hand-built journal
│   ├── test_broker.py      # paper broker + broker API tests (fills, limit crossing, vetoes, live refusals, idempotency, position close -> journal + plan close, monitoring confirm place-order)
│   ├── test_execution.py   # execution gate tests (idempotency, vetoes, closed plans, live refusals)
│   ├── test_mt5_bridge.py # read-only bridge tests (mocked MT5): shapes, GET-only route inventory, no trade-writing calls
│   ├── strategy_schema.json
│   ├── data/
│   │   └── strategies.json   # seed: the default plan
│   ├── requirements.txt
│   ├── Dockerfile
│   └── .env.example
├── frontend/           # Next.js + TypeScript
│   ├── app/page.tsx    # ten-tab shell
│   ├── components/
│   │   ├── AnalyseTab.tsx
│   │   ├── StrategyTab.tsx
│   │   ├── RiskCalcTab.tsx
│   │   ├── TradePlansTab.tsx
│   │   ├── MonitoringTab.tsx
│   │   ├── BrokerTab.tsx
│   │   ├── VoiceTab.tsx
│   │   ├── JournalTab.tsx
│   │   ├── PerformanceTab.tsx
│   │   ├── BacktestTab.tsx
│   │   └── NotificationsPanel.tsx
│   └── lib/
│       ├── api.ts      # typed API client (no risk maths here)
│       └── mt5-bridge.ts  # read-only MT5 bridge client (Feature 7): URL in localStorage, offline fallback, getBridgeCandles seam for Features 8/12
├── mt5-bridge/         # read-only MT5 service (Windows only, binds 127.0.0.1)
│   ├── main.py         # uvicorn entry (port MT5_BRIDGE_PORT, default 8001)
│   ├── mt5_bridge.py   # FastAPI app — GET routes only: /health, /candles, /account, /symbol, /positions
│   ├── mt5_adapter.py  # the only module that talks to MetaTrader5 (lazy import; fake-injectable for tests)
│   ├── requirements.txt
│   └── README.md
├── supabase/
│   └── schema.sql
└── .gitignore
```

## Run locally

### Backend

```bash
cd backend
cp .env.example .env        # fill in your own values; never commit .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Health check: `GET http://localhost:8000/health`

Run the full backend test suite (engine + strategy API):

```bash
python3 -m pytest . -v
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Then open http://localhost:3000. The Analyse, Strategy, Risk calc,
Trade plans and Monitoring tabs call the backend at
`NEXT_PUBLIC_API_URL` (default `http://localhost:8000`); if the
backend is not running they show a clear on-screen message instead
of crashing. Set the URL in `frontend/.env.local` for any other
environment. The Analyse tab needs the backend's vision provider
configured (see above) — without `OPENAI_API_KEY` it says so plainly
instead of showing a verdict. The Monitoring tab works with the
simulated feed out of the box; live mode needs `FEED_API_KEY` on the
backend (see backend/.env.example).

### Database

Apply `supabase/schema.sql` in the Supabase SQL editor. Enable row-level
security on every table (see the note in the schema file).

## Environment variables

See `backend/.env.example` for the full list. All values are placeholders
— this repository contains no real API keys, tokens, or credentials.

## Contributing

Phases 1–3 first. Every risk number must come from the deterministic
engine in `backend/risk_engine.py`. Never hardcode a risk figure, a
position size, or a performance claim anywhere else.

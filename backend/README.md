# Trading AI — backend

FastAPI backend. Phase 1: trading strategy configuration plus the
deterministic risk engine. Phase 2: chart screenshot analysis — a
vision model reads the chart against the active plan and the risk
engine validates every number before a verdict is returned. Phase 3:
executable trade plans — an approved setup packaged with levels,
engine numbers and management rules, with a lifecycle the Phase 4
monitoring loop acts on. Phase 4: the live monitoring loop — a
session watches one instrument against a plan through
WATCHING → WAITING → CONFIRMATION → IN_TRADE → MANAGING → EXITED,
instructing the trader at each step, with prices from a simulated
feed (labelled) or a licensed market-data feed. Phase 5: voice +
notifications — HTTP-based voice (browser recording + provider
STT/TTS) with a grounded command handler, and in-app notifications
for monitoring events and analysis verdicts. Phase 6: backtesting +
performance tracking — a deterministic engine replays a saved plan
over historical candles (no lookahead, fills at the next bar's
open), the journal is the one record of every live trade, and
performance is computed only from those logged trades; backtest
trades live separately and are never counted as live performance.
Phase 7: broker integration — a read-only broker desk (Decision D2,
10 Dec 2026): the app never places, modifies or cancels orders. It
shows the paper account, the OANDA practice account and open
positions (PaperBroker + OANDA v20 practice adapter in `broker.py`).

## Run

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Health check: `GET http://localhost:8000/health`

Tests:

```bash
python3 -m pytest . -v
```

## API

| Endpoint | What it does |
| --- | --- |
| `GET /health` | Liveness check (public — no login needed) |
| `POST /auth/login` | Log in with the server password; sets the signed httpOnly session cookie (30 days) |
| `POST /auth/logout` | Clear the session cookie |
| `GET /auth/me` | Session check — 200 when logged in, 401 when not |
| `GET /strategies` | List saved trading plans |
| `POST /strategies` | Create a plan (validated, 201) |
| `GET /strategies/active` | The active plan (404 when none) |
| `GET /strategies/{id}` | One plan |
| `PUT /strategies/{id}` | Replace a plan's fields (validated) |
| `DELETE /strategies/{id}` | Delete a plan (204) |
| `POST /strategies/{id}/activate` | Make a plan the active one |
| `POST /risk/calculate` | Deterministic risk calculation |
| `POST /analysis/screenshot` | Analyse a chart screenshot (multipart image) |
| `POST /analysis/self-test` | Provider self-test (Step 7): one real call on a synthetic sample chart — verdict/latency/cost estimate, pipeline proof only, never a signal. Respects `AI_DAILY_COST_CAP`, recorded in spend, 3/min rate limit. CLI: `python scripts/selftest.py`. See `docs/SELF_TEST.md` |
| `GET /ai-usage/today` | Today's tracked AI spend estimate + daily cap (Step 4) |
| `GET /safety/status` / `POST /safety/kill-switch` | Kill-switch state / UI toggle (Step 6) |
| `GET /analyses` | Most recent analyses, newest first |
| `POST /trade-plans` | Create an executable trade plan (201) |
| `GET /trade-plans` | Most recent trade plans, newest first (`?status=`) |
| `GET /trade-plans/{id}` | One trade plan |
| `POST /trade-plans/{id}/status` | Move a plan through its lifecycle |
| `DELETE /trade-plans/{id}` | Delete a trade plan (204) |
| `POST /monitoring/sessions` | Start a monitoring session (201) |
| `GET /monitoring/sessions` | Most recent sessions, newest first |
| `GET /monitoring/sessions/{id}` | One session, with its instruction log |
| `POST /monitoring/sessions/{id}/tick` | Feed one observation, advance the loop |
| `POST /monitoring/sessions/{id}/confirm-entry` | Confirm the instructed entry |
| `POST /monitoring/sessions/{id}/took-trade` | Trader took the entry in their broker — logs the open trade in the journal (idempotent) |
| `POST /monitoring/sessions/{id}/close-trade` | Trader closed the open trade at an exit price — outcome in R from the engine |
| `POST /monitoring/sessions/{id}/decline` | Decline the instructed entry |
| `POST /monitoring/sessions/{id}/stop` | Stop the session (idempotent) |
| `POST /monitoring/sessions/{id}/reset` | Reset to WATCHING, setup forgotten |
| `POST /voice/sessions` | Start a voice session (201) |
| `GET /voice/sessions` | Most recent voice sessions, newest first |
| `GET /voice/sessions/{id}` | One voice session, with its transcript |
| `POST /voice/sessions/{id}/turns` | One spoken turn: record, transcribe, answer out loud (multipart audio) |
| `POST /voice/sessions/{id}/commands` | Send a voice command as text (quick-command buttons) |
| `POST /voice/sessions/{id}/end` | End a voice session (idempotent) |
| `DELETE /voice/sessions/{id}` | Delete a voice session: transcript, recordings, journal link (204) |
| `POST /voice/speak` | Speak one instruction out loud (spoken alerts) |
| `GET /notifications` | Most recent notifications, newest first (`?unread_only=1`) |
| `POST /notifications/{id}/read` | Mark one notification read |
| `POST /notifications/read-all` | Mark every notification read |
| `GET /journal` | Journal entries, newest first (`?strategy=`, `?instrument=`) — live trades only |
| `GET /journal/{id}` | One journal entry |
| `DELETE /journal/{id}` | Delete a journal entry (204) |
| `GET /performance` | Live performance: metrics + cumulative-R series + breakdowns |
| `POST /backtests` | Run a backtest: replay a plan over candles (201) |
| `GET /backtests` | Past backtest runs, newest first |
| `GET /backtests/{id}` | One backtest run |
| `GET /broker/status` | Broker status (read-only): paper available, live configured, safety warning |
| `GET /broker/positions` | Positions, read-only (`?broker=`, `?open_only=1`) |
| `GET /news/events?instrument=EUR/USD` | News-calendar status + upcoming events (Step 3; UTC times, UI shows Africa/Lagos) |
| `GET /broker/account` | Account summary, read-only (paper balances only by default; `?broker=live` needs credentials) |

### Strategy enforcement

`POST /risk/calculate` accepts an optional `strategy_id`. When given,
the named plan's **minimum risk-to-reward** and **maximum account
risk %** are enforced instead of the request's own values, and the
response names the plan in `strategy_enforced`. A response with
`approved: false` must never be presented as a valid trade.

Validation rejects invalid plans with a 422: minimum RR below 1.0 (a
plan demanding less reward than risk is not a plan), risk % above 100,
empty entry conditions, or unknown style / stop-loss rule values.

### Chart analysis (`POST /analysis/screenshot`)

Multipart form upload. Fields:

| Field | Type | Default | What it is |
| --- | --- | --- | --- |
| `file` | PNG/JPEG, max 10 MB | required | The chart screenshot |
| `strategy_id` | string | active plan | Plan to check against |
| `account_balance` | number | 10000 | Account balance for sizing |
| `risk_percent` | number | 1.0 | % of balance risked |
| `pip_size` | number | 0.0001 | 0.01 for JPY pairs |
| `pip_value_per_lot` | number | 10.0 | Account currency per pip/lot |

Flow: validate the upload → resolve the plan → build the prompt
from the plan (`analysis.build_vision_prompt`) → vision read →
per-rule checklist → if the direction is NONE or any required rule
failed, **NO TRADE** with itemised reasons and `levels: null` →
otherwise the proposed levels go to the deterministic risk engine
with the plan's minimum RR and maximum risk enforced. The engine's
veto always wins over the model's proposal.

Response: `verdict` (BUY / SELL / NO TRADE), `direction`, instrument,
timeframe, market structure, zones, the per-rule `checklist`,
`levels` (entry / stop loss / take profit, or null), `risk`
(risk/reward pips, RR, risk amount, position size, or null),
`vetoes`, `reasons`, and `strategy_enforced`.

### Structure engine (`POST /structure/analyse`, `candles_json`)

The structure engine (`backend/structure.py`) measures market
structure from candles with code, never with a model: fractal swing
highs/lows (confirmed only after two bars close), BOS/CHoCH by body
close, liquidity sweeps, displacement, fair value gaps with
consequent encroachment (50%), unmitigated order blocks (the last
opposite candle before the displacement, falling back to the
displacement candle itself), equal highs/lows liquidity pools,
the dealing range with premium/discount, and Fibonacci levels
anchored to the swing that caused the latest BOS/displacement
(`backend/rulebook.py` formulas, wicks). All detection is causal:
truncating or appending the series never changes the events that
already happened. The detector is shared with the backtest engine —
`backend/backtest.py` imports it from `structure.py`, so the two
never drift apart.

`POST /structure/analyse` accepts `{symbol, timeframe, candles,
liquidity_tolerance}` (3–1000 candles, same shape the MT5 bridge
returns) and returns the exact structure as data. The analysis
endpoints accept the same candles as an optional `candles_json`
form field (a JSON object with `symbol`, `timeframe`, `candles`);
the engine runs before any provider call and the measured structure
is inserted into the AI prompt as a factual block
("MEASURED MARKET STRUCTURE…") plus a `structure` field in the
response. A malformed `candles_json` is a 422 and the provider is
never called. The frontend does not send `candles_json` yet — that
wiring (bridge candles → analysis call) is a follow-up.

Honesty rules, enforced in code:

- **No provider, no analysis.** Without `OPENAI_API_KEY` the
  endpoint returns HTTP 503 — it never returns a fabricated reading.
- **Malformed model output is a 502.** If the model does not return
  valid structured JSON matching the reading schema, no verdict is
  produced.
- **The engine vetoes the model.** A setup the model likes but the
  engine rejects (RR below the plan minimum, bad level geometry,
  risk above the cap) comes back NO TRADE.
- **No image bytes are stored.** Analyses are logged as metadata
  only (filename, size, verdict, checklist, engine numbers) in
  the `analyses` table. `GET /analyses` lists them.

### Vision provider configuration (Step 4: multi-model)

Two adapters behind one protocol (`vision.py`): `OpenAIProvider`
(OpenAI-compatible chat completions) and `AnthropicProvider`
(native Messages API, image input + forced tool use). Full
details in `docs/MULTI_MODEL.md`. Model names come from the
environment only — there is no hard-coded fallback model.

| Variable | Default | What it does |
| --- | --- | --- |
| `ANALYSIS_PRIMARY_PROVIDER` | `openai` | Primary provider (`openai` \| `anthropic`). Put the strongest vision model available in the primary slot |
| `ANALYSIS_SECOND_PROVIDER` | — (unset = single-model) | Second-opinion provider. Called only on ENTER/GET_READY proposals; ENTER needs both models to agree on direction + entry/stop/target within 0.25 x ATR, else WAIT "models disagree" |
| `OPENAI_API_KEY` + `OPENAI_VISION_MODEL` | — (both required for OpenAI) | Missing either → clear 503/WAIT naming the variable |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Chat-completions endpoint |
| `ANTHROPIC_API_KEY` + `ANTHROPIC_MODEL` | — (both required for Anthropic) | Missing either → clear 503/WAIT naming the variable |
| `AI_DAILY_COST_CAP` | — (unset = no cap) | Hard daily cap (USD, estimated cost), checked before each AI call. Spend counter persists in Postgres (`app_meta`); `GET /ai-usage/today`; Monitoring tab panel. Estimates only, never the exact bill |

The prompt is built in `analysis.build_vision_prompt` from the
active plan; answers are validated strictly by
`analysis.parse_structured_analysis`; the ensemble comparison is
`analysis.compare_second_opinion` (ATR from structure/feed
candles via `structure.compute_atr`, documented risk-distance
fallback when screenshots-only). Tests use
`vision_mock.MockVisionProvider` injected through FastAPI's
dependency override — no API key needed, fake model name only.

### Trade plans (`POST /trade-plans`)

An approved setup becomes an executable trade plan: direction,
instrument, timeframe, entry, stop loss, take profit(s), the engine
numbers and deterministic management rules. Two sources:

| Source | Body | What happens |
| --- | --- | --- |
| Approved analysis | `analysis_id` (+ optional `strategy_id`, balance, risk %) | Levels, instrument and timeframe come from the analysis. A NO TRADE analysis is a 422 with its reasons. |
| Manual levels | `direction`, `instrument`, `timeframe`, `entry`, `stop_loss`, `take_profit` (+ optional `take_profit_2`, `invalidation`) | Levels come from the request. Missing fields are a 422. |

Either way the levels are **re-run through the deterministic risk
engine** with the enforcing plan's minimum RR and maximum risk
(default: the analysis's plan, or the active plan for manual levels).
A veto is a 422 with the reasons — a vetoed setup can never become
a trade plan. Give exactly one source: both is a 422.

A plan stores: engine numbers (`risk_pips`, `reward_pips`,
`risk_reward_ratio`, `risk_amount`, `position_size_lots`; TP2
numbers when a second target is given), `invalidation` (defaults to
the stop loss when not supplied separately), and the management
rules (see below). `status` starts at `planned`.

#### Management rules

Derived from the engine numbers only — no invented prices:

- **Breakeven** — when price reaches entry ± 1R (one risk distance
  in the trade's favour), move the stop loss to entry.
- **Partial** — close `partial_percent` (default 50%) of the
  position at TP1.
- **Trailing** — after TP1, move the stop loss to entry ± 1R to lock
  in +1R on the remainder, then trail it behind the latest structure.
  It is never moved further from entry.
- **Exit** — a close beyond the invalidation level ends the setup's
  premise; exit.

These are rules, not live prices — the Phase 4 monitoring loop acts
on them as the market moves.

#### Status lifecycle

`planned -> active -> managed -> closed` (active may also close
directly). `POST /trade-plans/{id}/status` with
`{"status": "active" | "managed" | "closed", "outcome_r": ...}`:

- Closing **requires** `outcome_r` — the realised result in R
  (e.g. `+1.5` for a win, `-1.0` for a loss). Any other transition
  must not carry one.
- An invalid transition (skipping a step, or moving out of
  `closed`) is a **409** with the reason.
- Every transition is recorded in `status_history` with a timestamp;
  closing also sets `closed_at`.

### Monitoring loop (`POST /monitoring/sessions`, `/tick`, ...)

A session watches one instrument and timeframe against one trading
plan, continuously, through the states in
`docs/MONITORING_LOOP.md`:

`WATCHING -> WAITING -> CONFIRMATION -> IN_TRADE -> MANAGING -> EXITED`
(then back to WATCHING for the next setup).

Start a session with `POST /monitoring/sessions`:

| Field | Default | What it is |
| --- | --- | --- |
| `strategy_id` | active plan | Plan to enforce |
| `trade_plan_id` | — | Optional linked trade plan — its levels and management rules are what the loop manages; confirming entry activates it, exiting closes it with the outcome in R |
| `instrument` | trade plan's, else `EUR/USD` | Instrument to watch |
| `timeframe` | trade plan's, else `15M` | Timeframe to watch |
| `feed_mode` | `simulated` | `simulated` (deterministic, labelled) or `live` (requires a configured feed — OANDA or `FEED_API_KEY`; without one, creation is a 503) |
| `trades_today` | `0` | Trades already taken today, outside this session — the daily limit counts the trader's day |
| `simulation_prices` | — | Optional scripted price path for the simulated feed, one price per tick |
| `simulation_seed` / `simulation_start_price` | `42` / `1.0850` | Seeded random walk when no script is given |

Feed one observation with `POST /monitoring/sessions/{id}/tick`:

| Field | What it is |
| --- | --- |
| `price` | Tick price. Blank → taken from the session's feed (simulated feed steps forward one tick; live feed asks the provider) |
| `conditions` | Per-rule observations `[{rule, passed, evidence}]` — the loop re-evaluates from scratch on every tick that carries them |
| `direction` | `BUY` / `SELL` / `NONE` — the direction this observation supports |
| `entry`, `stop_loss`, `take_profit` | Proposed levels (needed for CONFIRMATION) |
| `htf_bias` | `bullish` / `bearish` / `neutral` / `conflicting` |
| `excluded_present` | Excluded conditions observed present — a fatal veto |
| `vision_conflicts_feed` | Vision observation contradicts the feed — a hold veto |
| `instrument_identifiable` | `false` → fatal veto: cannot identify instrument/timeframe |
| `invalidation` | Level that kills the forming setup (defaults to the stop loss) |
| `screenshot_analysis_id` | Pull conditions, direction and levels from a Phase 2 analysis instead of the inline fields (instrument/timeframe must match the session, else 422) |

**WAITING is the most important state.** While WAITING the session
names `missing_conditions` (what is missing), `watch_for` (what
would move it to CONFIRMATION) and `kill_conditions` (what would
kill the setup). It never upgrades a partial setup because time
passed or the move "looks good".

**Vetoes.** A veto always carries a reason. Fatal vetoes (excluded
condition present, instrument unidentifiable, invalidation hit)
abandon the setup — back to WATCHING. Hold vetoes (a condition
unmet, HTF bias conflicting, vision contradicting the feed, the
engine rejecting the levels — RR below the plan minimum, risk above
the cap, stop loss not beyond invalidation) keep the loop in
WAITING with the reasons named. The daily trade limit blocks new
setups (WATCHING / WAITING / CONFIRMATION → WATCHING) but never
abandons an open trade.

**Management.** Once the trade is entered, each tick checks the
plan's rules in order: stop loss hit → EXITED; close beyond
invalidation → EXITED; second target → EXITED; first target →
take the partial and move the stop loss to breakeven; +1R reached →
move the stop loss to breakeven; otherwise hold. The stop loss is
never moved further from entry. On EXITED the outcome in R is
computed from the exit price against the risk distance (a stop-loss
exit is exactly −1.0R), the linked trade plan closes with it, and
the next tick returns the loop to WATCHING.

**Actions.** `confirm-entry` (CONFIRMATION → IN_TRADE, activates
the linked trade plan, counts one trade toward the daily limit),
`took-trade` (CONFIRMATION → IN_TRADE, or IN_TRADE/MANAGING as-is:
the trader took the entry in their broker — logs one OPEN journal
entry from the validated levels, idempotent; confirming alone logs
nothing), `close-trade` (IN_TRADE/MANAGING → EXITED with the
outcome in R computed by the engine from the exit price; closes
the linked plan and the journal entry with the same outcome),
`decline` (CONFIRMATION → WATCHING, no chasing), `stop` (any state
→ IDLE, idempotent; an open trade plan is left as-is for manual
management), `reset` (any state → WATCHING, setup forgotten).
Confirming, taking or closing from any other state is a 409. Every
tick and action appends to the session's `instruction_log`, and every
instruction names the rule that triggered it.

### Price feed (`feed.py`) — OANDA v20 read-only (Step 2)

The feed is the source of truth for prices. Three implementations
behind one interface (`latest_price`, `recent_candles`):

- **OandaFeed** — the real provider. OANDA v20, **read-only**: it
  only ever issues GETs to the pricing, instruments and candles
  endpoints. Configured by `OANDA_API_KEY` + `OANDA_ACCOUNT_ID`
  (+ `OANDA_BASE_URL`, practice host
  `https://api-fxpractice.oanda.com` by default). Live bid/ask/mid
  prices, the account instrument list, and historical mid-price
  candles at M1, M5, M15, M30, H1, H4, D, W and M. Only
  **completed** candles are returned (the forming bar is dropped),
  candles are cached briefly (20s) so the monitor loop does not
  hit rate limits, and transient failures (transport, 429, 5xx)
  retry with backoff. Symbol mapping covers the instruments the
  app uses (`EURUSD`/`EUR/USD` → `EUR_USD`, `XAUUSD` → `XAU_USD`,
  `US30` → `US30_USD`, `NAS100`, `SPX500`, `GER40`, …); anything
  unmappable fails clearly with a 422 — it is never guessed.
- **SimulatedFeed** — deterministic. Either a scripted price path
  (`simulation_prices`, one price per tick) or a seeded random walk
  (`simulation_seed`, `simulation_start_price`). Every quote it
  returns carries `simulated: true` and the label
  `SIMULATED — not live market data`. It is for demos and tests —
  never present its prices as live market data.
- **RestFeedAdapter** — the legacy generic REST skeleton, used
  only when OANDA is not configured and `FEED_API_KEY` is set.
  OANDA wins when both are configured.

With neither configured, live sessions refuse with HTTP 503; a
live tick with no configured feed is a 503, never a silent
fall-back to simulation. A failed/empty/unreadable provider
response is a 502 — never a fabricated price or candle.

**Server-side structure.** Analysis calls resolve measured
structure in this priority: (1) MT5 bridge candles sent with the
call (`candles_json`) — the trader's own terminal wins; (2) OANDA
candles the server fetches itself for the plan's first instrument
across the plan's timeframes (100 closed bars each, structure
engine run server-side, other timeframes summarised as biases) —
so the deployed app has exact structure with no bridge running;
(3) screenshots only. The response names the source
(`structure_source`: `mt5_bridge` / `oanda` / `null`) and, when
OANDA was configured but failed, `structure_error` says why it
degraded. The MT5 bridge stays an optional local source.

**Read-only feed endpoints** (auth required):

| Route | What it returns |
| --- | --- |
| `GET /feed/status` | Configured or not, label, base URL (never the key or full account id) |
| `GET /feed/price?instrument=EURUSD` | Live bid/ask/mid |
| `GET /feed/candles?instrument=XAU/USD&timeframe=1H&limit=100` | Completed mid candles, oldest first |
| `GET /feed/instruments` | Instruments available to the account |
| `GET /feed/structure?instrument=EUR/USD&timeframe=15M` | Structure engine output measured on OANDA candles |

Unconfigured → 503; unmappable instrument/timeframe → 422;
upstream failure → 502.

**Live-practice verification checklist** (run once with real
practice credentials in the backend env — never paste the token
into chat or commit it; set it in `backend/.env` locally or the
Render dashboard). From `backend/` with the env loaded:

```bash
# 1. Feed parses live pricing (bid < ask, tradeable, mid between)
python3 -c "from feed import get_oanda_feed; q = get_oanda_feed().latest_price('EUR/USD'); print(q.bid, q.price, q.ask, q.label)"
# 2. Candles at two granularities (completed bars, oldest first)
python3 -c "from feed import get_oanda_feed; f = get_oanda_feed(); print(f.recent_candles('EUR/USD', '15M', 3)); print(f.recent_candles('XAUUSD', 'H1', 3))"
# 3. Instrument list contains the plan's instruments
python3 -c "from feed import get_oanda_feed; print([i['name'] for i in get_oanda_feed().instruments()][:10])"
# 4. Unmappable symbol fails clearly, no guess
python3 -c "from feed import get_oanda_feed; get_oanda_feed().latest_price('FOOBAR')"
#    expect: UnmappableSymbolError
# 5. Through the API (backend running, logged in):
curl -s -b cookies.txt "http://localhost:8000/feed/status"
curl -s -b cookies.txt "http://localhost:8000/feed/price?instrument=EURUSD"
curl -s -b cookies.txt "http://localhost:8000/feed/structure?instrument=EUR/USD&timeframe=15M"
# 6. Analysis without bridge candles reports structure_source "oanda"
#    (Analyse tab with the bridge offline), and a revoked token
#    surfaces OANDA's reason as a 502 / structure_error, not a guess.
```

Shape verification done 11 Dec 2026: live practice pricing
(EUR/USD, XAU/USD), M15 and H1 candles, and the instrument list
were fetched read-only and parsed by this code successfully
(EUR/USD bid/ask/mid ordered, completed candles oldest-first).
That check ran through a credential surrogate, not the backend
env — the checklist above still needs one run with
`OANDA_API_KEY`/`OANDA_ACCOUNT_ID` set in the backend's own env
(local `.env` or Render) before the deployed app is trusted.
Account note from that check: this practice account's instrument
list is 68 FX pairs (no metals/indices/crypto listed), yet
`XAU_USD` pricing and candles still returned live data. The
index/crypto mappings (US30, NAS100, …) use OANDA's standard
names but are not verified on this account — if OANDA refuses
one, the feed surfaces its error instead of guessing.

### News calendar guard (`news_calendar.py`) — Step 3

Blackout guard around high-impact releases: ENTER downgrades to
WAIT (event + time named), open trades get a warning, never a
forced exit. Plan fields: `news_filter` (on/off, default on),
`news_blackout_minutes_before` (30), `news_blackout_minutes_after`
(15), `news_min_impact` (high). Env: `CALENDAR_PROVIDER=fmp`,
`CALENDAR_API_KEY`. **No free tier covers the calendar** —
confirmed 11 Dec 2026: FMP Basic (free, 250 calls/day) excludes
the Economic Data Releases Calendar; Starter ($29/month,
300 calls/min) is the cheapest unlock. Finnhub free (60/min)
also excludes it; Economic-1 is $50/month. Full evidence,
fail-safe states (unconfigured vs provider_down vs blackout,
fail closed unless `news_filter=off`), 1-hour cache TTL and the
live-verification steps: `docs/NEWS_CALENDAR.md`. Live calendar
data is **Not done** until a paid key is set and verified.

Live screen-sharing (WebRTC frame sampling) is a later phase — this
loop works from ticks, not from a live screen share, and it never
executes a trade on its own. Since Decision D2 (10 Dec 2026) the
app never places, modifies or cancels orders at all: confirming an
entry only confirms it, and the trader takes the trade in their own
broker (recorded with `took-trade`).

### Voice (`POST /voice/sessions`, `/turns`, `/commands`, `/speak`)

HTTP-based voice in this phase: the browser records audio
(MediaRecorder, push-to-talk), the backend transcribes it (provider
STT), the grounded command handler in `voice_commands.py` answers
from live state, and the reply is synthesised (provider TTS) and
returned as base64 audio alongside the reply text. Full WebRTC
transport is a later phase — this is not faked here.

Start a session with `POST /voice/sessions`:

| Field | Default | What it is |
| --- | --- | --- |
| `monitoring_session_id` | — | Optional linked monitoring session — voice commands are answered from its live state |
| `recording_enabled` | `false` | Opt-in recording. Off by default, per docs/VOICE.md |
| `mode` | `push_to_talk` | `push_to_talk` (default) or `continuous` (must be explicitly enabled) |

One spoken turn is `POST /voice/sessions/{id}/turns` — multipart
audio upload (webm, mp3, wav, ogg, m4a — max 10 MB). Response:
`transcript`, `reply_text`, `reply_audio_base64`,
`audio_content_type`, `command`, `action`, and the updated
`session`. `POST /voice/sessions/{id}/commands` takes the same
turn as JSON `{"text": "..."}` (quick-command buttons, no
recording). `POST /voice/speak` takes `{"text": "..."}` and returns
the text with synthesised audio (spoken alerts, e.g. a monitoring
instruction read aloud).

**The command handler is grounded, not free-form.** Replies are
built from the linked monitoring session, its plan, and the linked
trade plan:

| Command | Reply |
| --- | --- |
| "What are you seeing?" | Bias, key levels, loop state, last price |
| "Why no trade?" | The current veto reason(s), in plain language |
| "What are you waiting for?" | The missing condition(s), what to watch for, what kills the setup |
| "Explain the setup" | The per-rule checklist, levels, risk numbers, vetoes |
| "Pause monitoring" / "Resume monitoring" | Pauses / resumes the linked loop (ticks are refused with a 409 while paused) |
| "Log this trade" / "Mark exit" | Journal actions — creates / closes a journal entry for the open trade |

Unknown speech gets "I didn't understand that" — never an invented
answer.

**Safety rule, tested:** the assistant NEVER accepts a voice
command that increases risk. "Widen my stop", "double my size",
"enter now anyway", "remove the stop", "risk more" are refused —
the reply names the rule (the stop loss is fixed by the plan, size
comes from the risk engine, entry needs every condition plus engine
approval) and offers the compliant alternative (change the plan on
the Strategy tab first).

**Honesty rules, enforced in code:**

- **No provider, no voice.** Without `OPENAI_API_KEY`, turns,
  commands and `/voice/speak` return HTTP 503 — never a fabricated
  transcript or fake audio. A bad upload is still a 422 first.
- **Voice is never the only record.** The transcript (trader +
  assistant turns) is always kept on the session and shown on
  screen; the spoken reply is a mirror of the text.
- **Recording is opt-in and visible.** Audio files are stored only
  when `recording_enabled` is true, under
  `backend/data/runtime/voice/<session_id>/` (gitignored, local
  disk). Production object storage for audio is an open item —
  the transcript lives in Postgres, the audio does not yet. The
  session UI must show whether recording is on or off — a visible
  indicator, not a buried setting.
- **Delete removes everything.** `DELETE /voice/sessions/{id}`
  deletes the transcript, the recorded audio files, and the journal
  link. The journal entries themselves survive — only the link to
  the deleted voice session is cleared.

### Voice provider configuration

The provider is any OpenAI-compatible audio endpoint, sharing the
`OPENAI_API_KEY` already used for vision:

| Variable | Default | What it does |
| --- | --- | --- |
| `OPENAI_API_KEY` | — (required) | API key. Absent → HTTP 503 on voice |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Audio endpoint |
| `VOICE_STT_MODEL` | `whisper-1` | Speech-to-text model |
| `VOICE_TTS_MODEL` | `tts-1` | Text-to-speech model |
| `VOICE_TTS_VOICE` | `alloy` | TTS voice |

The provider is `voice.OpenAIVoiceProvider`; the command handler is
`voice_commands.handle_command`. Tests use
`voice_mock.MockVoiceProvider` injected through FastAPI's dependency
override — no API key needed.

### Notifications (`GET /notifications`, ...)

In-app by default. Created inline where the events happen — not by
a separate polling job:

| Event | Notification |
| --- | --- |
| Monitoring tick issues a CONFIRMATION | `confirmation` — direction, entry, SL, TP, RR, lots |
| Monitoring tick issues a management instruction (partial, breakeven, stop loss hit, invalidation, TP2) | `management` — the instruction and the rule that triggered it |
| Monitoring session exits | `exit` — the outcome in R and the exit reason |
| Chart analysis returns a verdict | `analysis` — BUY/SELL with levels, or NO TRADE with reasons |

A plain "hold" tick is not a notification. `GET /notifications`
lists newest first (`?unread_only=1` for unread);
`POST /notifications/{id}/read` and `POST /notifications/read-all`
mark them read.

An optional webhook forwards every notification as JSON:
`NOTIFY_WEBHOOK_URL`. When unset, notifications are in-app only.
A failed webhook delivery is logged (`trading_ai.notifications`)
and never breaks the request that produced the notification.

### Journal, performance and backtests (`GET /journal`, `GET /performance`, `POST /backtests`)

**The journal is the one record of every live trade.** Entries are
written by three writers only — closing a trade plan
(`source: trade_plan_close`), a monitoring session reaching EXITED
(`monitoring_exit`), and voice "log this trade" / "mark exit"
(`voice_log`). There is no endpoint to invent a journal entry, so
the numbers in `GET /performance` can only come from real, logged
trades. A plan's close is recorded once: the monitoring loop and
the status endpoint both observe it, and the journal dedupes on the
trade plan id. Entries carry the levels, the outcome in R, the
strategy/plan name, and links to the trade plan, monitoring session,
voice session or analysis when one exists.

**Performance (`GET /performance`) is computed only from closed
live journal entries** — `performance.py` is pure functions over
the journal: total trades, wins, losses, win rate, total/average R,
average win/loss R, max drawdown in R (from the cumulative-R curve),
max consecutive losses, per-strategy and per-instrument breakdowns,
and the cumulative-R series (one point per trade, in trade order).
An empty journal returns all zeros, an empty series and the note
"no trades logged yet" — never fabricated numbers. Backtest trades
are never counted: they live in their own store, and the filter
refuses any entry whose source is `backtest`.

**The backtest engine (`backtest.py`) is deterministic and has no
lookahead.** It replays a saved plan bar by bar over historical
candles:

* **Structure detection** is deterministic code: swing highs/lows
  over a 2-bar lookback (a swing is only confirmed once the lookback
  bars after it have closed), liquidity sweeps (a wick beyond a
  prior swing level that closes back inside), market structure
  shifts (a close beyond the most recent swing level), displacement
  (a strong impulsive candle, ≥1.5× the median range of the previous
  10 bars with a body of at least half the range), fair value gaps
  and order blocks from displacement candles. A condition key the
  engine cannot detect is reported as unevaluated — it can never
  trigger a trade.
* **Signals** are evaluated on each bar using only candles up to and
  including that bar. When every entry condition is true for one
  direction, the engine proposes a setup: invalidation is the swept
  swing level, the stop loss sits 2 pips beyond it, and the fill is
  at the **next bar's open** — the price the trader could actually
  have got. The take profit is set at the plan's minimum RR from
  the filled entry.
* **Validation** goes through `risk_engine.calculate_trade` under the
  plan's minimum RR and maximum account risk. A veto means no trade
  on that bar, and the veto is recorded on the signal.
* **Management** follows the Phase 3 rules exactly as the live loop
  applies them: breakeven at +1R, a 50% partial at TP1 (which moves
  the stop loss to entry), exit at the stop loss, at TP1/TP2, or on
  a close beyond invalidation. Triggers are checked against each
  bar's high/low (a wick through the stop really does stop you out).
  One trade at a time; a trade still open at the last candle closes
  at the last close, reason `end_of_data`. R accounting: the full
  position risks 1R; a 50% partial at TP1 realises 0.5 × the TP1 RR
  and the remainder is scored against the original stop loss, then
  halved.
* **Candle source** (`POST /backtests`: `candle_source`):
  `"simulated"` uses the deterministic simulated feed — candles
  derived from the seeded walk, labelled `simulated` on the run;
  `"live"` uses the configured price feed's candles (OANDA v20
  read-only when configured) and is an honest 503 with no feed
  configured, never a silent fall-back to simulation. Every
  candle's origin is labelled on the run.
* **Honesty rules:** fills are at the next bar's open with no
  slippage or commission modelled (the run record says so); the
  daily-trade limit is a live-session rule and is not enforced on a
  historical replay; backtest results describe the tested history
  only — past performance is not a promise — and are stored in
  their own table (`backtest_runs`), never in the journal and never counted in `GET /performance`.

### Scorecard (`GET /scorecard`, `POST /scorecard/resolve`) — Step 5

Every final ENTER_BUY / ENTER_SELL call — after guards, news and
the ensemble — is captured automatically, taken or not, into the
`scorecard_calls` Postgres collection (migration 002), with
strategy, session, instrument, models, second-model agreement,
HTF/LTF alignment, levels and timestamp. Resolution is
deterministic code (`scorecard.py`) against subsequent **closed**
candles on the entry timeframe: 50% partial at TP1, breakeven
stop, remainder to TP2; same-bar stop+target resolves
pessimistically (stop first); gaps fill at the open; expiry after
`SCORECARD_EXPIRY_BARS` bars (default 100). It runs on Scorecard
load and monitoring tick (OANDA `candles_from`), and via
`POST /scorecard/resolve` with MT5 bridge `candles_json` from the
browser. No candles = unresolved with the reason recorded, never
an invented outcome. Hit rate / expectancy denominators are
finally-resolved calls only; expired/unresolved are counted
separately; slices under 30 resolved are "too few to judge" with
a Wilson 95% interval. This measured rate is the only probability
the app displays — no predicted win rate anywhere. Full rules:
`docs/SCORECARD.md`.

### CORS

Since Phase R1 the deployed browser path is same-origin: the
browser calls `/api/*` on the Vercel domain and Next.js rewrites
proxy to this backend (`BACKEND_ORIGIN` on Vercel), so the session
cookie is first-party (`COOKIE_SECURE=true`, `COOKIE_SAMESITE=Lax`
in production) and CORS is not needed for the deployed path. CORS
stays for direct-API local dev (browser on `http://localhost:3000`
calling `localhost:8000`, or `NEXT_PUBLIC_API_URL` set); override
allowed origins with `CORS_ORIGINS` (comma-separated).

### Broker integration (read-only)

The Broker tab is a read-only desk (Decision D2, 10 Dec 2026): the
app never places, modifies or cancels orders. There is no execution
gate and no order placement anywhere in the product. The broker
abstraction lives in `broker.py` and only ever *reads*.

**The broker contract.** One interface, two read-only
implementations:

| | PaperBroker | OandaBroker |
| --- | --- | --- |
| What it is | Paper account summary + stored positions, persisted in Postgres (`broker_positions` table, account in `app_meta`) | Read-only adapter for the OANDA v20 REST API, practice host `api-fxpractice.oanda.com` |
| Needs | Nothing — always available | `OANDA_API_KEY` + `OANDA_ACCOUNT_ID` (env only) |
| Positions | Stored paper positions (none can be created any more — positions came from filled orders) | `GET .../openPositions` |
| Account | Paper balance only, starting at `PAPER_ACCOUNT_BALANCE` (default 10000); never moves now | `GET /v3/accounts/{id}/summary` (`balance`, `currency`, `NAV`, `marginAvailable`) |
| Label | `PAPER — simulated execution, not a real broker` | `LIVE — real broker data (OANDA practice)` |

**Safety rules, enforced in code and tested:**

- **Read-only.** No order placement, modification or cancellation
  endpoint exists — `POST /broker/orders`, `GET /broker/orders`,
  `POST /broker/orders/{id}/cancel`,
  `POST /broker/positions/{id}/close` and `POST /broker/tick` are
  gone, as is `LIVE_TRADING_ENABLED`. A live read without
  credentials is a **503**, never a silent fall-back.
- **Nothing auto-executes.** The loop proposes and instructs; the
  trader takes any trade in their own broker and records it with
  `took-trade` / `close-trade` (Feature 11).

**OANDA practice setup (read-only):**

1. Create a practice account at OANDA.
2. In the OANDA Hub, generate a personal access token (Manage API
   Access) and note the account id (format `101-001-1234567-001`).
3. Set `OANDA_API_KEY` and `OANDA_ACCOUNT_ID` in the backend's
   `.env`. Never commit `.env`.

**What still needs a live practice run (unverified):** the
broker reads below have not been run from this code against a
practice account yet (the Step 2 feed has its own checklist in
the Price feed section above). Before trusting the live reads,
run this checklist against a practice account and fix what
differs:

1. Check `GET /broker/account?broker=live` returns the practice
   balance and currency.
2. List open positions (`GET /broker/positions?broker=live`) and
   check the `openPositions` shape (especially a hedged account).
3. Trigger a bad read (e.g. a revoked token) and confirm the
   adapter surfaces OANDA's reason instead of a generic failure.

## Storage: Postgres via DATABASE_URL

Plans, analyses, trade plans, monitoring sessions, voice
sessions, notifications, journal entries, backtest runs and the
paper broker account live in Postgres — one JSONB table per
collection (see `backend/migrations/001_initial.sql`), behind the
repository layer in `backend/repositories.py` and the store
classes in `backend/store.py`. The API shapes are unchanged
whatever the backend.

- **Seed** — `backend/data/strategies.json`. Committed to git. Ships
  the brief's default plan. A fresh database is seeded from it
  on first use (otherwise from the built-in default plan in
  `models.py`).
- **Production needs `DATABASE_URL`.** Production mode is
  `ENVIRONMENT=production` or running on Render (Render sets
  `RENDER=true` automatically). In production without
  `DATABASE_URL` the backend refuses to start — there is no
  silent fallback to ephemeral storage. Migrations
  (`backend/migrations/`) run at startup, and again with
  `python -m migrate`. See `backend/db.py`.
- **Dev / test use the in-memory fake** when `DATABASE_URL` is
  unset: nothing is written to disk, and restarting the process
  loses the data. Tests use the fake, or a test database when
  `TEST_DATABASE_URL` is set (see `backend/test_postgres_storage.py`).
- **The old JSON files are gone from the runtime path.**
  `backend/data/runtime/` is empty; the JSON-file persistence
  survives only as the explicit-path mode the existing tests
  construct against temp files. To move old runtime data into
  Postgres once, run the import script (it never deletes the
  JSON files — delete them by hand after verifying):
  `DATABASE_URL=... python -m scripts.import_json_runtime`
- **Voice audio is still local files** (`backend/data/runtime/voice/<session_id>/`,
  gitignored). The transcript lives in Postgres; production
  object storage for audio is an open item.

### Migration path (done — Postgres step, Dec 2026)

Auth is the single-user password login (Step 1,
`backend/auth.py`); the database is reached only from the backend
server via `DATABASE_URL`, and there are no per-user rows. The
versioned migrations in `backend/migrations/` are canonical.
Postgres via `DATABASE_URL` is the only persistence — see
`docs/PRODUCTION_SETUP.md` for the Render setup.

## Files

| File | What it is |
| --- | --- |
| `main.py` | FastAPI app: health, strategy routes, risk route, analysis routes, trade plan routes, monitoring session routes, voice routes, journal + performance + backtest routes, broker routes |
| `models.py` | Pydantic models mirroring `strategy_schema.json`, plus trade plan, monitoring session, voice and backtest request models |
| `store.py` | Repository-backed stores for plans, analysis log, trade plans, monitoring sessions, voice sessions, notifications, journal, backtests, broker (Postgres via `db.py`, in-memory fake in dev, legacy JSON files only for explicit-path test construction) |
| `repositories.py` | Repository layer: `MemoryRepository` (in-memory fake), `PostgresRepository` (JSONB tables via `DATABASE_URL`), JSON-file helpers for the legacy test path |
| `db.py` | Database config: production detection, `DATABASE_URL`, startup refusal without a database in production, versioned migrations |
| `migrations/001_initial.sql` | Initial Postgres schema (one JSONB table per collection + `app_meta` + `schema_migrations`) |
| `migrate.py` | `python -m migrate` — apply pending migrations |
| `scripts/import_json_runtime.py` | One-off import of old JSON runtime files into Postgres (never deletes the JSON files) |
| `test_postgres_storage.py` | Postgres-step tests: fake + live-DB repository round-trips, migrations, production refusal, import script, repo-backed stores |
| `broker.py` | Broker abstraction (read-only): PaperBroker account + OandaBroker (v20 practice adapter, read-only GETs) |
| `test_broker.py` | Read-only broker desk tests (account, status, positions, live 503s, order routes gone, confirm-entry places no order) |
| `risk_engine.py` | The deterministic risk engine — the only place risk numbers are computed |
| `performance.py` | Performance metrics as pure functions over the journal (live trades only) |
| `backtest.py` | Deterministic backtest engine: candle structure detection, signals, next-bar-open fills, Phase 3 management |
| `analysis.py` | Vision prompt builder, strict reading parser, rule evaluation |
| `vision.py` | Vision provider adapters (Step 4): OpenAI-compatible + Anthropic native Messages, env-only model names |
| `ai_usage.py` | AI spend tracking: per-call token/latency/cost estimate + hard `AI_DAILY_COST_CAP` check (Step 4) |
| `test_multimodel.py` | Step 4 tests: ensemble agree/disagree, second down, cap, second-not-called-on-WAIT, env-only models, Anthropic adapter shape |
| `vision_mock.py` | Mock vision provider for tests and offline demos |
| `trade_plans.py` | Trade plan management rules + status lifecycle |
| `monitoring.py` | Monitoring loop state machine — states, transitions, vetoes, management |
| `feed.py` | Price-feed interface + OANDA v20 read-only feed (Step 2) + deterministic simulated feed + legacy REST adapter |
| `test_feed_oanda.py` | OANDA feed tests — recorded fixtures, mapping, retries, cache, /feed/* endpoints, structure priority |
| `voice.py` | Voice provider abstraction (STT + TTS, OpenAI-compatible) |
| `voice_mock.py` | Mock voice provider for tests and offline demos |
| `voice_commands.py` | Grounded voice command handler — replies from live state, risk-increase refusal |
| `notifications.py` | Notification emit + optional webhook delivery (best-effort) |
| `strategy_schema.json` | JSON Schema contract for a trading plan |
| `test_risk_engine.py` | Engine tests, including the verified worked example |
| `test_strategies.py` | API tests via FastAPI TestClient |
| `test_analysis.py` | Analysis endpoint tests (mock provider, no API key needed) |
| `test_trade_plans.py` | Trade plan endpoint + lifecycle tests (mock provider) |
| `test_monitoring.py` | Monitoring loop tests — states, vetoes, management, feed honesty |
| `test_voice.py` | Voice session + command handler tests (mock provider, no API key needed) |
| `test_notifications.py` | Notification creation + webhook + read tests |
| `test_backtest.py` | Backtest engine tests (scripted candles, exact trades, no-lookahead, vetoes) + journal/performance/backtest API tests |
| `test_performance.py` | Performance metric math on a hand-built journal |
| `data/strategies.json` | Seed: the default plan |
| `requirements.txt` | fastapi, uvicorn, pydantic, pytest, httpx, python-multipart, itsdangerous, psycopg |
| `Dockerfile` | python:3.12-slim, uvicorn on port 8000 |
| `.env.example` | Placeholders only — no real credentials |

## Environment variables

| Variable | Default | What it does |
| --- | --- | --- |
| `DATABASE_URL` | — (unset = in-memory fake in dev) | Postgres connection string. **Required in production** — without it the backend refuses to start |
| `ENVIRONMENT` | — | `production` = production mode (also triggered by `RENDER` being set) |
| `TRADING_AI_STRATEGY_SEED` | `backend/data/strategies.json` | Seed file path (seeds a fresh database) |
| `TRADING_AI_STRATEGY_FILE` | `backend/data/runtime/strategies.json` | Legacy JSON path — only used when a store is constructed with an explicit path (tests) |
| `TRADING_AI_ANALYSIS_FILE` | `backend/data/runtime/analyses.json` | Legacy JSON path — explicit-path construction only (tests) |
| `TRADING_AI_TRADE_PLAN_FILE` | `backend/data/runtime/trade_plans.json` | Legacy JSON path — explicit-path construction only (tests) |
| `TRADING_AI_MONITORING_FILE` | `backend/data/runtime/monitoring_sessions.json` | Legacy JSON path — explicit-path construction only (tests) |
| `TRADING_AI_VOICE_FILE` | `backend/data/runtime/voice_sessions.json` | Legacy JSON path — explicit-path construction only (tests) |
| `TRADING_AI_VOICE_DIR` | `backend/data/runtime/voice/` | Recorded voice audio directory (recording on only) |
| `TRADING_AI_NOTIFICATION_FILE` | `backend/data/runtime/notifications.json` | Legacy JSON path — explicit-path construction only (tests) |
| `TRADING_AI_JOURNAL_FILE` | `backend/data/runtime/journal.json` | Legacy JSON path — explicit-path construction only (tests) |
| `TRADING_AI_BROKER_FILE` | `backend/data/runtime/broker.json` | Legacy JSON path — explicit-path construction only (tests) |
| `OANDA_API_KEY` | — (required for live broker + feed) | OANDA practice API token (read-only use) |
| `OANDA_ACCOUNT_ID` | — (required for live broker + feed) | OANDA practice account id |
| `OANDA_BASE_URL` | `https://api-fxpractice.oanda.com` | OANDA v20 practice host |
| `PAPER_ACCOUNT_BALANCE` | `10000` | Paper account starting balance (simulated funds only) |
| `OPENAI_API_KEY` | — (required for analysis) | Vision provider API key |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Vision provider endpoint |
| `ANALYSIS_PRIMARY_PROVIDER` | `openai` | Primary vision provider (`openai` \| `anthropic`); strongest model goes here (Step 4) |
| `ANALYSIS_SECOND_PROVIDER` | — (unset = single-model) | Second-opinion provider; ENTER needs both models to agree (Step 4) |
| `OPENAI_VISION_MODEL` | — (required for OpenAI) | Vision model name, env only — no hard-coded default |
| `ANTHROPIC_API_KEY` | — (required for Anthropic) | Anthropic API key |
| `ANTHROPIC_MODEL` | — (required for Anthropic) | Anthropic vision model name, env only |
| `AI_DAILY_COST_CAP` | — (unset = no cap) | Hard daily AI cost cap (USD estimate), checked before each call |
| `TRADING_KILL_SWITCH` | — (unset = off) | `true` forces STOP_TRADING for new entries regardless of the UI toggle (Step 6, docs/HARDENING.md) |
| `ANALYSIS_RATE_LIMIT_PER_MINUTE` | `30` | Analysis endpoint rate limit per client (429 + Retry-After) |
| `VOICE_RATE_LIMIT_PER_MINUTE` | `60` | Voice endpoint rate limit per client |
| `LOGIN_MAX_FAILED_ATTEMPTS` | `5` | Failed logins before lockout (persisted) |
| `LOGIN_LOCKOUT_MINUTES` | `15` | Login lockout duration |
| `API_DOCS_ENABLED` | — (dev on, prod off) | `true`/`false` override for /docs + /openapi.json |
| `VOICE_STT_MODEL` | `whisper-1` | Speech-to-text model (shares `OPENAI_API_KEY`) |
| `VOICE_TTS_MODEL` | `tts-1` | Text-to-speech model |
| `VOICE_TTS_VOICE` | `alloy` | Text-to-speech voice |
| `NOTIFY_WEBHOOK_URL` | — (unset = in-app only) | Webhook URL for notification forwarding |
| `FEED_PROVIDER` | — | Label for the chosen price feed |
| `FEED_API_KEY` | — (fallback only) | Generic REST feed key, used only when OANDA is not configured |
| `FEED_BASE_URL` | — | Price feed REST base URL |
| `CORS_ORIGINS` | `http://localhost:3000` | Allowed browser origins |
| `APP_PASSWORD` | — (required for login) | Single-user password (or set `APP_PASSWORD_HASH` instead) |
| `APP_PASSWORD_HASH` | — (preferred) | SHA-256 hex of the password; wins over `APP_PASSWORD` when set |
| `APP_COOKIE_SECRET` | — (required for login) | Long random secret that signs the session cookie |
| `COOKIE_SECURE` | `false` | `true` in production (HTTPS; first-party via the R1 /api proxy) |
| `COOKIE_SAMESITE` | `Lax` | `Lax` in production (R1 first-party proxy); `None` only for direct-API cross-origin mode, forces `Secure` on |
| `COOKIE_MAX_AGE_SECONDS` | `2592000` (30 days) | Session length in seconds |

All values in `.env.example` are placeholders. This repository
contains no real API keys, tokens, or credentials.

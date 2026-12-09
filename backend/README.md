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
Phase 7: broker integration — the product can place and manage
orders through a broker, with the risk engine as the gate and paper
trading as the safe default (PaperBroker + OANDA v20 practice
adapter in `broker.py`, execution gate in `execution.py`).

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
| `GET /broker/status` | Broker status: paper available, live configured/enabled, safety warning |
| `POST /broker/orders` | Place an order through the execution gate (201; 200 when the plan already has an order) |
| `GET /broker/orders` | Orders (`?broker=paper` default, `live` reads the broker) |
| `GET /broker/orders/{id}` | One order |
| `POST /broker/orders/{id}/cancel` | Cancel an order (filled orders cannot be cancelled — 409) |
| `GET /broker/positions` | Positions (`?broker=`, `?open_only=1`) |
| `POST /broker/positions/{id}/close` | Close a position; journals the outcome in R once and closes the linked plan |
| `GET /broker/account` | Account summary (paper balances only by default; `?broker=live` needs credentials) |
| `POST /broker/tick` | Feed one price tick to the paper broker (fills crossing limit orders) |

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
  `backend/data/runtime/analyses.json`. `GET /analyses` lists them.

### Vision provider configuration

The provider is any OpenAI-compatible chat-completions endpoint,
configured only by environment variables:

| Variable | Default | What it does |
| --- | --- | --- |
| `OPENAI_API_KEY` | — (required) | API key. Absent → HTTP 503 on analysis |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Chat-completions endpoint |
| `OPENAI_VISION_MODEL` | `gpt-4o` | Model used for chart reading |

The provider is `vision.OpenAICompatibleVisionProvider`; the prompt
is built in `analysis.build_vision_prompt` from the active plan, and
the model's JSON is validated strictly by
`analysis.parse_vision_reading`. Tests use `vision_mock.MockVisionProvider`
injected through FastAPI's dependency override — no API key needed.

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
| `feed_mode` | `simulated` | `simulated` (deterministic, labelled) or `live` (requires `FEED_API_KEY`; without it, creation is a 503) |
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

### Price feed (`feed.py`)

The feed is the source of truth for prices. Two implementations
behind one interface (`latest_price`, `recent_candles`):

- **SimulatedFeed** — deterministic. Either a scripted price path
  (`simulation_prices`, one price per tick) or a seeded random walk
  (`simulation_seed`, `simulation_start_price`). Every quote it
  returns carries `simulated: true` and the label
  `SIMULATED — not live market data`. It is for demos and tests —
  never present its prices as live market data.
- **RestFeedAdapter** — a generic REST skeleton for the real
  authorised broker / licensed market-data feed, configured only by
  environment variables (`FEED_PROVIDER`, `FEED_API_KEY`,
  `FEED_BASE_URL`). It expects `GET {base}/price?instrument=...`
  → `{"price": ...}` and `GET {base}/candles` →
  `{"candles": [...]}`. Every provider differs — adapt the adapter
  to the chosen provider's shapes before trading on it. Without
  `FEED_API_KEY`, live sessions refuse with HTTP 503; a live tick
  with no configured feed is a 503, never a silent fall-back to
  simulation.

Live screen-sharing (WebRTC frame sampling) is a later phase — this
loop works from ticks, not from a live screen share, and it never
executes a trade on its own. Broker execution arrived in Phase 7:
the only execution from a monitoring session is the trader's
explicit confirm with `?place_order=true` (paper only).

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
  dev). Production storage is the trader's private Supabase storage
  bucket (see docs/VOICE.md). The session UI must show whether
  recording is on or off — a visible indicator, not a buried
  setting.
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
  `"live"` uses the configured price feed's candles and is an honest
  503 without `FEED_API_KEY`, never a silent fall-back to
  simulation. Every candle's origin is labelled on the run.
* **Honesty rules:** fills are at the next bar's open with no
  slippage or commission modelled (the run record says so); the
  daily-trade limit is a live-session rule and is not enforced on a
  historical replay; backtest results describe the tested history
  only — past performance is not a promise — and are stored in
  their own store (`backend/data/runtime/backtests.json`), never in
  the journal and never counted in `GET /performance`.

### CORS

The frontend runs on `http://localhost:3000` in dev and calls this
API from the browser, so CORS allows that origin by default. Override
with the `CORS_ORIGINS` environment variable (comma-separated) in
production.

### Broker integration (`POST /broker/orders`, ...)

Paper trading is the default; live (OANDA practice) execution is
gated three ways. The broker abstraction lives in `broker.py`, the
execution gate in `execution.py`.

**The broker contract.** One interface, two implementations:

| | PaperBroker | OandaBroker |
| --- | --- | --- |
| What it is | Deterministic simulated execution, persisted in `backend/data/runtime/broker.json` | Adapter skeleton for the OANDA v20 REST API, practice host `api-fxpractice.oanda.com` |
| Needs | Nothing — always available | `OANDA_API_KEY` + `OANDA_ACCOUNT_ID` (env only) |
| Market order | Fills immediately **at the requested price** (documented simulation assumption — a real fill is never at a guaranteed price) | `POST /v3/accounts/{id}/orders`, `type: MARKET`, `timeInForce: FOK` |
| Limit order | Fills at its limit price only when a price tick crosses it (BUY: price ≤ limit; SELL: price ≥ limit), via `POST /broker/tick` or a `current_price` that already crosses | Same endpoint, `type: LIMIT`, `timeInForce: GTC`, `price` = limit |
| Units | Lots from the risk engine | Lots × 100,000 base-currency units, signed (positive BUY, negative SELL); `EUR/USD` → `EUR_USD` |
| SL / TP | Stored on the order and position | `stopLossOnFill` / `takeProfitOnFill` on the order |
| Cancel | Pending orders only (409 on a filled order) | `PUT /v3/accounts/{id}/orders/{orderID}/cancel` |
| Positions | Track entry, SL/TP, last price, unrealised P&L in R; close at the given exit price | `GET .../openPositions`; close by instrument: `PUT .../positions/{instrument}/close` with `longUnits: ALL` / `shortUnits: ALL` |
| Account | Paper balance only, starting at `PAPER_ACCOUNT_BALANCE` (default 10000), moved only by realised paper closes | `GET /v3/accounts/{id}/summary` (`balance`, `currency`, `NAV`, `marginAvailable`) |
| Label | `PAPER — simulated execution, not a real broker` | `LIVE — real broker order (OANDA practice)` |

**Safety rules, enforced in code and tested:**

- **Paper is the default.** A live order needs ALL of: credentials
  configured, `LIVE_TRADING_ENABLED=true` on the backend, and
  `live_trading_confirmed: true` on the order itself. Missing
  credentials is a **503**; live not enabled/confirmed is a **403**.
  A refused live order is never silently downgraded to paper and
  never silently executed live.
- **The risk engine gates every order.** `place_order_from_plan` /
  `place_order_from_levels` re-run the levels through
  `risk_engine.calculate_trade` under the enforcing plan's minimum
  RR and maximum account risk. A veto is a **422** with the reasons
  — no order is placed. Units and risk amount come from that
  calculation.
- **Nothing auto-executes.** Orders are placed only from
  `POST /broker/orders` or from a monitoring confirm with
  `?place_order=true` (paper only, and only from CONFIRMATION with
  a linked trade plan). A tick never places an order; a limit order
  fills only on an explicit `POST /broker/tick`.
- **A plan is executed once.** A plan with a non-cancelled order
  linked returns that order (200, `created: false`); a closed plan
  is a 409.
- **A position close is journaled exactly once.** Closing a paper
  position computes the outcome in R from the exit price, writes it
  to the one journal (source `broker_close`, deduped on the trade
  plan id), and closes the linked trade plan with it. A second
  close is a 409.

**Placing an order (`POST /broker/orders`).** Exactly one source:

| Source | Body | What happens |
| --- | --- | --- |
| Trade plan | `trade_plan_id` (+ `broker`, `entry_type`, `live_trading_confirmed`, optional `current_price`) | Levels, instrument and sizing come from the plan; the gate re-validates them. A filled order activates the plan. |
| Manual levels | `direction`, `instrument`, `entry`, `stop_loss`, `take_profit` (+ optional `take_profit_2`, balance, risk %) | Levels are re-validated under the named (or active) plan's rules. Missing fields are a 422. |

Give exactly one source: both is a 422.

**Monitoring confirm (`POST /monitoring/sessions/{id}/confirm-entry?place_order=true`).**
Places a paper order from the linked trade plan through the gate
*before* confirming entry, so a refused placement leaves the
session untouched (still CONFIRMATION). No linked trade plan is a
409. The response is the session plus `order` and
`order_placed: true`. Default (`place_order` absent/false):
confirming alone never trades, and a live order is never placed
from a monitoring confirm.

**OANDA practice setup:**

1. Create a practice account at OANDA.
2. In the OANDA Hub, generate a personal access token (Manage API
   Access) and note the account id (format `101-001-1234567-001`).
3. Set `OANDA_API_KEY` and `OANDA_ACCOUNT_ID` in the backend's
   `.env`. Never commit `.env`.
4. Only when you want real orders to be possible at all, set
   `LIVE_TRADING_ENABLED=true`. Each live order still needs its own
   explicit confirmation (`live_trading_confirmed: true`).

**What still needs a live practice run (unverified):** no live
OANDA call has been made from this code yet. Before trusting it
with practice money, run this checklist against a practice account
and fix what differs:

1. Place a small market order and check the response actually
   carries `orderCreateTransaction.id` and
   `orderFillTransaction.price` as `place_order` expects; if OANDA
   returns a different shape, adjust the parsing.
2. Place a limit order, list it (`GET /broker/orders?broker=live`),
   and cancel it — check the cancel response shape.
3. List open positions and close one by instrument; check the
   `openPositions` shape (especially a hedged account) and the
   close response, and confirm the outcome in R is computed from
   the linked plan's levels and the fill price.
4. Check `GET /broker/account?broker=live` returns the practice
   balance and currency.
5. Trigger a rejected order (e.g. an absurd size) and read the
   error body — confirm the adapter surfaces OANDA's reason instead
   of a generic failure.
6. Confirm a live order attempted with `LIVE_TRADING_ENABLED`
   unset is still refused (403) even with valid credentials.

Until that checklist is done, use paper.

## Storage: JSON file now, Supabase next

Phase 1 stores plans in a JSON file — deliberately simple, so the
product works with no database yet.

- **Seed** — `backend/data/strategies.json`. Committed to git. Ships
  the brief's default plan (scalping, Forex, 15M/5M, market structure
  + liquidity + order blocks, min RR 1:2, max risk 1%, max 3
  trades/day), active from the start.
- **Runtime** — `backend/data/runtime/strategies.json`. Written by the
  API on every create/update/delete/activate, atomically (temp file +
  rename). The `runtime/` directory is gitignored, so local edits never
  land in the repository. The same pattern holds for the other stores,
  all under `backend/data/runtime/` (gitignored): `analyses.json`,
  `trade_plans.json`, `monitoring_sessions.json`,
  `voice_sessions.json`, `notifications.json`, `journal.json` (the one
  journal — trade-plan closes, monitoring exits, voice logs,
  broker closes) and `backtests.json` (backtest runs, kept separate
  from the journal so backtest trades can never be counted as live
  performance) and `broker.json` (paper orders, paper positions and
  the paper account — live orders are never stored there).
- **Read order** — runtime file if it exists, otherwise the seed file,
  otherwise the built-in default plan in `models.py`. A corrupt entry
  is skipped, never fatal.

### Migration path to Supabase

The tables already exist in `supabase/schema.sql` (`strategies`,
`analyses`, `journal_entries`, `voice_sessions`,
`performance_snapshots`) with row-level security. To migrate:

1. Apply `supabase/schema.sql` in the Supabase SQL editor and enable
   RLS on every table.
2. Replace `store.StrategyStore` with a Supabase-backed store behind
   the same method names (`list`, `get`, `get_active`, `create`,
   `update`, `delete`, `activate`). The API in `main.py` and the
   Pydantic models in `models.py` do not change.
3. Copy the plans from `backend/data/runtime/strategies.json` (or the
   seed) into the `strategies` table, preserving ids and the active
   plan.
4. Delete the JSON files and remove the `backend/data/runtime/`
   gitignore entry once the database is the source of truth.

## Files

| File | What it is |
| --- | --- |
| `main.py` | FastAPI app: health, strategy routes, risk route, analysis routes, trade plan routes, monitoring session routes, voice routes, journal + performance + backtest routes, broker routes |
| `models.py` | Pydantic models mirroring `strategy_schema.json`, plus trade plan, monitoring session, voice, backtest and broker order request models |
| `store.py` | JSON-file store for plans (seed + runtime), analysis log, trade plan store, monitoring session store, journal store, backtest store, broker store |
| `broker.py` | Broker abstraction: PaperBroker (deterministic simulated execution) + OandaBroker (v20 practice adapter skeleton) |
| `execution.py` | Execution gate: re-validates levels through the risk engine, idempotency, routes paper/live |
| `test_broker.py` | Paper broker + broker API tests (fills, limit crossing, vetoes, live refusals, idempotency, position close → journal + plan close, monitoring confirm place-order) |
| `test_execution.py` | Execution gate tests (idempotency, vetoes, closed plans, live refusals) |
| `risk_engine.py` | The deterministic risk engine — the only place risk numbers are computed |
| `performance.py` | Performance metrics as pure functions over the journal (live trades only) |
| `backtest.py` | Deterministic backtest engine: candle structure detection, signals, next-bar-open fills, Phase 3 management |
| `analysis.py` | Vision prompt builder, strict reading parser, rule evaluation |
| `vision.py` | Vision provider abstraction + OpenAI-compatible implementation |
| `vision_mock.py` | Mock vision provider for tests and offline demos |
| `trade_plans.py` | Trade plan management rules + status lifecycle |
| `monitoring.py` | Monitoring loop state machine — states, transitions, vetoes, management |
| `feed.py` | Price-feed interface + deterministic simulated feed + REST adapter skeleton |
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
| `requirements.txt` | fastapi, uvicorn, pydantic, pytest, httpx, python-multipart |
| `Dockerfile` | python:3.12-slim, uvicorn on port 8000 |
| `.env.example` | Placeholders only — no real credentials |

## Environment variables

| Variable | Default | What it does |
| --- | --- | --- |
| `TRADING_AI_STRATEGY_SEED` | `backend/data/strategies.json` | Seed file path |
| `TRADING_AI_STRATEGY_FILE` | `backend/data/runtime/strategies.json` | Runtime file path |
| `TRADING_AI_ANALYSIS_FILE` | `backend/data/runtime/analyses.json` | Analysis log path |
| `TRADING_AI_TRADE_PLAN_FILE` | `backend/data/runtime/trade_plans.json` | Trade plan store path |
| `TRADING_AI_MONITORING_FILE` | `backend/data/runtime/monitoring_sessions.json` | Monitoring session store path |
| `TRADING_AI_VOICE_FILE` | `backend/data/runtime/voice_sessions.json` | Voice session store path |
| `TRADING_AI_VOICE_DIR` | `backend/data/runtime/voice/` | Recorded voice audio directory (recording on only) |
| `TRADING_AI_NOTIFICATION_FILE` | `backend/data/runtime/notifications.json` | Notification store path |
| `TRADING_AI_JOURNAL_FILE` | `backend/data/runtime/journal.json` | Journal store path |
| `TRADING_AI_BROKER_FILE` | `backend/data/runtime/broker.json` | Broker store path (paper orders, positions, paper account) |
| `OANDA_API_KEY` | — (required for live broker) | OANDA practice API token |
| `OANDA_ACCOUNT_ID` | — (required for live broker) | OANDA practice account id |
| `OANDA_BASE_URL` | `https://api-fxpractice.oanda.com` | OANDA v20 practice host |
| `LIVE_TRADING_ENABLED` | `false` | Must be `true` for any live order to be possible (plus a per-order confirmation) |
| `PAPER_ACCOUNT_BALANCE` | `10000` | Paper account starting balance (simulated funds only) |
| `OPENAI_API_KEY` | — (required for analysis) | Vision provider API key |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Vision provider endpoint |
| `OPENAI_VISION_MODEL` | `gpt-4o` | Model used for chart reading |
| `VOICE_STT_MODEL` | `whisper-1` | Speech-to-text model (shares `OPENAI_API_KEY`) |
| `VOICE_TTS_MODEL` | `tts-1` | Text-to-speech model |
| `VOICE_TTS_VOICE` | `alloy` | Text-to-speech voice |
| `NOTIFY_WEBHOOK_URL` | — (unset = in-app only) | Webhook URL for notification forwarding |
| `FEED_PROVIDER` | — | Label for the chosen price feed |
| `FEED_API_KEY` | — (required for live monitoring) | Price feed API key |
| `FEED_BASE_URL` | — | Price feed REST base URL |
| `CORS_ORIGINS` | `http://localhost:3000` | Allowed browser origins |
| `APP_PASSWORD` | — (required for login) | Single-user password (or set `APP_PASSWORD_HASH` instead) |
| `APP_PASSWORD_HASH` | — (preferred) | SHA-256 hex of the password; wins over `APP_PASSWORD` when set |
| `APP_COOKIE_SECRET` | — (required for login) | Long random secret that signs the session cookie |
| `COOKIE_SECURE` | `false` | `true` in production (HTTPS, cross-origin) |
| `COOKIE_SAMESITE` | `Lax` | `None` in production (Vercel → Render); forces `Secure` on |
| `COOKIE_MAX_AGE_SECONDS` | `2592000` (30 days) | Session length in seconds |

All values in `.env.example` are placeholders. This repository
contains no real API keys, tokens, or credentials.

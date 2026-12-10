# Architecture

## Overview

Trading AI is a personal trading assistant, not a signal service. The
trader shares a screen (or a chart screenshot); the system analyses the
market against the trader's own saved plan and returns a verdict —
BUY, SELL, or NO TRADE — with the reasoning and the risk numbers. After
a verdict it keeps monitoring: waiting for confirmation, then managing
an open trade with ongoing instructions.

```text
Trader's screen (TradingView / MT5 / any platform)
        │  screen share (WebRTC) or screenshot upload
        ▼
┌──────────────────────┐
│  Ingest              │  Frame capture, instrument + timeframe detection
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│  Vision analysis     │  Multimodal model reads structure, zones,
│                      │  liquidity, order blocks, FVGs
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│  Multi-timeframe     │  Higher timeframe → lower timeframe:
│  engine              │  bias from HTF, confirmation on LTF
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│  Strategy library    │  ICT, SMC, + registry (JSON). Each strategy
│                      │  defines its own entry/confirmation rules.
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│  Deterministic risk  │  Entry/SL/TP distances, RR, risk amount,
│  engine              │  position size. Pure arithmetic. Vetoes any
│                      │  setup that fails the plan.
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│  Monitoring loop     │  State machine: IDLE → WATCHING → WAITING →
│                      │  CONFIRMATION → IN_TRADE → MANAGING → EXITED
└──────────┬───────────┘
           ▼
┌──────────────────────┐
│  Assistant           │  Voice + text instructions, alerts,
│                      │  journal, performance dashboard
└──────────────────────┘
```

## Components

### 1. Screen capture / WebRTC ingest

- **On-demand mode:** the trader uploads a chart screenshot. The
  backend runs one analysis pass and returns a verdict.
- **Live mode:** the trader shares their screen over WebRTC. The
  backend samples frames at a configurable interval (e.g. every 2–5
  seconds, or on a new candle close) and feeds the monitoring loop.
- Frames are processed in memory where possible; stored frames are the
  trader's own data, kept only with their consent and deletable on
  request.
- Instrument and timeframe are detected from the chart image, then
  confirmed against the licensed market-data feed — the feed is the
  source of truth for prices, never the pixels.

### 2. Vision analysis

- A multimodal vision model interprets the chart image: trend and
  market structure, support/resistance zones, liquidity pools, order
  blocks, fair value gaps, and the current price relative to those
  levels.
- The model outputs **structured observations** (levels, structure
  state, sweep detected yes/no), never raw trade numbers. All numbers
  are derived downstream by deterministic code.
- A vision observation that contradicts the market-data feed (wrong
  instrument, stale price, misread level) is treated as a veto: the
  analysis fails safe to NO TRADE.

### 3. Multi-timeframe engine

Analysis runs top-down, higher timeframe to lower:

1. **Higher timeframe (e.g. 1H / 4H / Daily)** — establishes bias:
   market structure direction, key liquidity, premium vs discount.
2. **Execution timeframe (e.g. 15M)** — looks for the setup forming:
   liquidity sweep, displacement, market structure shift.
3. **Lower timeframe (e.g. 5M / 1M)** — confirms entry: retest, order
   block tap, confirmation candle.

A setup is only valid when the higher timeframe bias and the lower
timeframe confirmation agree. If they conflict, the verdict is NO TRADE
(or WAITING, if the conflict is expected to resolve).

### 4. Strategy library

- Strategies are data, not hard-coded branches. Each strategy is a
  record in the registry (`docs/STRATEGIES.md`, `backend/strategy_schema.json`)
  defining: concepts used, entry conditions, confirmation rules,
  invalidation point, stop-loss rule, and minimum risk-to-reward.
- Shipped first: **ICT** and **SMC**. Others are added by adding a
  registry entry.
- The trader's saved plan selects one strategy (or a combination) and
  its parameters. The engine evaluates every setup against that plan
  only — no generic signals.

### 5. Deterministic risk engine

`backend/risk_engine.py` — the only place risk numbers are computed.

- Inputs: entry, stop loss, take profit, account balance, risk
  percentage, pip size, pip value per lot.
- Outputs: risk distance (pips), reward distance (pips), risk-to-reward
  ratio, risk amount (account currency), position size (lots).
- Rules enforced here: minimum RR from the plan, maximum account risk,
  maximum trades per day, level geometry (stop loss beyond the
  invalidation point, take profit beyond entry in the trade direction).
- Any failure returns a veto with a reason. The AI never overrides a
  veto, and the AI never invents a risk figure.

### 6. Monitoring loop

A state machine that keeps watching after every verdict. See
[MONITORING_LOOP.md](MONITORING_LOOP.md).

- **WAITING:** conditions partial — tell the user to wait, keep
  monitoring.
- **CONFIRMATION:** all conditions met — issue BUY/SELL with levels.
- **MANAGING:** trade open — ongoing instructions: hold, move stop
  loss, take partial profit, exit.

### 7. Voice pipeline

WebRTC audio in both directions, speech-to-text for the trader,
text-to-speech for the assistant, push-to-talk and continuous modes.
Sessions can be recorded (audio + transcript) and linked to journal
entries. See [VOICE.md](VOICE.md).

### 8. Trade journal + performance

- Every analysis and every instructed trade is logged: setup, rules
  checked, verdict, levels, outcome in R.
- The performance dashboard (win rate, average R, drawdown, strategy
  breakdown) is computed **only** from the trader's own logged trades.
  Nothing is seeded, simulated, or presented as a promise.

### 9. Broker / licensed market-data feed — the data foundation

- **All prices, candles and executions come from an authorised broker
  or licensed market-data feed.** The feed is the foundation of the
  product.
- **TradingView terms restrict automated extraction and machine-driven
  processing of its chart content and market data without appropriate
  authorisation.** Do not design around scraping TradingView, screen
  scraping its data, or automating its interface. Screen analysis is a
  visual input the trader provides; the feed is the authoritative data
  source.
- Broker integration (Phase 7) is optional. Paper trading is the
  default; any live execution requires explicit trader consent per
  action (credentials configured + live trading explicitly enabled +
  per-order confirmation) and hard risk limits — the risk engine
  re-validates every order and a veto means no order.

## Data flow (live mode)

```text
Screen share ──► frame sampler ──► vision ──► structure observations
                                                      │
Licensed feed ──► candles/prices ──────────────────────┤
                                                      ▼
                              multi-timeframe engine + strategy rules
                                                      │
                              deterministic risk engine (veto or levels)
                                                      │
                              monitoring loop state machine
                                                      │
                              voice/text instruction ──► trader
                                                      │
                              journal + performance ◄──┘
```

## Security

- **No secrets in the repository.** API keys, tokens and database
  credentials live in environment variables (`.env`, never committed).
  `.env.example` files carry placeholders only.
- **Database access is server-only.** The Postgres database is
  reached only from the backend, via `DATABASE_URL`; the
  frontend never talks to it. The product is single-user by
  design (one password login, Step 1), so there are no per-user
  rows and no row-level security — the database is private to
  this one trader's backend. See `backend/migrations/`.
- **Least privilege** for broker/feed credentials: read-only scopes
  where possible; execution (if ever added) behind explicit per-action
  consent and hard risk caps.
- **User data ownership:** chart images, voice recordings and journals
  belong to the trader. Export and delete must be available.
- **No financial advice:** the product analyses the trader's own rules
  against their own charts. It must not present itself as a licensed
  adviser, and selling signals/advice to the public may be regulated —
  check before taking money.
- **Audit trail:** every verdict records the rules checked, the
  observations, the risk-engine inputs and the veto reasons, so any
  instruction can be reconstructed after the fact.

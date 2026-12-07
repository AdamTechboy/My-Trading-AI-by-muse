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
| 2 | Chart screenshot analysis | Not started |
| 3 | Automated entry, SL, TP and RR calculations | Engine built (`backend/risk_engine.py`); wired to the active plan in Phase 1 |
| 4 | Live screen-sharing and continuous analysis | Not started |
| 5 | Voice interaction and notifications | Not started |
| 6 | Backtesting and performance tracking | Not started |
| 7 | Optional broker integration | Not started |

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

## Voice

Voice-to-voice chat over WebRTC, with push-to-talk and continuous modes,
and optional session recording linked to journal entries.

See [docs/VOICE.md](docs/VOICE.md).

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
│   ├── main.py         # health, strategy routes, risk route
│   ├── models.py       # Pydantic models (mirror strategy_schema.json)
│   ├── store.py        # JSON-file plan store (seed + runtime)
│   ├── risk_engine.py
│   ├── test_risk_engine.py
│   ├── test_strategies.py
│   ├── strategy_schema.json
│   ├── data/
│   │   └── strategies.json   # seed: the default plan
│   ├── requirements.txt
│   ├── Dockerfile
│   └── .env.example
├── frontend/           # Next.js + TypeScript
│   ├── app/page.tsx    # five-tab shell
│   ├── components/
│   │   ├── StrategyTab.tsx
│   │   └── RiskCalcTab.tsx
│   └── lib/api.ts      # typed API client (no risk maths here)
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

Then open http://localhost:3000. The Strategy and Risk calc tabs
call the backend at `NEXT_PUBLIC_API_URL` (default
`http://localhost:8000`); if the backend is not running they show a
clear on-screen message instead of crashing. Set the URL in
`frontend/.env.local` for any other environment.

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

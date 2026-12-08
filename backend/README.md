# Trading AI — backend

FastAPI backend. Phase 1: trading strategy configuration plus the
deterministic risk engine. Phase 2: chart screenshot analysis — a
vision model reads the chart against the active plan and the risk
engine validates every number before a verdict is returned. Phase 3:
executable trade plans — an approved setup packaged with levels,
engine numbers and management rules, with a lifecycle the Phase 4
monitoring loop will act on.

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
| `GET /health` | Liveness check |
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

### CORS

The frontend runs on `http://localhost:3000` in dev and calls this
API from the browser, so CORS allows that origin by default. Override
with the `CORS_ORIGINS` environment variable (comma-separated) in
production.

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
  land in the repository.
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
| `main.py` | FastAPI app: health, strategy routes, risk route, analysis routes, trade plan routes |
| `models.py` | Pydantic models mirroring `strategy_schema.json`, plus trade plan models |
| `store.py` | JSON-file store for plans (seed + runtime), analysis log, trade plan store |
| `risk_engine.py` | The deterministic risk engine — the only place risk numbers are computed |
| `analysis.py` | Vision prompt builder, strict reading parser, rule evaluation |
| `vision.py` | Vision provider abstraction + OpenAI-compatible implementation |
| `vision_mock.py` | Mock vision provider for tests and offline demos |
| `trade_plans.py` | Trade plan management rules + status lifecycle |
| `strategy_schema.json` | JSON Schema contract for a trading plan |
| `test_risk_engine.py` | Engine tests, including the verified worked example |
| `test_strategies.py` | API tests via FastAPI TestClient |
| `test_analysis.py` | Analysis endpoint tests (mock provider, no API key needed) |
| `test_trade_plans.py` | Trade plan endpoint + lifecycle tests (mock provider) |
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
| `OPENAI_API_KEY` | — (required for analysis) | Vision provider API key |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Vision provider endpoint |
| `OPENAI_VISION_MODEL` | `gpt-4o` | Model used for chart reading |
| `CORS_ORIGINS` | `http://localhost:3000` | Allowed browser origins |

All values in `.env.example` are placeholders. This repository
contains no real API keys, tokens, or credentials.

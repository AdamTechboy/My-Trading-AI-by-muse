# Trading AI — backend

FastAPI backend. Phase 1: trading strategy configuration plus the
deterministic risk engine.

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

### Strategy enforcement

`POST /risk/calculate` accepts an optional `strategy_id`. When given,
the named plan's **minimum risk-to-reward** and **maximum account
risk %** are enforced instead of the request's own values, and the
response names the plan in `strategy_enforced`. A response with
`approved: false` must never be presented as a valid trade.

Validation rejects invalid plans with a 422: minimum RR below 1.0 (a
plan demanding less reward than risk is not a plan), risk % above 100,
empty entry conditions, or unknown style / stop-loss rule values.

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
| `main.py` | FastAPI app: health, strategy routes, risk route |
| `models.py` | Pydantic models mirroring `strategy_schema.json` |
| `store.py` | JSON-file store for plans (seed + runtime) |
| `risk_engine.py` | The deterministic risk engine — the only place risk numbers are computed |
| `strategy_schema.json` | JSON Schema contract for a trading plan |
| `test_risk_engine.py` | Engine tests, including the verified worked example |
| `test_strategies.py` | API tests via FastAPI TestClient |
| `data/strategies.json` | Seed: the default plan |
| `requirements.txt` | fastapi, uvicorn, pydantic, pytest, httpx |
| `Dockerfile` | python:3.12-slim, uvicorn on port 8000 |
| `.env.example` | Placeholders only — no real credentials |

## Environment variables

| Variable | Default | What it does |
| --- | --- | --- |
| `TRADING_AI_STRATEGY_SEED` | `backend/data/strategies.json` | Seed file path |
| `TRADING_AI_STRATEGY_FILE` | `backend/data/runtime/strategies.json` | Runtime file path |
| `CORS_ORIGINS` | `http://localhost:3000` | Allowed browser origins |

All values in `.env.example` are placeholders. This repository
contains no real API keys, tokens, or credentials.

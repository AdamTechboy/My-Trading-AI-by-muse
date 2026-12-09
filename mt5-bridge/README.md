# MT5 bridge — read-only local service (Feature 7)

A small FastAPI service that lets the Trading AI app **read** candles,
account state, symbol info and open positions from a MetaTrader 5
terminal running on the same machine. It can never place, modify or
close a trade.

## Why a bridge, and why it is local-only

The `MetaTrader5` Python package talks to a terminal on the same
computer, and it ships Windows wheels only. The deployed backend
(Render) cannot reach your terminal, and the bridge never calls the
backend. Instead the **frontend calls the bridge directly from the
browser** when a bridge URL is set in the Broker page
(`frontend/lib/mt5-bridge.ts`, default `http://127.0.0.1:8001`,
stored in `localStorage`). When the bridge is offline the app falls
back to chart screenshots — nothing in the screenshot flow changed.

## Read-only, by construction

* Every route is GET. There is no POST, PUT, DELETE or PATCH route.
  `backend/test_mt5_bridge.py` inventories the route table and fails
  if any non-GET route appears.
* The adapter (`mt5_adapter.py`) calls only these MT5 functions:
  `initialize`, `terminal_info`, `account_info`, `symbol_info`,
  `symbol_select`, `copy_rates_from_pos`, `positions_get`,
  `last_error`. No function that can change state is imported or
  called. The tests assert the forbidden names never appear in this
  service's source, and a recording fake MT5 module proves no other
  MT5 function is touched while serving every endpoint.

## Setup (Windows PC with the MT5 terminal)

Requirements: Windows 10/11 64-bit, 64-bit Python 3.6–3.14 (3.12 or
3.13 recommended), MetaTrader 5 terminal installed and logged in.

```powershell
cd mt5-bridge
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Then check it answers:

```powershell
curl http://127.0.0.1:8001/health
```

Expected: `{"status":"ok","service":"mt5-bridge",
"terminal_connected":true, ...}`. If the terminal is not running,
`terminal_connected` is `false` and the other endpoints answer 503 —
start MT5 and log in, then retry (no restart of the bridge needed).

## Endpoints (all GET)

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Bridge up? Terminal connected? Never raises. |
| `GET /candles?symbol=EURUSD&tfs=M15,H1&count=100` | OHLCV candles per timeframe, oldest first. Timeframes M1..MN1. `count` 1–1000, default 100. |
| `GET /account` | Balance, equity, margin, login, currency, server. |
| `GET /symbol?symbol=EURUSD` | Tick value, tick size, contract size, digits, live bid/ask. |
| `GET /positions` | Open positions, read-only. Optional `?symbol=EURUSD`. |

Errors: 400 unknown timeframe / bad params, 404 unknown symbol,
502 terminal read failed, 503 terminal not running / package missing.

Candle shape matches the backend's `feed.Candle` (`time` ISO UTC,
`open`, `high`, `low`, `close`, plus `tick_volume` /
`real_volume`) so Feature 8 (structure engine) and Feature 12
(backtest) can consume bridge candles directly. The frontend seam
for that is `fetchBridgeCandles` in `frontend/lib/mt5-bridge.ts`:
`getBridgeCandles(url, symbol, timeframe, count) -> MT5Candle[]`.

## Environment variables

| Variable | Default | What it does |
| --- | --- | --- |
| `MT5_BRIDGE_PORT` | `8001` | Listen port. |
| `MT5_BRIDGE_CORS_ORIGINS` | `http://localhost:3000` | Comma-separated browser origins allowed to call the bridge. Add the deployed frontend origin (e.g. the Vercel URL) if the deployed app should be allowed to reach a local bridge. |

No secrets exist for this service. Nothing here needs an API key,
password or token — the terminal is already logged in by the user.

## Tests

The bridge has no terminal here (Linux, no MT5), so tests run
against a fake MT5 module that implements the same small surface:

```bash
cd backend
.venv/bin/python -m pytest test_mt5_bridge.py -q
```

Covered: endpoint shapes (candles, account, symbol, positions),
validation (400/404/422/503), the GET-only route inventory, the
forbidden-function source scan, the recording-fake proof that no
other MT5 function is touched, and the candle shape matching the
backend `Candle` fields.

## Live verification — still open (needs the user's Windows PC)

The bridge has **not** been tested against a real MT5 terminal yet.
To close this item, on the Windows PC:

1. Start MT5, log in, run the bridge (`python main.py`).
2. `GET /health` → `terminal_connected: true`.
3. `GET /candles?symbol=EURUSD&tfs=M15&count=5` → 5 candles, oldest
   first, prices matching the chart.
4. `GET /account` → balance/equity matching the terminal.
5. `GET /symbol?symbol=EURUSD` → tick value / tick size present.
6. Open a demo position in MT5 → `GET /positions` lists it.
7. In the app (local, `npm run dev`), Broker page → set the bridge
   URL → status, account and positions appear.
8. Stop the bridge → the Broker page shows "bridge offline" and the
   app keeps working on screenshots.

Do not claim the bridge works live until those eight checks pass.

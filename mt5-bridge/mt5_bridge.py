"""Read-only MT5 bridge service (FastAPI).

A small local service that lets the Trading AI app read candles,
account state, symbol info and open positions from a MetaTrader 5
terminal running on the SAME machine. It binds to 127.0.0.1 only and
registers GET routes only.

Read-only, by construction:

* Every route is GET. There is no POST, PUT, DELETE or PATCH route in
  this file — ``backend/test_mt5_bridge.py`` inventories the route
  table and fails if any non-GET route appears.
* The service never calls any MT5 function that can change state.
  The adapter (``mt5_adapter.py``) uses only ``initialize``,
  ``terminal_info``, ``account_info``, ``symbol_info``,
  ``symbol_select``, ``copy_rates_from_pos``, ``positions_get`` and
  ``last_error``. The tests assert the forbidden names never appear
  in this service's source.

Local-only, by design (checklist D3): the bridge lives on the user's
Windows PC next to the MT5 terminal. The deployed backend (Render)
cannot reach it, and the bridge never calls the backend. The frontend
calls it directly from the browser when a bridge URL is set
(``frontend/lib/mt5-bridge.ts``, default
``http://127.0.0.1:8001``); when the bridge is offline the app falls
back to chart screenshots.

Environment variables (names only; no secrets exist for this service):

* ``MT5_BRIDGE_PORT`` — listen port, default 8001.
* ``MT5_BRIDGE_CORS_ORIGINS`` — comma-separated origins allowed to
  call the bridge from the browser, default
  ``http://localhost:3000``. Add the deployed frontend origin here
  if the Vercel app should be allowed to reach a local bridge.
"""

from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from mt5_adapter import (
    DEFAULT_CANDLES,
    MAX_CANDLES,
    TIMEFRAME_CONSTANTS,
    MT5Adapter,
    MT5Error,
    MT5SymbolNotFoundError,
    MT5UnavailableError,
)

SERVICE_NAME = "mt5-bridge"


def cors_origins() -> list[str]:
    """Origins allowed to call the bridge from the browser."""
    raw = os.environ.get(
        "MT5_BRIDGE_CORS_ORIGINS", "http://localhost:3000"
    )
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(adapter: MT5Adapter | None = None) -> FastAPI:
    """Build the bridge app (``adapter`` is injectable for tests)."""
    adapter = adapter or MT5Adapter()
    app = FastAPI(title="MT5 Bridge (read-only)", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        # GET only: the bridge never accepts a state-changing request,
        # so preflight only ever needs GET.
        allow_methods=["GET"],
        allow_headers=["*"],
    )
    app.state.mt5 = adapter

    @app.get("/health")
    def health() -> dict:
        """Bridge up? Terminal connected? Never raises."""
        info = adapter.health()
        return {"status": "ok", "service": SERVICE_NAME, **info}

    @app.get("/candles")
    def candles(
        symbol: str = Query(..., min_length=1),
        tfs: str = Query(
            ..., min_length=1, description="Comma list, e.g. M15,H1"
        ),
        count: int = Query(DEFAULT_CANDLES, ge=1, le=MAX_CANDLES),
    ) -> dict:
        """OHLCV candles per timeframe, oldest first.

        Example: ``/candles?symbol=EURUSD&tfs=M15,H1&count=100``.
        """
        seen: list[str] = []
        for tf in tfs.split(","):
            tf = tf.strip().upper()
            if tf and tf not in seen:
                seen.append(tf)
        if not seen:
            raise HTTPException(
                status_code=400,
                detail="tfs must list at least one timeframe "
                "(e.g. tfs=M15,H1)",
            )
        unknown = [tf for tf in seen if tf not in TIMEFRAME_CONSTANTS]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"unknown timeframe(s): {', '.join(unknown)}",
            )
        try:
            return adapter.get_candles(symbol, seen, count)
        except MT5SymbolNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except MT5UnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except MT5Error as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/account")
    def account() -> dict:
        """Balance, equity, margin and login for the terminal account."""
        try:
            return adapter.get_account()
        except MT5UnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except MT5Error as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/symbol")
    def symbol(symbol: str = Query(..., min_length=1)) -> dict:
        """Tick value, tick size, contract size and live quote."""
        try:
            return adapter.get_symbol(symbol)
        except MT5SymbolNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except MT5UnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except MT5Error as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/positions")
    def positions(
        symbol: str | None = Query(None, min_length=1),
    ) -> dict:
        """Open positions, read-only. Optional ``?symbol=EURUSD``."""
        try:
            return {"positions": adapter.get_positions(symbol)}
        except MT5UnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except MT5Error as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return app


# The app object uvicorn serves (see main.py). The adapter import is
# lazy — importing this module on a machine without MetaTrader5 does
# not raise; the first request that needs the terminal does.
app = create_app()

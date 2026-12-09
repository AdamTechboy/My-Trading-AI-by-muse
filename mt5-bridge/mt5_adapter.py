"""Read-only adapter around the MetaTrader5 Python package.

This module is the ONLY place that talks to MetaTrader5. It exposes
exactly four read operations — candles, account, symbol info and open
positions — and nothing else. It never places, modifies or closes a
trade: no order-sending function is imported, called or even referenced
here (see the route-inventory and source-scan tests in
``backend/test_mt5_bridge.py``).

Why an adapter, and why the import is lazy:

* The ``MetaTrader5`` package ships Windows ``win_amd64`` wheels only
  (Python 3.6-3.14). There is no MT5 terminal on this machine, so the
  import must not happen at module load time — it happens inside
  :meth:`MT5Adapter._load`, and a missing package raises
  :class:`MT5UnavailableError` with a plain-English explanation
  instead of an ImportError at startup.
* Tests inject a fake module (``MT5Adapter(mt5_module=fake)``) that
  implements the same small surface — ``initialize``,
  ``last_error``, ``terminal_info``, ``account_info``,
  ``symbol_info``, ``symbol_select``, ``copy_rates_from_pos`` and
  ``positions_get`` — so the FastAPI layer and the shapes it returns
  are verified here, without a terminal.

Return shapes are plain JSON-ready dicts. Candles use the same field
names as the backend's ``feed.Candle`` (``time`` / ``open`` / ``high`` /
``low`` / ``close``) so Feature 8 (structure engine) and Feature 12
(backtest) can consume bridge candles directly.
"""

from __future__ import annotations

from datetime import datetime, timezone

# Timeframe label -> MetaTrader5 constant NAME. The constant values
# live in the MetaTrader5 module (TIMEFRAME_M1 == 1, TIMEFRAME_H1 ==
# 16385, ...); the adapter looks them up by name, so a fake module in
# tests can provide the same names with the same values.
TIMEFRAME_CONSTANTS = {
    "M1": "TIMEFRAME_M1",
    "M2": "TIMEFRAME_M2",
    "M3": "TIMEFRAME_M3",
    "M4": "TIMEFRAME_M4",
    "M5": "TIMEFRAME_M5",
    "M6": "TIMEFRAME_M6",
    "M10": "TIMEFRAME_M10",
    "M12": "TIMEFRAME_M12",
    "M15": "TIMEFRAME_M15",
    "M20": "TIMEFRAME_M20",
    "M30": "TIMEFRAME_M30",
    "H1": "TIMEFRAME_H1",
    "H2": "TIMEFRAME_H2",
    "H3": "TIMEFRAME_H3",
    "H4": "TIMEFRAME_H4",
    "H6": "TIMEFRAME_H6",
    "H8": "TIMEFRAME_H8",
    "H12": "TIMEFRAME_H12",
    "D1": "TIMEFRAME_D1",
    "W1": "TIMEFRAME_W1",
    "MN1": "TIMEFRAME_MN1",
}

MAX_CANDLES = 1000
DEFAULT_CANDLES = 100


class MT5UnavailableError(Exception):
    """The MetaTrader5 package or terminal is not available."""


class MT5Error(Exception):
    """A read against the terminal failed."""


class MT5SymbolNotFoundError(MT5Error):
    """The requested symbol is unknown to the terminal."""


class MT5Adapter:
    """Read-only access to a running MetaTrader 5 terminal.

    Args:
        mt5_module: an object with the MetaTrader5 function surface
            (used by tests to inject a fake). When ``None`` the real
            ``MetaTrader5`` package is imported lazily on first use.
    """

    def __init__(self, mt5_module=None) -> None:
        self._injected = mt5_module
        self._mt5 = None
        self._connected = False

    # -- connection ---------------------------------------------------

    def _load(self):
        """Return the MetaTrader5 module, importing it lazily."""
        if self._mt5 is not None:
            return self._mt5
        if self._injected is not None:
            self._mt5 = self._injected
            return self._mt5
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise MT5UnavailableError(
                "MetaTrader5 is not installed. On Windows (64-bit "
                "Python 3.6-3.14): pip install -r requirements.txt. "
                "The package ships Windows wheels only, so it cannot "
                "be installed on Linux or macOS."
            ) from exc
        self._mt5 = mt5
        return self._mt5

    def ensure_connected(self) -> bool:
        """Connect to the running terminal (once)."""
        if self._connected:
            return True
        mt5 = self._load()
        if not mt5.initialize():
            raise MT5UnavailableError(
                "MetaTrader5 terminal is not running or login failed "
                f"(last_error={mt5.last_error()}). Start MT5, log in, "
                "then retry."
            )
        self._connected = True
        return True

    def health(self) -> dict:
        """Terminal state, without raising.

        Always returns a dict — the ``/health`` endpoint must answer
        even when the terminal is down, so the app can tell "bridge
        up, terminal down" apart from "bridge down".
        """
        try:
            mt5 = self._load()
        except MT5UnavailableError as exc:
            return {
                "terminal_connected": False,
                "terminal": None,
                "error": str(exc),
            }
        try:
            if not mt5.initialize():
                return {
                    "terminal_connected": False,
                    "terminal": None,
                    "error": (
                        "initialize() failed, "
                        f"last_error={mt5.last_error()}"
                    ),
                }
            self._connected = True
            info = mt5.terminal_info()
        except MT5UnavailableError as exc:
            return {
                "terminal_connected": False,
                "terminal": None,
                "error": str(exc),
            }
        if info is None:
            return {
                "terminal_connected": False,
                "terminal": None,
                "error": "terminal_info() returned nothing",
            }
        return {
            "terminal_connected": bool(info.connected),
            "terminal": {
                "name": str(info.name),
                "company": str(info.company),
                "build": int(info.build),
                "connected": bool(info.connected),
            },
            "error": None,
        }

    # -- reads ----------------------------------------------------------

    def get_candles(
        self, symbol: str, timeframes: list[str], count: int = DEFAULT_CANDLES
    ) -> dict:
        """OHLCV candles per timeframe, oldest first.

        Args:
            symbol: e.g. ``EURUSD`` (upper-cased; broker suffixes
                such as ``EURUSDm`` are kept as-is).
            timeframes: labels from :data:`TIMEFRAME_CONSTANTS`.
            count: candles per timeframe (1..1000).

        Raises:
            MT5UnavailableError: terminal not running.
            MT5SymbolNotFoundError: symbol unknown to the terminal.
            MT5Error: the terminal refused a read.
        """
        self.ensure_connected()
        mt5 = self._load()
        symbol = symbol.strip().upper()
        if not mt5.symbol_select(symbol, True):
            raise MT5SymbolNotFoundError(
                f"symbol {symbol!r} is not available in this terminal"
            )
        out: dict[str, list[dict]] = {}
        for tf in timeframes:
            const = getattr(mt5, TIMEFRAME_CONSTANTS[tf])
            rates = mt5.copy_rates_from_pos(symbol, const, 0, count)
            if rates is None:
                raise MT5Error(
                    f"could not read {tf} candles for {symbol} "
                    f"(last_error={mt5.last_error()})"
                )
            out[tf] = [self._candle_dict(row) for row in rates]
        return {"symbol": symbol, "candles": out}

    def get_account(self) -> dict:
        """Balance, equity, margin and login for the terminal account."""
        self.ensure_connected()
        mt5 = self._load()
        info = mt5.account_info()
        if info is None:
            raise MT5Error(
                "account_info() returned nothing "
                f"(last_error={mt5.last_error()})"
            )
        return {
            "login": int(info.login),
            "balance": float(info.balance),
            "equity": float(info.equity),
            "margin": float(info.margin),
            "free_margin": float(info.margin_free),
            "currency": str(info.currency),
            "server": str(info.server),
            "company": str(info.company),
            "leverage": int(info.leverage),
            "name": str(info.name),
        }

    def get_symbol(self, symbol: str) -> dict:
        """Tick value, tick size, contract size and live quote.

        The tick value is what the risk engine needs for indices and
        crosses (Feature 6 ``tick_value`` path) — it comes from the
        broker, never guessed.
        """
        self.ensure_connected()
        mt5 = self._load()
        symbol = symbol.strip().upper()
        if not mt5.symbol_select(symbol, True):
            raise MT5SymbolNotFoundError(
                f"symbol {symbol!r} is not available in this terminal"
            )
        info = mt5.symbol_info(symbol)
        if info is None:
            raise MT5Error(
                f"symbol_info({symbol!r}) returned nothing "
                f"(last_error={mt5.last_error()})"
            )
        return {
            "symbol": symbol,
            "tick_value": float(info.trade_tick_value),
            "tick_size": float(info.trade_tick_size),
            "contract_size": float(info.trade_contract_size),
            "digits": int(info.digits),
            "point": float(info.point),
            "bid": float(info.bid),
            "ask": float(info.ask),
            "spread": int(info.spread),
        }

    def get_positions(self, symbol: str | None = None) -> list[dict]:
        """Open positions, read-only. ``type`` 0 = BUY, 1 = SELL."""
        self.ensure_connected()
        mt5 = self._load()
        raw = (
            mt5.positions_get()
            if symbol is None
            else mt5.positions_get(symbol=symbol.strip().upper())
        )
        if raw is None:
            raise MT5Error(
                "positions_get() failed "
                f"(last_error={mt5.last_error()})"
            )
        out = []
        for p in raw:
            out.append(
                {
                    "ticket": int(p.ticket),
                    "symbol": str(p.symbol),
                    "type": "BUY" if int(p.type) == 0 else "SELL",
                    "volume": float(p.volume),
                    "price_open": float(p.price_open),
                    "price_current": float(p.price_current),
                    "sl": float(p.sl),
                    "tp": float(p.tp),
                    "profit": float(p.profit),
                    "swap": float(p.swap),
                    "comment": str(p.comment or ""),
                }
            )
        return out

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _candle_dict(row) -> dict:
        """One MT5 rate row -> the backend ``Candle`` field shape.

        ``row`` is a numpy structured-array row from the real package
        or a plain dict from a test fake; both support ``row[name]``.
        ``time`` is a unix timestamp, returned as an ISO UTC string.
        """
        ts = int(row["time"])
        return {
            "time": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "tick_volume": _optional_int(row, "tick_volume"),
            "real_volume": _optional_int(row, "real_volume"),
        }


def _optional_int(row, name: str):
    """Read an optional integer field, tolerating dict and numpy rows."""
    try:
        value = row[name]
    except (KeyError, ValueError, IndexError, TypeError):
        return None
    if value is None:
        return None
    return int(value)

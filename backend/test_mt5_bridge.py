"""Tests for the read-only MT5 bridge service (Feature 7).

The bridge has no terminal here (Linux, no MT5), so every test runs
against a fake MetaTrader5 module that implements the same small
surface the adapter uses. The fake is RECORDING: it logs every
attribute the code touches, so the tests prove the service never
calls any MT5 function outside the read-only allow-list — and never
any function that could place, modify or close a trade.

The bridge lives in ``mt5-bridge/`` (a sibling of this directory);
this file appends that directory to ``sys.path`` and imports
``mt5_bridge`` / ``mt5_adapter`` from there. The module names do not
collide with anything in ``backend/``.
"""

import sys
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

sys.path.append(str(Path(__file__).resolve().parent.parent / "mt5-bridge"))

import mt5_adapter
import mt5_bridge
from mt5_adapter import MT5Adapter

BRIDGE_DIR = Path(__file__).resolve().parent.parent / "mt5-bridge"

# MT5 functions the bridge is allowed to touch. Everything else —
# in particular anything that could place, modify or close a trade —
# must never be accessed. The recording fake enforces this.
ALLOWED_MT5_ATTRIBUTES = {
    "initialize",
    "last_error",
    "terminal_info",
    "account_info",
    "symbol_info",
    "symbol_select",
    "copy_rates_from_pos",
    "positions_get",
    *{f"TIMEFRAME_{tf}" for tf in mt5_adapter.TIMEFRAME_CONSTANTS},
}

BASE_TS = 1700000000  # 2023-11-14T22:13:20Z, fixed for determinism.


class FakeMT5:
    """A deterministic stand-in for the MetaTrader5 module."""

    TIMEFRAME_M1 = 1
    TIMEFRAME_M2 = 2
    TIMEFRAME_M3 = 3
    TIMEFRAME_M4 = 4
    TIMEFRAME_M5 = 5
    TIMEFRAME_M6 = 6
    TIMEFRAME_M10 = 10
    TIMEFRAME_M12 = 12
    TIMEFRAME_M15 = 15
    TIMEFRAME_M20 = 20
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H2 = 16386
    TIMEFRAME_H3 = 16387
    TIMEFRAME_H4 = 16388
    TIMEFRAME_H6 = 16390
    TIMEFRAME_H8 = 16392
    TIMEFRAME_H12 = 16396
    TIMEFRAME_D1 = 16408
    TIMEFRAME_W1 = 32769
    TIMEFRAME_MN1 = 49153

    def __init__(self, *, initialize_ok=True, known_symbols=("EURUSD",)):
        self._initialize_ok = initialize_ok
        self._known_symbols = set(known_symbols)
        self.positions: list = []
        self.rates_fail = False

    def initialize(self):
        return self._initialize_ok

    def last_error(self):
        return (0, "ok") if self._initialize_ok else (1, "not connected")

    def terminal_info(self):
        return SimpleNamespace(
            name="MetaTrader 5",
            company="MetaQuotes Ltd.",
            build=5120,
            connected=self._initialize_ok,
        )

    def account_info(self):
        return SimpleNamespace(
            login=12345,
            balance=10000.0,
            equity=10050.5,
            margin=100.0,
            margin_free=9950.5,
            currency="USD",
            server="Demo-Server",
            company="Demo Broker",
            leverage=100,
            name="Test Trader",
        )

    def symbol_info(self, symbol):
        if symbol not in self._known_symbols:
            return None
        return SimpleNamespace(
            trade_tick_value=1.0,
            trade_tick_size=0.00001,
            trade_contract_size=100000.0,
            digits=5,
            point=0.00001,
            bid=1.08500,
            ask=1.08510,
            spread=10,
        )

    def symbol_select(self, symbol, enable):
        return symbol in self._known_symbols

    def copy_rates_from_pos(self, symbol, timeframe, start_pos, count):
        if self.rates_fail:
            return None
        rows = []
        for i in range(count):
            rows.append(
                {
                    "time": BASE_TS + i * 900,
                    "open": 1.0850 + i * 0.0001,
                    "high": 1.0860 + i * 0.0001,
                    "low": 1.0840 + i * 0.0001,
                    "close": 1.0855 + i * 0.0001,
                    "tick_volume": 100 + i,
                    "real_volume": 0,
                }
            )
        return rows

    def positions_get(self, symbol=None):
        return tuple(self.positions)


class RecordingMT5:
    """Wraps a fake MT5 module and records every attribute accessed."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "accessed", [])

    def __getattr__(self, name):
        self.accessed.append(name)
        return getattr(self._inner, name)


def make_client(fake=None):
    """A TestClient for a bridge app backed by ``fake`` (or a default)."""
    adapter = MT5Adapter(mt5_module=fake if fake is not None else FakeMT5())
    return TestClient(mt5_bridge.create_app(adapter))


def expected_time(index: int) -> str:
    return datetime.fromtimestamp(
        BASE_TS + index * 900, tz=timezone.utc
    ).isoformat()


# ----------------------------------------------------------------------
# /health
# ----------------------------------------------------------------------


def test_health_connected():
    client = make_client()
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "mt5-bridge"
    assert body["terminal_connected"] is True
    assert body["terminal"]["name"] == "MetaTrader 5"
    assert body["terminal"]["company"] == "MetaQuotes Ltd."
    assert body["terminal"]["build"] == 5120
    assert body["error"] is None


def test_health_terminal_down_still_200():
    client = make_client(FakeMT5(initialize_ok=False))
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["terminal_connected"] is False
    assert body["terminal"] is None
    assert body["error"]


def test_health_package_missing_is_disconnected_not_a_crash(monkeypatch):
    """Simulate MetaTrader5 not being installed at all."""
    monkeypatch.setitem(sys.modules, "MetaTrader5", None)
    adapter = MT5Adapter()  # no injection -> real lazy import
    client = TestClient(mt5_bridge.create_app(adapter))
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["terminal_connected"] is False
    assert body["terminal"] is None
    assert "not installed" in body["error"]


# ----------------------------------------------------------------------
# /candles
# ----------------------------------------------------------------------


def test_candles_one_timeframe_shape():
    client = make_client()
    resp = client.get("/candles?symbol=EURUSD&tfs=M15&count=3")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "EURUSD"
    candles = body["candles"]["M15"]
    assert len(candles) == 3
    first = candles[0]
    assert first["time"] == expected_time(0)
    assert first["open"] == 1.0850
    assert first["high"] == 1.0860
    assert first["low"] == 1.0840
    assert first["close"] == 1.0855
    assert first["tick_volume"] == 100
    # Oldest first: times increase down the list.
    assert candles[1]["time"] == expected_time(1)
    assert candles[2]["time"] == expected_time(2)


def test_candles_multiple_timeframes_and_dedupe_and_case():
    client = make_client()
    resp = client.get("/candles?symbol=EURUSD&tfs=m15,H1,m15&count=1")
    assert resp.status_code == 200
    body = resp.json()
    # Lower-case input is normalised; duplicates are dropped.
    assert sorted(body["candles"].keys()) == ["H1", "M15"]
    assert len(body["candles"]["M15"]) == 1
    assert len(body["candles"]["H1"]) == 1


def test_candles_symbol_uppercased():
    client = make_client()
    resp = client.get("/candles?symbol=eurusd&tfs=M15&count=1")
    assert resp.status_code == 200
    assert resp.json()["symbol"] == "EURUSD"


def test_candles_unknown_timeframe_400():
    client = make_client()
    resp = client.get("/candles?symbol=EURUSD&tfs=M15,X9&count=1")
    assert resp.status_code == 400
    assert "X9" in resp.json()["detail"]


def test_candles_empty_timeframes_400():
    client = make_client()
    resp = client.get("/candles?symbol=EURUSD&tfs=,,,&count=1")
    assert resp.status_code == 400


def test_candles_count_out_of_range_422():
    client = make_client()
    assert client.get("/candles?symbol=EURUSD&tfs=M15&count=0").status_code == 422
    assert client.get("/candles?symbol=EURUSD&tfs=M15&count=1001").status_code == 422


def test_candles_missing_params_422():
    client = make_client()
    assert client.get("/candles?tfs=M15").status_code == 422
    assert client.get("/candles?symbol=EURUSD").status_code == 422


def test_candles_unknown_symbol_404():
    client = make_client(FakeMT5(known_symbols=("EURUSD",)))
    resp = client.get("/candles?symbol=NOPE&tfs=M15&count=1")
    assert resp.status_code == 404


def test_candles_terminal_down_503():
    client = make_client(FakeMT5(initialize_ok=False))
    resp = client.get("/candles?symbol=EURUSD&tfs=M15&count=1")
    assert resp.status_code == 503


def test_candles_read_failure_502():
    fake = FakeMT5()
    fake.rates_fail = True
    client = make_client(fake)
    resp = client.get("/candles?symbol=EURUSD&tfs=M15&count=1")
    assert resp.status_code == 502


def test_candle_shape_matches_backend_candle():
    """Bridge candles carry the backend feed.Candle fields (F8/F12 seam)."""
    from feed import Candle

    # Core OHLC seam: bridge candles must carry every required
    # feed.Candle field. volume/complete are optional metadata the
    # OANDA feed fills (Step 2); the bridge need not send them.
    core_fields = {
        f.name
        for f in fields(Candle)
        if f.name not in {"volume", "complete"}
    }
    client = make_client()
    candle = client.get("/candles?symbol=EURUSD&tfs=M15&count=1").json()[
        "candles"
    ]["M15"][0]
    assert core_fields <= set(candle.keys())


# ----------------------------------------------------------------------
# /account
# ----------------------------------------------------------------------


def test_account_shape():
    client = make_client()
    resp = client.get("/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["login"] == 12345
    assert body["balance"] == 10000.0
    assert body["equity"] == 10050.5
    assert body["margin"] == 100.0
    assert body["free_margin"] == 9950.5
    assert body["currency"] == "USD"
    assert body["server"] == "Demo-Server"
    assert body["company"] == "Demo Broker"
    assert body["leverage"] == 100


def test_account_terminal_down_503():
    client = make_client(FakeMT5(initialize_ok=False))
    assert client.get("/account").status_code == 503


# ----------------------------------------------------------------------
# /symbol
# ----------------------------------------------------------------------


def test_symbol_shape():
    client = make_client()
    resp = client.get("/symbol?symbol=EURUSD")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "EURUSD"
    # The tick value is what the risk engine needs for indices/crosses.
    assert body["tick_value"] == 1.0
    assert body["tick_size"] == 0.00001
    assert body["contract_size"] == 100000.0
    assert body["digits"] == 5
    assert body["bid"] == 1.08500
    assert body["ask"] == 1.08510
    assert body["spread"] == 10


def test_symbol_unknown_404():
    client = make_client(FakeMT5(known_symbols=("EURUSD",)))
    assert client.get("/symbol?symbol=NOPE").status_code == 404


def test_symbol_terminal_down_503():
    client = make_client(FakeMT5(initialize_ok=False))
    assert client.get("/symbol?symbol=EURUSD").status_code == 503


# ----------------------------------------------------------------------
# /positions
# ----------------------------------------------------------------------


def _position(direction_type: int, ticket: int = 1):
    return SimpleNamespace(
        ticket=ticket,
        symbol="EURUSD",
        type=direction_type,
        volume=0.1,
        price_open=1.0850,
        price_current=1.0860,
        sl=1.0830,
        tp=1.0890,
        profit=10.0,
        swap=0.0,
        comment="",
    )


def test_positions_shape_and_type_mapping():
    fake = FakeMT5()
    fake.positions = [_position(0, ticket=11), _position(1, ticket=22)]
    client = make_client(fake)
    resp = client.get("/positions")
    assert resp.status_code == 200
    positions = resp.json()["positions"]
    assert len(positions) == 2
    assert positions[0]["ticket"] == 11
    assert positions[0]["type"] == "BUY"  # MT5 type 0
    assert positions[0]["volume"] == 0.1
    assert positions[0]["price_open"] == 1.0850
    assert positions[0]["price_current"] == 1.0860
    assert positions[0]["sl"] == 1.0830
    assert positions[0]["tp"] == 1.0890
    assert positions[0]["profit"] == 10.0
    assert positions[1]["ticket"] == 22
    assert positions[1]["type"] == "SELL"  # MT5 type 1


def test_positions_empty_list_not_error():
    client = make_client(FakeMT5())
    resp = client.get("/positions")
    assert resp.status_code == 200
    assert resp.json() == {"positions": []}


def test_positions_terminal_down_503():
    client = make_client(FakeMT5(initialize_ok=False))
    assert client.get("/positions").status_code == 503


# ----------------------------------------------------------------------
# Read-only guarantees
# ----------------------------------------------------------------------


def test_route_inventory_get_only():
    """Every route in the bridge is GET. Any write route fails this."""
    app = mt5_bridge.create_app(MT5Adapter(mt5_module=FakeMT5()))
    api_paths = set()
    for route in app.routes:
        methods = getattr(route, "methods", None)
        if methods is None:
            continue
        # HEAD is Starlette's automatic read-only companion to GET;
        # it carries no body and changes no state.
        assert methods <= {"GET", "HEAD"}, (
            f"route {route.path} allows {sorted(methods)} — "
            "the bridge must be GET-only"
        )
        api_paths.add(route.path)
    assert {
        "/health",
        "/candles",
        "/account",
        "/symbol",
        "/positions",
    } <= api_paths
    # And no write route exists at all, docs routes included.
    for route in app.routes:
        methods = getattr(route, "methods", set()) or set()
        assert not (methods & {"POST", "PUT", "DELETE", "PATCH"})


@pytest.mark.parametrize(
    "forbidden", ["order_send", "order_check", "position_close"]
)
def test_no_trade_writing_calls_in_bridge_source(forbidden):
    """The forbidden function names never appear in the bridge code."""
    for filename in ("mt5_adapter.py", "mt5_bridge.py", "main.py"):
        source = (BRIDGE_DIR / filename).read_text(encoding="utf-8")
        assert forbidden not in source, (
            f"{forbidden!r} found in mt5-bridge/{filename} — "
            "the bridge must never reference a trade-writing call"
        )


def test_recording_fake_no_other_mt5_functions_touched():
    """Serving every endpoint touches only the read-only allow-list."""
    inner = FakeMT5()
    inner.positions = [_position(0)]
    recording = RecordingMT5(inner)
    client = make_client(recording)
    assert client.get("/health").status_code == 200
    assert client.get("/candles?symbol=EURUSD&tfs=M15,H1&count=2").status_code == 200
    assert client.get("/account").status_code == 200
    assert client.get("/symbol?symbol=EURUSD").status_code == 200
    assert client.get("/positions").status_code == 200
    touched = set(recording.accessed)
    assert touched <= ALLOWED_MT5_ATTRIBUTES, (
        f"bridge touched MT5 attributes outside the read-only list: "
        f"{sorted(touched - ALLOWED_MT5_ATTRIBUTES)}"
    )
    # And it did touch the reads it claims to use.
    assert {
        "initialize",
        "terminal_info",
        "account_info",
        "symbol_info",
        "symbol_select",
        "copy_rates_from_pos",
        "positions_get",
    } <= touched

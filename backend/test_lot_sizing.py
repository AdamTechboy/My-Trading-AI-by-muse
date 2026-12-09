"""Tests for instrument-aware lot sizing (Feature 6).

The risk engine derives pip size and pip value from the symbol:

- most forex pairs: pip 0.0001, contract 100,000 units
- JPY pairs: pip 0.01
- XAU/USD: pip 0.1, contract 100 oz
- indices: pip 1 point, no standard contract — the MT5 tick value
  is required to size them
- USDxxx pairs: pip value = pip size x contract / price
- crosses: pip value = pip size x contract x quote_rate, and without
  a quote rate (or an MT5 tick value) the result carries
  ``rate_needed=True`` instead of a guessed lot size

Lot sizes are rounded DOWN to the nearest 0.01 lots, with a 1e-9
epsilon that only repairs binary float error (0.29 lots computed as
28.999999999999996 after scaling by 100 must stay 0.29, never 0.28;
0.50 lots must stay 0.50, never 0.49).

Run with:  python3 -m pytest backend/test_lot_sizing.py -v
"""

import pytest
from fastapi.testclient import TestClient

import main
from risk_engine import (
    calculate_trade,
    pip_size_for_symbol,
    pip_value_per_lot_for,
    position_size_lots,
)
from store import StrategyStore


# ----------------------------------------------------------------------
# Pip sizes
# ----------------------------------------------------------------------


def test_pip_size_major_pairs():
    assert pip_size_for_symbol("EUR/USD") == 0.0001
    assert pip_size_for_symbol("EURUSD") == 0.0001
    assert pip_size_for_symbol("eur/usd") == 0.0001
    assert pip_size_for_symbol("GBP/USD") == 0.0001


def test_pip_size_jpy_pairs():
    assert pip_size_for_symbol("USD/JPY") == 0.01
    assert pip_size_for_symbol("GBP/JPY") == 0.01
    assert pip_size_for_symbol("EURJPY") == 0.01


def test_pip_size_xauusd():
    assert pip_size_for_symbol("XAU/USD") == 0.1
    assert pip_size_for_symbol("XAUUSD") == 0.1


def test_pip_size_indices():
    assert pip_size_for_symbol("US30") == 1.0
    assert pip_size_for_symbol("NAS100") == 1.0
    assert pip_size_for_symbol("SPX500") == 1.0
    assert pip_size_for_symbol("US30.pro") == 1.0


# ----------------------------------------------------------------------
# Pip value derivation
# ----------------------------------------------------------------------


def test_pip_value_usd_quote_pair():
    # EUR/USD: 0.0001 x 100,000 = $10 per pip per lot.
    assert pip_value_per_lot_for("EUR/USD") == 10.0


def test_pip_value_usd_base_pair_divides_by_price():
    # USD/JPY at 150.00: 0.01 x 100,000 / 150 = $6.6667.
    assert pip_value_per_lot_for("USD/JPY", price=150.0) == pytest.approx(
        1000 / 150
    )
    # USD/CHF at 0.88: 0.0001 x 100,000 / 0.88 = $11.3636.
    assert pip_value_per_lot_for("USD/CHF", price=0.88) == pytest.approx(
        10 / 0.88
    )


def test_pip_value_usd_base_pair_without_price_is_none():
    assert pip_value_per_lot_for("USD/JPY") is None


def test_pip_value_cross_with_quote_rate():
    # EUR/GBP, GBP/USD 1.27: 0.0001 x 100,000 x 1.27 = $12.70.
    assert pip_value_per_lot_for("EUR/GBP", quote_rate=1.27) == pytest.approx(
        12.7
    )
    # EUR/JPY, USD/JPY 150 (JPY->USD rate 1/150): $6.6667.
    assert pip_value_per_lot_for("EUR/JPY", quote_rate=1 / 150) == pytest.approx(
        1000 / 150
    )


def test_pip_value_cross_without_rate_is_none():
    assert pip_value_per_lot_for("EUR/GBP") is None
    assert pip_value_per_lot_for("EUR/JPY") is None


def test_pip_value_xauusd():
    # 0.1 x 100 oz = $10 per pip per lot.
    assert pip_value_per_lot_for("XAU/USD") == 10.0


def test_pip_value_index_needs_tick_value():
    assert pip_value_per_lot_for("US30") is None
    # Tick value $1.00 per 1 point tick: 1.00 x 1 / 1 = $1.00 per pip.
    assert pip_value_per_lot_for("US30", tick_value=1.0, tick_size=1.0) == 1.0


def test_pip_value_tick_value_path():
    # EUR/USD, MT5 tick value $1.00 per 0.00001 tick:
    # 1.00 x 0.0001 / 0.00001 = $10 per pip per lot.
    assert (
        pip_value_per_lot_for("EUR/USD", tick_value=1.0, tick_size=0.00001)
        == 10.0
    )
    # Tick value alone (no tick size) cannot be converted — fall back
    # to the symbol derivation, which for EUR/USD still resolves.
    assert pip_value_per_lot_for("EUR/USD", tick_value=1.0) == 10.0


def test_pip_value_unknown_symbol_is_none():
    assert pip_value_per_lot_for("FOO") is None


# ----------------------------------------------------------------------
# Lot sizing: round DOWN with epsilon
# ----------------------------------------------------------------------


def test_position_size_rounds_down_not_up():
    # 100 / (20 x 6.67) = 0.7496... — round-to-nearest would give 0.75.
    assert position_size_lots(100, 20, 6.67) == 0.74
    assert position_size_lots(100, 30, 10.0) == 0.33


def test_position_size_epsilon_edge():
    # 29 / (10 x 10) is exactly 0.29 lots, but binary float computes
    # it as 28.999999999999996 after scaling by 100 — a naive floor
    # would return 0.28. The epsilon must restore 0.29.
    assert position_size_lots(29, 10, 10.0) == 0.29


def test_position_size_exact_half_lot_never_becomes_049():
    # The worked example: $100 risk, 20 pips, $10/pip/lot = 0.50.
    assert position_size_lots(100, 20, 10.0) == 0.50
    assert position_size_lots(50, 10, 10.0) == 0.50


# ----------------------------------------------------------------------
# calculate_trade with a symbol
# ----------------------------------------------------------------------


def test_worked_example_via_symbol():
    # Same numbers as the brief's worked example, but the pip size
    # and pip value are derived from the symbol, not supplied.
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="EUR/USD",
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.reward_pips == 40
    assert result.risk_reward_ratio == 2.0
    assert result.risk_amount == 100
    assert result.position_size_lots == 0.50
    assert result.pip_size == 0.0001
    assert result.pip_value_per_lot == 10.0
    assert result.rate_needed is False


def test_usdjpy_via_symbol():
    # USD/JPY at 150.00: 20 pips risk = 149.80 stop, 40 pips reward.
    # Pip value 1000/150 = $6.6667, so 100 / (20 x 6.6667) = 0.75 lots.
    result = calculate_trade(
        direction="BUY",
        entry=150.00,
        stop_loss=149.80,
        take_profit=150.40,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="USD/JPY",
        price=150.00,
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.reward_pips == 40
    assert result.pip_size == 0.01
    assert result.pip_value_per_lot == pytest.approx(1000 / 150)
    assert result.position_size_lots == 0.75
    assert result.rate_needed is False


def test_xauusd_via_symbol():
    # XAU/USD: 20 pips at 0.1 = $2.00 stop distance, pip value $10.
    result = calculate_trade(
        direction="BUY",
        entry=2650.0,
        stop_loss=2648.0,
        take_profit=2654.0,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="XAU/USD",
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.reward_pips == 40
    assert result.pip_size == 0.1
    assert result.pip_value_per_lot == 10.0
    assert result.position_size_lots == 0.50


def test_index_via_symbol_with_tick_value():
    # US30: 20 points risk, tick value $1.00 per 1 point tick.
    result = calculate_trade(
        direction="BUY",
        entry=44000.0,
        stop_loss=43980.0,
        take_profit=44040.0,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="US30",
        tick_value=1.0,
        tick_size=1.0,
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.pip_size == 1.0
    assert result.pip_value_per_lot == 1.0
    assert result.position_size_lots == 5.00


def test_index_without_tick_value_is_rate_needed():
    result = calculate_trade(
        direction="BUY",
        entry=44000.0,
        stop_loss=43980.0,
        take_profit=44040.0,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="US30",
    )
    # Levels and R:R are still computed; only the sizing is unknown.
    assert result.approved
    assert result.risk_pips == 20
    assert result.risk_reward_ratio == 2.0
    assert result.rate_needed is True
    assert result.pip_value_per_lot is None
    assert result.position_size_lots == 0.0
    assert "tick value" in (result.rate_needed_reason or "")


def test_cross_without_rate_is_rate_needed_not_a_guess():
    result = calculate_trade(
        direction="BUY",
        entry=0.85500,
        stop_loss=0.85300,
        take_profit=0.85900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="EUR/GBP",
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.risk_reward_ratio == 2.0
    assert result.risk_amount == 100
    assert result.rate_needed is True
    assert result.pip_value_per_lot is None
    assert result.position_size_lots == 0.0
    assert "GBP" in (result.rate_needed_reason or "")


def test_cross_with_quote_rate_sizes_correctly():
    # EUR/GBP, GBP/USD 1.27: pip value $12.70, lots floor to 0.39.
    result = calculate_trade(
        direction="BUY",
        entry=0.85500,
        stop_loss=0.85300,
        take_profit=0.85900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="EUR/GBP",
        quote_rate=1.27,
    )
    assert result.approved
    assert result.pip_value_per_lot == pytest.approx(12.7)
    assert result.position_size_lots == 0.39
    assert result.rate_needed is False


def test_usdxxx_without_price_is_rate_needed():
    result = calculate_trade(
        direction="BUY",
        entry=150.00,
        stop_loss=149.80,
        take_profit=150.40,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="USD/JPY",
    )
    assert result.approved
    assert result.rate_needed is True
    assert result.position_size_lots == 0.0
    assert "price" in (result.rate_needed_reason or "")


def test_sell_direction_via_symbol():
    result = calculate_trade(
        direction="SELL",
        entry=1.08500,
        stop_loss=1.08700,
        take_profit=1.08100,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="EUR/USD",
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.position_size_lots == 0.50


def test_explicit_pip_value_overrides_symbol_derivation():
    # A manual pip value still wins over the symbol derivation.
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        symbol="EUR/USD",
        pip_value_per_lot=5.0,
    )
    assert result.approved
    assert result.pip_value_per_lot == 5.0
    assert result.position_size_lots == 1.00


def test_rr_veto_still_applies_with_symbol():
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=3.0,
        symbol="EUR/USD",
    )
    assert not result.approved
    assert any("below the plan minimum" in v for v in result.vetoes)


# ----------------------------------------------------------------------
# /risk/calculate endpoint
# ----------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    main.app.dependency_overrides[main.get_store] = lambda: store
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_endpoint_worked_example_via_symbol(client):
    resp = client.post(
        "/risk/calculate",
        json={
            "direction": "BUY",
            "entry": 1.08500,
            "stop_loss": 1.08300,
            "take_profit": 1.08900,
            "account_balance": 10_000,
            "risk_percent": 1.0,
            "symbol": "EUR/USD",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is True
    assert body["risk_pips"] == 20
    assert body["reward_pips"] == 40
    assert body["risk_reward_ratio"] == 2.0
    assert body["risk_amount"] == 100
    assert body["position_size_lots"] == 0.50
    assert body["pip_size"] == 0.0001
    assert body["pip_value_per_lot"] == 10.0
    assert body["rate_needed"] is False


def test_endpoint_cross_without_rate(client):
    resp = client.post(
        "/risk/calculate",
        json={
            "direction": "BUY",
            "entry": 0.85500,
            "stop_loss": 0.85300,
            "take_profit": 0.85900,
            "account_balance": 10_000,
            "risk_percent": 1.0,
            "symbol": "EUR/GBP",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is True
    assert body["rate_needed"] is True
    assert body["pip_value_per_lot"] is None
    assert body["position_size_lots"] == 0.0
    assert body["rate_needed_reason"]


def test_endpoint_manual_override_still_works(client):
    # No symbol, explicit pip values: the historical manual path.
    resp = client.post(
        "/risk/calculate",
        json={
            "direction": "BUY",
            "entry": 1.08500,
            "stop_loss": 1.08300,
            "take_profit": 1.08900,
            "account_balance": 10_000,
            "risk_percent": 1.0,
            "pip_size": 0.0001,
            "pip_value_per_lot": 10.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is True
    assert body["position_size_lots"] == 0.50
    assert body["rate_needed"] is False


def test_endpoint_no_symbol_no_overrides_uses_defaults(client):
    # Neither symbol nor overrides: the historical 0.0001 / $10 defaults.
    resp = client.post(
        "/risk/calculate",
        json={
            "direction": "BUY",
            "entry": 1.08500,
            "stop_loss": 1.08300,
            "take_profit": 1.08900,
            "account_balance": 10_000,
            "risk_percent": 1.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is True
    assert body["pip_size"] == 0.0001
    assert body["pip_value_per_lot"] == 10.0
    assert body["position_size_lots"] == 0.50

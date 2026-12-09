"""Tests for the deterministic risk engine.

The headline test reproduces the verified worked example from the
product brief exactly:

    EUR/USD, BUY
    entry      1.08500
    stop loss  1.08300
    take profit 1.08900
    => 20 pips risk, 40 pips reward, RR 1:2
    => $100 risk and 0.50 lots on a $10,000 balance at 1% risk

Run with:  python3 -m pytest test_risk_engine.py -v
"""

from risk_engine import (
    calculate_trade,
    pips_between,
    position_size_lots,
    risk_amount,
    risk_reward_ratio,
    validate_levels,
)


def test_worked_example_eurusd():
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
        pip_size=0.0001,
        pip_value_per_lot=10.0,
    )
    assert result.approved
    assert result.vetoes == []
    assert result.risk_pips == 20
    assert result.reward_pips == 40
    assert result.risk_reward_ratio == 2.0
    assert result.risk_amount == 100
    assert result.position_size_lots == 0.50


def test_pips_between():
    assert pips_between(1.08500, 1.08300) == 20
    assert pips_between(1.08500, 1.08900) == 40
    assert pips_between(1.08300, 1.08500) == 20  # order independent


def test_risk_reward_ratio():
    assert risk_reward_ratio(20, 40) == 2.0
    assert risk_reward_ratio(20, 60) == 3.0


def test_risk_amount():
    assert risk_amount(10_000, 1.0) == 100
    assert risk_amount(5_000, 2.0) == 100


def test_position_size_lots():
    assert position_size_lots(100, 20, 10.0) == 0.50
    assert position_size_lots(100, 40, 10.0) == 0.25


def test_min_rr_veto():
    # Same levels but the plan demands 1:3 — the engine must veto.
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=3.0,
    )
    assert not result.approved
    assert any("below the plan minimum" in v for v in result.vetoes)


def test_bad_level_geometry_vetoed():
    # BUY with the stop loss above the entry is geometrically invalid.
    assert validate_levels("BUY", 1.08500, 1.08600, 1.08900) != []
    assert validate_levels("SELL", 1.08500, 1.08400, 1.08300) != []
    assert validate_levels("BUY", 1.08500, 1.08300, 1.08900) == []
    assert validate_levels("SELL", 1.08500, 1.08700, 1.08100) == []


def test_max_risk_veto():
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=2.0,
        min_rr=2.0,
        max_risk_percent=1.0,
    )
    assert not result.approved
    assert any("exceeds the plan maximum" in v for v in result.vetoes)


def test_sell_direction_worked_example():
    # Mirror image: SELL at 1.08500, SL 1.08700, TP 1.08100.
    result = calculate_trade(
        direction="SELL",
        entry=1.08500,
        stop_loss=1.08700,
        take_profit=1.08100,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
    )
    assert result.approved
    assert result.risk_pips == 20
    assert result.reward_pips == 40
    assert result.risk_reward_ratio == 2.0
    assert result.position_size_lots == 0.50


def test_entry_equals_stop_loss_buy_vetoed():
    # Regression: entry == stop loss raised ValueError in
    # position_size_lots (risk_pips=0) instead of returning the
    # veto, so the API answered HTTP 500. The engine must veto.
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08500,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
    )
    assert not result.approved
    assert result.risk_pips == 0
    assert result.risk_reward_ratio == 0.0
    assert result.position_size_lots == 0.0
    assert any("risk distance" in v for v in result.vetoes)


def test_entry_equals_stop_loss_sell_vetoed():
    # Mirror image: SELL at 1.08500 with the stop loss also 1.08500.
    result = calculate_trade(
        direction="SELL",
        entry=1.08500,
        stop_loss=1.08500,
        take_profit=1.08100,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
    )
    assert not result.approved
    assert result.risk_pips == 0
    assert result.risk_reward_ratio == 0.0
    assert result.position_size_lots == 0.0
    assert any("risk distance" in v for v in result.vetoes)


def test_sub_pip_stop_distance_vetoed():
    # The stop is 0.001 pips from the entry, which pips_between
    # rounds to 0.00 pips — the same crash path as entry == SL,
    # even though the levels are geometrically valid.
    result = calculate_trade(
        direction="BUY",
        entry=1.08500,
        stop_loss=1.0849999,
        take_profit=1.08900,
        account_balance=10_000,
        risk_percent=1.0,
        min_rr=2.0,
    )
    assert not result.approved
    assert result.risk_pips == 0
    assert result.risk_reward_ratio == 0.0
    assert result.position_size_lots == 0.0
    assert any("risk distance" in v for v in result.vetoes)

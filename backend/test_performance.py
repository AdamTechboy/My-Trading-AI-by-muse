"""Tests for the Phase 6 performance module (pure functions).

Metrics are checked against hand-computed values on a hand-built
journal — no API, no store, no network. The contract under test:
only closed live journal entries count; open entries and backtest
entries never do; an empty journal returns zeros.

Run with:  python3 -m pytest backend/ -v
"""

from performance import (
    compute_metrics,
    live_journal_trades,
    performance_summary,
    session_for_time,
)


def entry(outcome_r, *, strategy="Scalp A", instrument="EUR/USD",
          source="trade_plan_close", status="closed", created_at="2026-12-08T09:00:00"):
    return {
        "id": f"entry-{strategy}-{instrument}-{outcome_r}-{created_at}",
        "created_at": created_at,
        "strategy_name": strategy,
        "instrument": instrument,
        "timeframe": "15M",
        "direction": "BUY",
        "entry": 1.08500,
        "stop_loss": 1.08300,
        "take_profit": 1.08900,
        "outcome_r": outcome_r,
        "status": status,
        "source": source,
    }


def test_metrics_math_on_hand_built_journal():
    # Trade order matters: outcomes in this order.
    outcomes = [2.0, -1.0, -1.0, 1.5, -1.0, 3.0]
    trades = [
        entry(r, created_at=f"2026-12-08T09:0{i}:00")
        for i, r in enumerate(outcomes)
    ]
    metrics = compute_metrics(trades)
    assert metrics["total_trades"] == 6
    assert metrics["wins"] == 3
    assert metrics["losses"] == 3
    assert metrics["breakeven"] == 0
    assert metrics["win_rate"] == 0.5
    assert metrics["total_r"] == 3.5
    assert metrics["average_r"] == 0.58
    assert metrics["average_win_r"] == 2.17
    assert metrics["average_loss_r"] == -1.0
    # Cumulative: 2, 1, 0, 1.5, 0.5, 3.5 — peak 2, trough 0.
    assert metrics["max_drawdown_r"] == 2.0
    assert metrics["max_consecutive_losses"] == 2
    assert [p["cumulative_r"] for p in metrics["cumulative_r"]] == [
        2.0,
        1.0,
        0.0,
        1.5,
        0.5,
        3.5,
    ]


def test_breakeven_counts_in_total_but_not_win_or_loss():
    trades = [entry(2.0), entry(0.0), entry(-1.0)]
    metrics = compute_metrics(trades)
    assert metrics["total_trades"] == 3
    assert metrics["wins"] == 1
    assert metrics["losses"] == 1
    assert metrics["breakeven"] == 1
    # Win rate uses all closed trades as the denominator — the
    # conservative reading.
    assert metrics["win_rate"] == 0.3333
    assert metrics["max_consecutive_losses"] == 1


def test_drawdown_from_peak_not_from_start():
    # Curve: +1, +2, +1, +3 — the fall from 2 to 1 is a 1R drawdown
    # even though the curve never goes below its start.
    trades = [
        entry(1.0, created_at="2026-12-08T09:00:00"),
        entry(1.0, created_at="2026-12-08T09:01:00"),
        entry(-1.0, created_at="2026-12-08T09:02:00"),
        entry(2.0, created_at="2026-12-08T09:03:00"),
    ]
    metrics = compute_metrics(trades)
    assert metrics["max_drawdown_r"] == 1.0
    assert metrics["total_r"] == 3.0


def test_drawdown_never_negative_and_all_wins_zero():
    trades = [
        entry(1.0, created_at="2026-12-08T09:00:00"),
        entry(2.0, created_at="2026-12-08T09:01:00"),
    ]
    metrics = compute_metrics(trades)
    assert metrics["max_drawdown_r"] == 0.0
    assert metrics["max_consecutive_losses"] == 0


def test_consecutive_losses_reset_by_win():
    trades = [
        entry(-1.0, created_at="2026-12-08T09:00:00"),
        entry(-1.0, created_at="2026-12-08T09:01:00"),
        entry(1.0, created_at="2026-12-08T09:02:00"),
        entry(-1.0, created_at="2026-12-08T09:03:00"),
        entry(-1.0, created_at="2026-12-08T09:04:00"),
        entry(-1.0, created_at="2026-12-08T09:05:00"),
    ]
    metrics = compute_metrics(trades)
    assert metrics["max_consecutive_losses"] == 3


def test_breakdowns_by_strategy_and_instrument():
    trades = [
        entry(2.0, strategy="Scalp A", instrument="EUR/USD",
              created_at="2026-12-08T09:00:00"),
        entry(-1.0, strategy="Scalp A", instrument="EUR/USD",
              created_at="2026-12-08T09:01:00"),
        entry(3.0, strategy="Scalp B", instrument="GBP/USD",
              created_at="2026-12-08T09:02:00"),
    ]
    metrics = compute_metrics(trades)
    assert metrics["by_strategy"]["Scalp A"]["trades"] == 2
    assert metrics["by_strategy"]["Scalp A"]["wins"] == 1
    assert metrics["by_strategy"]["Scalp A"]["losses"] == 1
    assert metrics["by_strategy"]["Scalp A"]["total_r"] == 1.0
    assert metrics["by_strategy"]["Scalp A"]["average_r"] == 0.5
    assert metrics["by_strategy"]["Scalp B"]["total_r"] == 3.0
    assert metrics["by_instrument"]["EUR/USD"]["trades"] == 2
    assert metrics["by_instrument"]["GBP/USD"]["trades"] == 1


def test_live_filter_excludes_open_and_backtest():
    entries = [
        entry(2.0),
        entry(None, status="open"),
        entry(5.0, source="backtest"),
        entry(-1.0, source="monitoring_exit"),
        entry(1.0, source="voice_log"),
        entry(9.0, source="something_else"),
    ]
    live = live_journal_trades(entries)
    assert [t["outcome_r"] for t in live] == [2.0, -1.0, 1.0]


def test_empty_journal_is_zeros():
    summary = performance_summary([])
    assert summary["total_trades"] == 0
    assert summary["win_rate"] == 0.0
    assert summary["total_r"] == 0.0
    assert summary["cumulative_r"] == []
    assert summary["by_strategy"] == {}
    assert "no trades logged yet" in summary["note"].lower()


def test_summary_note_when_trades_exist():
    summary = performance_summary([entry(1.0)])
    assert summary["total_trades"] == 1
    assert "never counted" in summary["note"]
    assert "not a promise" in summary["note"] or "promise" in summary["note"]


def test_live_filter_counts_broker_close():
    # Regression: paper position closes are journaled with
    # source="broker_close" (main.py) but LIVE_SOURCES omitted it,
    # so every broker close was invisible to GET /performance.
    entries = [
        entry(2.0, source="broker_close"),
        entry(-1.0, source="broker_close"),
        entry(5.0, source="backtest"),
    ]
    live = live_journal_trades(entries)
    assert [t["outcome_r"] for t in live] == [2.0, -1.0]


def test_live_filter_counts_trader_taken_and_closed_trades():
    # Feature 12 regression: the trader took an AI-called entry in
    # their broker ("user_took_trade", closed in place) or closed
    # one with no open entry ("user_closed_trade") — both were
    # journaled but invisible to GET /performance, so the exact
    # flow the co-pilot centres on produced no performance at all.
    entries = [
        entry(1.5, source="user_took_trade"),
        entry(-1.0, source="user_closed_trade"),
        entry(5.0, source="backtest"),
    ]
    live = live_journal_trades(entries)
    assert [t["outcome_r"] for t in live] == [1.5, -1.0]
    summary = performance_summary(entries)
    assert summary["total_trades"] == 2
    assert summary["total_r"] == 0.5


def test_session_for_time_windows():
    # The mapping is a documented reporting convention (UTC):
    # Asian 00:00-08:00, London 08:00-13:00, New York 13:00-21:00,
    # Off-hours 21:00-24:00. Boundaries belong to the later session.
    assert session_for_time("2026-12-08T00:00:00") == "Asian"
    assert session_for_time("2026-12-08T07:59:00") == "Asian"
    assert session_for_time("2026-12-08T08:00:00") == "London"
    assert session_for_time("2026-12-08T12:59:00") == "London"
    assert session_for_time("2026-12-08T13:00:00") == "New York"
    assert session_for_time("2026-12-08T20:59:00") == "New York"
    assert session_for_time("2026-12-08T21:00:00") == "Off-hours"
    assert session_for_time("2026-12-08T23:59:00") == "Off-hours"
    assert session_for_time("2026-12-08T09:00:00Z") == "London"
    assert session_for_time(None) == "Unknown"
    assert session_for_time("") == "Unknown"
    assert session_for_time("not a timestamp") == "Unknown"


def test_breakdown_by_session_stored_and_derived():
    # Stored sessions group as-is; entries that predate the field
    # derive it from created_at instead of dropping out.
    trades = [
        entry(2.0, created_at="2026-12-08T09:00:00"),
        entry(-1.0, created_at="2026-12-08T14:00:00"),
        entry(1.0, created_at="2026-12-08T02:00:00"),
    ]
    trades[0]["session"] = "London"
    metrics = compute_metrics(trades)
    assert metrics["by_session"]["London"]["trades"] == 1
    assert metrics["by_session"]["London"]["total_r"] == 2.0
    assert metrics["by_session"]["New York"]["trades"] == 1
    assert metrics["by_session"]["New York"]["total_r"] == -1.0
    assert metrics["by_session"]["Asian"]["trades"] == 1
    assert metrics["by_session"]["Asian"]["total_r"] == 1.0
    # An unparseable timestamp lands in "Unknown", never guessed.
    broken = entry(3.0, created_at="garbage")
    assert compute_metrics([broken])["by_session"]["Unknown"]["trades"] == 1

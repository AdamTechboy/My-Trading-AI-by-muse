"""Tests for the Phase 6 backtest engine, journal wiring and
performance API.

The engine is tested directly against a scripted candle series
whose trades are worked out by hand, so an exact expected result
can be asserted — not just "something happened". The API tests
drive the journal and performance endpoints through the real HTTP
layer with temp stores.

The scripted series (EUR/USD, pip 0.0001, default plan:
liquidity sweep + market structure shift, min RR 1:2):

* bars 0-2 build a swing low at 1.0820 (confirmed at bar 4)
* bar 5 sweeps that low (wick to 1.0815, closes back at 1.0825)
* bar 6 closes above the swing high 1.0850 (market structure shift)
  -> signal at bar 6, invalidation 1.0820, stop loss 1.0818
* bar 7 fills at the open 1.0855 -> 37 pips risk, TP 1.0929 (RR 1:2)
* bar 8 reaches TP1 1.0929 -> 50% partial, stop loss to breakeven
* bar 9 falls to the breakeven stop 1.0855 -> exit "stop_loss",
  outcome +1.0R (partial 1.0R + remainder 0.0R)

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient

import main
from backtest import run_backtest
from feed import Candle
from models import DEFAULT_PLAN, TradingPlan
from store import (
    BacktestStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)


def candle(time, open_, high, low, close):
    return Candle(
        time=time, open=open_, high=high, low=low, close=close
    )


# The scripted series described above, oldest first.
SCRIPTED = [
    candle("2026-12-08T09:00", 1.0850, 1.0850, 1.0840, 1.0845),
    candle("2026-12-08T09:15", 1.0845, 1.0845, 1.0830, 1.0835),
    candle("2026-12-08T09:30", 1.0835, 1.0835, 1.0820, 1.0830),
    candle("2026-12-08T09:45", 1.0830, 1.0840, 1.0825, 1.0838),
    candle("2026-12-08T10:00", 1.0838, 1.0845, 1.0830, 1.0842),
    candle("2026-12-08T10:15", 1.0842, 1.0845, 1.0815, 1.0825),
    candle("2026-12-08T10:30", 1.0825, 1.0860, 1.0825, 1.0855),
    candle("2026-12-08T10:45", 1.0855, 1.0860, 1.0850, 1.0858),
    candle("2026-12-08T11:00", 1.0858, 1.0935, 1.0855, 1.0930),
    candle("2026-12-08T11:15", 1.0930, 1.0935, 1.0855, 1.0900),
]

# Two extra bars after the trade has closed: nothing in them can
# trigger a new signal (no fresh sweep of the 1.0815 swing low).
APPENDED = SCRIPTED + [
    candle("2026-12-08T11:30", 1.0900, 1.0905, 1.0895, 1.0902),
    candle("2026-12-08T11:45", 1.0902, 1.0905, 1.0898, 1.0900),
]

# The scripted series padded with 15 flat bars, for the
# "supplied candles" endpoint (which needs at least 20 candles).
# Flat bars form no structure (see test_no_setup_no_trade), so the
# trade is the same one, 15 bars later: signal bar 21, entry 22.
from datetime import datetime, timedelta

_PAD_START = datetime(2026, 12, 8, 5, 15)
PADDED = [
    candle(
        (_PAD_START + timedelta(minutes=15 * i)).strftime(
            "%Y-%m-%dT%H:%M"
        ),
        1.0850,
        1.0850,
        1.0850,
        1.0850,
    )
    for i in range(15)
] + SCRIPTED


def run(plan=DEFAULT_PLAN, candles=None, **kwargs):
    return run_backtest(
        plan,
        list(SCRIPTED if candles is None else candles),
        instrument="EUR/USD",
        timeframe="15M",
        candle_source="scripted",
        candle_origin="simulated",
        **kwargs,
    )


# ----------------------------------------------------------------------
# Engine: exact trades and metrics on the scripted series
# ----------------------------------------------------------------------


def test_scripted_series_produces_exact_trade():
    result = run()
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["direction"] == "BUY"
    assert trade["signal_bar"] == 6
    assert trade["entry_bar"] == 7
    assert trade["entry"] == 1.0855
    assert trade["stop_loss"] == 1.0818
    assert trade["take_profit"] == 1.0929
    assert trade["invalidation"] == 1.0820
    assert trade["risk_pips"] == 37.0
    assert trade["risk_reward_ratio"] == 2.0
    assert trade["exit_bar"] == 9
    assert trade["exit_price"] == 1.0855
    assert trade["exit_reason"] == "stop_loss"
    assert trade["partial_taken"] is True
    assert trade["partial_price"] == 1.0929
    assert trade["partial_r"] == 1.0
    assert trade["outcome_r"] == 1.0


def test_scripted_series_metrics():
    result = run()
    metrics = result["metrics"]
    assert metrics["total_trades"] == 1
    assert metrics["wins"] == 1
    assert metrics["losses"] == 0
    assert metrics["win_rate"] == 1.0
    assert metrics["total_r"] == 1.0
    assert metrics["average_r"] == 1.0
    assert metrics["max_drawdown_r"] == 0.0
    assert metrics["max_consecutive_losses"] == 0
    assert metrics["cumulative_r"] == [
        {"trade": 1, "cumulative_r": 1.0, "journal_entry_id": "backtest-trade-0"}
    ]
    assert result["signals"] == [
        {
            "bar": 6,
            "time": "2026-12-08T10:30",
            "direction": "BUY",
            "conditions": [
                {
                    "rule": "liquidity_sweep",
                    "passed": True,
                    "evidence": "liquidity swept at bar 5 (level 1.082)",
                },
                {
                    "rule": "market_structure_shift",
                    "passed": True,
                    "evidence": "market structure shifted at bar 6",
                },
            ],
            "outcome": "taken",
            "reasons": [],
        }
    ]
    assert result["unevaluated_conditions"] == []
    assert result["candle_origin"] == "simulated"
    assert "not a promise" in result["note"]


def test_backtest_is_deterministic():
    first = run()
    second = run()
    assert first == second


def test_no_lookahead():
    """Appending future candles must not change the trades that
    already happened — a signal never uses a future candle."""
    signal_only = run(candles=SCRIPTED[:7])  # bars 0-6: signal, no fill bar
    truncated = run(candles=SCRIPTED[:8])  # bars 0-7: fill, still open
    full = run(candles=SCRIPTED)
    appended = run(candles=APPENDED)

    # A run that ends on the signal bar still records the signal —
    # with outcome "pending", because its fill would have been
    # decided by the next bar's open, which the run never sees.
    assert len(signal_only["signals"]) == 1
    assert signal_only["signals"][0]["bar"] == 6
    assert signal_only["signals"][0]["direction"] == "BUY"
    assert signal_only["signals"][0]["outcome"] == "pending"
    assert signal_only["trades"] == []

    # The truncated run ends with the trade still open at the last
    # candle: closed at the last close, reason end_of_data.
    assert len(truncated["trades"]) == 1
    assert truncated["trades"][0]["exit_reason"] == "end_of_data"
    assert truncated["trades"][0]["exit_bar"] == 7

    # The trade that happened is identical in every run, however
    # many candles follow it.
    for result in (truncated, full, appended):
        trade = result["trades"][0]
        assert trade["entry_bar"] == 7
        assert trade["entry"] == 1.0855
        assert trade["stop_loss"] == 1.0818
        assert trade["take_profit"] == 1.0929
        assert trade["direction"] == "BUY"

    # The signal was decided at bar 6, using only bars 0-6 — the
    # first signal and the first trade are identical in every run,
    # however many candles follow them. (Later bars may fire new
    # signals of their own — the sweep stays fresh for 20 bars —
    # but they never rewrite the trades that already happened.)
    assert (
        signal_only["signals"][0]["conditions"]
        == full["signals"][0]["conditions"]
    )
    assert full["signals"][0] == appended["signals"][0]
    assert full["trades"][0] == appended["trades"][0]


def test_vetoed_setup_produces_no_trade():
    """A plan whose max risk is below the requested risk is vetoed
    by the risk engine — no trade on that bar."""
    veto_plan = TradingPlan(
        **{**DEFAULT_PLAN.model_dump(), "max_account_risk_percent": 0.5}
    )
    result = run(plan=veto_plan, risk_percent=1.0)
    assert result["trades"] == []
    # No trade opens, so the setup keeps firing on later bars while
    # the sweep is fresh — every signal that reaches a fill bar is
    # vetoed by the engine. (The last signal is still "pending": the
    # run ends before its fill bar.)
    assert len(result["signals"]) >= 1
    assert result["signals"][0]["bar"] == 6
    resolved = [s for s in result["signals"] if s["outcome"] != "pending"]
    assert resolved
    assert all(s["outcome"] == "vetoed" for s in resolved)
    assert all(s["reasons"] for s in resolved)
    assert "exceeds the plan maximum" in resolved[0]["reasons"][0]
    assert result["metrics"]["total_trades"] == 0


def test_unknown_condition_never_triggers():
    """A condition the engine cannot detect is reported as
    unevaluated — it can never trigger a trade, and the run says
    so instead of silently ignoring the trader's rule."""
    plan = TradingPlan(
        **{
            **DEFAULT_PLAN.model_dump(),
            "entry_conditions": ["liquidity_sweep", "news_filter"],
        }
    )
    result = run(plan=plan)
    assert result["trades"] == []
    assert result["signals"] == []
    assert result["unevaluated_conditions"] == ["news_filter"]


def test_no_setup_no_trade():
    """A flat series has no structure, no sweep, no shift — and
    therefore no trade, no signal, and zero metrics."""
    flat = [
        candle(f"2026-12-08T09:{i:02d}", 1.0850, 1.0850, 1.0850, 1.0850)
        for i in range(30)
    ]
    result = run(candles=flat)
    assert result["trades"] == []
    assert result["signals"] == []
    assert result["metrics"]["total_trades"] == 0
    assert result["metrics"]["cumulative_r"] == []


# ----------------------------------------------------------------------
# Feature 12: spread + slippage (adverse fill costs)
# ----------------------------------------------------------------------
#
# Hand-worked on the scripted series (zero-cost outcome +1.0R):
# entry fill at the next bar's open 1.0855, stop loss 1.0818.
#
# * Spread 10 pips, slippage 0: entry fills at 1.0865 (10 pips
#   worse), risk 47 pips, TP 1.0959 — bar 8's high 1.0935 never
#   reaches it, so no partial; the breakeven trigger 1.0912 is
#   reached, the stop moves to 1.0865, and bar 9 exits there at
#   exactly 0.0R. The spread alone turned a +1.0R trade into a
#   scratch.
# * Spread 10 pips, slippage 5 pips: entry fills 15 pips worse
#   at 1.087, risk 52 pips, TP 1.0974 — bar 8's high 1.0935
#   never reaches it, so no partial; the breakeven trigger
#   1.0922 is reached, the stop moves to 1.087, and bar 9 exits
#   there slipped 5 pips to 1.0865 — (1.0865 - 1.087) / 52 pips
#   = -0.10R. Slippage on the exit costs real money.


def test_spread_worsens_the_fill_and_the_outcome():
    result = run(spread_pips=10.0, slippage_pips=0.0)
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["entry"] == 1.0865
    assert trade["risk_pips"] == 47.0
    assert trade["take_profit"] == 1.0959
    assert trade["fill_cost_pips"] == 10.0
    assert trade["partial_taken"] is False
    assert trade["exit_price"] == 1.0865
    assert trade["outcome_r"] == 0.0
    assert result["spread_pips"] == 10.0
    assert result["slippage_pips"] == 0.0
    assert result["metrics"]["total_r"] == 0.0


def test_slippage_worsens_the_exit():
    result = run(spread_pips=10.0, slippage_pips=5.0)
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["entry"] == 1.087
    assert trade["risk_pips"] == 52.0
    assert trade["take_profit"] == 1.0974
    assert trade["fill_cost_pips"] == 15.0
    assert trade["partial_taken"] is False
    assert trade["exit_price"] == 1.0865
    assert trade["exit_reason"] == "stop_loss"
    assert trade["outcome_r"] == -0.1
    assert result["slippage_pips"] == 5.0


def test_zero_cost_is_the_explicit_default():
    result = run()
    assert result["spread_pips"] == 0.0
    assert result["slippage_pips"] == 0.0
    assert result["trades"][0]["fill_cost_pips"] == 0.0
    assert result["trades"][0]["outcome_r"] == 1.0
    assert "rule engine only" in result["note"]
    assert "not the AI's live judgment" in result["note"]


def test_costs_are_deterministic_and_causal():
    costed = run(spread_pips=10.0, slippage_pips=5.0)
    assert run(spread_pips=10.0, slippage_pips=5.0) == costed
    # Appending future candles never rewrites the trade that
    # already happened — costs included.
    appended = run(candles=APPENDED, spread_pips=10.0, slippage_pips=5.0)
    assert appended["trades"][0] == costed["trades"][0]
    assert appended["signals"][0] == costed["signals"][0]


# ----------------------------------------------------------------------
# API: journal, performance, backtests
# ----------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores and no live feed configured."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    journal_store = JournalStore(
        runtime_path=tmp_path / "runtime" / "journal.json"
    )
    trade_plan_store = TradePlanStore(
        runtime_path=tmp_path / "runtime" / "trade_plans.json"
    )
    monitoring_store = MonitoringSessionStore(
        runtime_path=tmp_path / "runtime" / "monitoring_sessions.json"
    )
    notification_store = NotificationStore(
        runtime_path=tmp_path / "runtime" / "notifications.json"
    )
    backtest_store = BacktestStore(
        runtime_path=tmp_path / "runtime" / "backtests.json"
    )
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_journal_store] = (
        lambda: journal_store
    )
    main.app.dependency_overrides[main.get_trade_plan_store] = (
        lambda: trade_plan_store
    )
    main.app.dependency_overrides[main.get_monitoring_store] = (
        lambda: monitoring_store
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: notification_store
    )
    main.app.dependency_overrides[main.get_backtest_store] = (
        lambda: backtest_store
    )
    main.app.dependency_overrides[main.get_feed_provider_dep] = lambda: None
    with TestClient(main.app) as test_client:
        yield test_client, journal_store
    main.app.dependency_overrides.clear()


def test_performance_empty_journal_is_zeros(client):
    test_client, _ = client
    resp = test_client.get("/performance")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_trades"] == 0
    assert body["wins"] == 0
    assert body["losses"] == 0
    assert body["win_rate"] == 0.0
    assert body["total_r"] == 0.0
    assert body["average_r"] == 0.0
    assert body["max_drawdown_r"] == 0.0
    assert body["max_consecutive_losses"] == 0
    assert body["cumulative_r"] == []
    assert body["by_strategy"] == {}
    assert body["by_instrument"] == {}
    assert "no trades logged yet" in body["note"].lower()


def _journal_entry(
    strategy_name="Scalp A",
    instrument="EUR/USD",
    outcome_r=2.0,
    source="trade_plan_close",
    status="closed",
):
    return {
        "source": source,
        "strategy_name": strategy_name,
        "instrument": instrument,
        "timeframe": "15M",
        "direction": "BUY",
        "entry": 1.08500,
        "stop_loss": 1.08300,
        "take_profit": 1.08900,
        "outcome_r": outcome_r,
        "status": status,
    }


def test_performance_metrics_math(client):
    test_client, journal_store = client
    # Hand-built journal: 6 closed trades, 3 wins / 3 losses.
    outcomes = [2.0, -1.0, -1.0, 1.5, -1.0, 3.0]
    strategies = ["Scalp A", "Scalp A", "Scalp B", "Scalp A", "Scalp B", "Scalp B"]
    for outcome, strategy in zip(outcomes, strategies):
        journal_store.create(
            _journal_entry(strategy_name=strategy, outcome_r=outcome)
        )
    # An open entry (no outcome yet) and a backtest entry must not
    # change the numbers.
    journal_store.create(_journal_entry(outcome_r=None, status="open"))
    journal_store.create(_journal_entry(outcome_r=5.0, source="backtest"))

    body = test_client.get("/performance").json()
    assert body["total_trades"] == 6
    assert body["wins"] == 3
    assert body["losses"] == 3
    assert body["win_rate"] == 0.5
    assert body["total_r"] == 3.5
    assert body["average_r"] == 0.58
    assert body["average_win_r"] == 2.17
    assert body["average_loss_r"] == -1.0
    # Cumulative: 2, 1, 0, 1.5, 0.5, 3.5 — peak 2, trough 0.
    assert body["max_drawdown_r"] == 2.0
    assert body["max_consecutive_losses"] == 2
    assert [p["cumulative_r"] for p in body["cumulative_r"]] == [
        2.0,
        1.0,
        0.0,
        1.5,
        0.5,
        3.5,
    ]
    assert body["by_strategy"]["Scalp A"]["trades"] == 3
    assert body["by_strategy"]["Scalp A"]["total_r"] == 2.5
    assert body["by_strategy"]["Scalp B"]["trades"] == 3
    assert body["by_strategy"]["Scalp B"]["total_r"] == 1.0
    assert body["by_instrument"]["EUR/USD"]["trades"] == 6
    assert body["open_trades"] == 1


def test_journal_endpoints_and_filters(client):
    test_client, journal_store = client
    first = journal_store.create(
        _journal_entry(strategy_name="Scalp A", instrument="EUR/USD")
    )
    journal_store.create(
        _journal_entry(strategy_name="Scalp B", instrument="GBP/USD")
    )

    listed = test_client.get("/journal").json()["entries"]
    assert len(listed) == 2
    # Newest first.
    assert listed[0]["created_at"] >= listed[1]["created_at"]

    filtered = test_client.get("/journal?strategy=Scalp B").json()["entries"]
    assert len(filtered) == 1
    assert filtered[0]["strategy_name"] == "Scalp B"
    filtered = test_client.get("/journal?instrument=GBP/USD").json()["entries"]
    assert len(filtered) == 1

    one = test_client.get(f"/journal/{first['id']}").json()
    assert one["id"] == first["id"]
    assert test_client.get("/journal/nope").status_code == 404

    resp = test_client.delete(f"/journal/{first['id']}")
    assert resp.status_code == 204
    assert test_client.get(f"/journal/{first['id']}").status_code == 404
    assert test_client.delete("/journal/nope").status_code == 404
    assert len(test_client.get("/journal").json()["entries"]) == 1


def test_trade_plan_close_writes_journal_once(client):
    test_client, _ = client
    resp = test_client.post(
        "/trade-plans",
        json={
            "direction": "BUY",
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "entry": 1.08500,
            "stop_loss": 1.08300,
            "take_profit": 1.08900,
            "account_balance": 10000.0,
            "risk_percent": 1.0,
        },
    )
    assert resp.status_code == 201, resp.text
    plan = resp.json()["trade_plan"]
    assert test_client.post(
        f"/trade-plans/{plan['id']}/status", json={"status": "active"}
    ).status_code == 200
    resp = test_client.post(
        f"/trade-plans/{plan['id']}/status",
        json={"status": "closed", "outcome_r": 1.5},
    )
    assert resp.status_code == 200, resp.text

    entries = test_client.get("/journal").json()["entries"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["source"] == "trade_plan_close"
    assert entry["trade_plan_id"] == plan["id"]
    assert entry["strategy_name"] == plan["strategy_name"]
    assert entry["outcome_r"] == 1.5
    assert entry["status"] == "closed"

    perf = test_client.get("/performance").json()
    assert perf["total_trades"] == 1
    assert perf["total_r"] == 1.5


def test_monitoring_exit_writes_journal_once(client):
    test_client, _ = client
    plan = test_client.post(
        "/trade-plans",
        json={
            "direction": "BUY",
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "entry": 1.08500,
            "stop_loss": 1.08300,
            "take_profit": 1.08900,
            "account_balance": 10000.0,
            "risk_percent": 1.0,
        },
    ).json()["trade_plan"]
    session = test_client.post(
        "/monitoring/sessions",
        json={"trade_plan_id": plan["id"]},
    ).json()["session"]
    session_id = session["id"]

    def tick(**body):
        resp = test_client.post(
            f"/monitoring/sessions/{session_id}/tick", json=body
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    tick(
        price=1.08500,
        conditions=[
            {"rule": "liquidity_sweep", "passed": True, "evidence": "swept"},
            {
                "rule": "market_structure_shift",
                "passed": True,
                "evidence": "shifted",
            },
        ],
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
    )
    assert test_client.post(
        f"/monitoring/sessions/{session_id}/confirm-entry"
    ).status_code == 200
    # Price hits the stop loss: EXITED at -1.0R.
    exited = tick(price=1.08300)
    assert exited["state"] == "EXITED"
    assert exited["outcome_r"] == -1.0

    entries = test_client.get("/journal").json()["entries"]
    assert len(entries) == 1
    assert entries[0]["source"] == "monitoring_exit"
    assert entries[0]["trade_plan_id"] == plan["id"]
    assert entries[0]["monitoring_session_id"] == session_id
    assert entries[0]["outcome_r"] == -1.0

    # The linked plan closed through the loop, and the journal still
    # holds exactly one entry for it — no duplicate from the close.
    assert test_client.get(f"/trade-plans/{plan['id']}").json()["status"] == "closed"
    assert (
        test_client.get("/performance").json()["total_trades"] == 1
    )


def test_backtests_api(client):
    test_client, _ = client
    resp = test_client.post(
        "/backtests",
        json={
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "candle_source": "simulated",
            "candle_limit": 100,
        },
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["id"]
    assert run["candle_source"] == "simulated"
    assert run["candle_origin"] == "simulated"
    assert run["candle_count"] == 100
    assert run["strategy_name"] == "Default plan"
    assert "metrics" in run
    assert "trades" in run
    assert "signals" in run
    assert "not a promise" in run["note"]

    listed = test_client.get("/backtests").json()["backtests"]
    assert len(listed) == 1
    assert listed[0]["id"] == run["id"]
    assert test_client.get(f"/backtests/{run['id']}").json()["id"] == run["id"]
    assert test_client.get("/backtests/nope").status_code == 404

    # Backtest trades never appear in live performance.
    assert test_client.get("/performance").json()["total_trades"] == 0
    assert test_client.get("/journal").json()["entries"] == []


def test_backtests_api_errors(client):
    test_client, _ = client
    # Live mode with no feed configured: honest 503, never a
    # silent fall-back to simulation.
    resp = test_client.post(
        "/backtests",
        json={"candle_source": "live", "candle_limit": 100},
    )
    assert resp.status_code == 503, resp.text
    # Unknown plan: 404.
    resp = test_client.post(
        "/backtests", json={"strategy_id": "nope", "candle_limit": 100}
    )
    assert resp.status_code == 404, resp.text
    # Bad candle source: 422 from the request model.
    resp = test_client.post(
        "/backtests", json={"candle_source": "scraped", "candle_limit": 100}
    )
    assert resp.status_code == 422, resp.text
    # Candle limit bounds: 422.
    resp = test_client.post(
        "/backtests", json={"candle_source": "simulated", "candle_limit": 5}
    )
    assert resp.status_code == 422, resp.text


def test_performance_counts_broker_close(client):
    # Regression: a closed paper position (source="broker_close")
    # was journaled but never counted by GET /performance.
    test_client, journal_store = client
    journal_store.create(_journal_entry(outcome_r=2.0, source="broker_close"))
    journal_store.create(_journal_entry(outcome_r=-1.0, source="broker_close"))
    body = test_client.get("/performance").json()
    assert body["total_trades"] == 2
    assert body["wins"] == 1
    assert body["losses"] == 1
    assert body["total_r"] == 1.0


def _candle_json(bar):
    return {
        "time": bar.time,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
    }


def test_backtests_supplied_bridge_candles(client):
    # Feature 12: the frontend fetches MT5 bridge candles with
    # getBridgeCandles and sends them with the run — the backend
    # cannot reach the bridge itself. The replay is the same
    # engine on the same candles, 15 bars later than the
    # unpadded scripted series.
    test_client, _ = client
    resp = test_client.post(
        "/backtests",
        json={
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "candle_source": "supplied",
            "candles": [_candle_json(b) for b in PADDED],
            "spread_pips": 1.0,
            "slippage_pips": 0.5,
        },
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["candle_source"] == "supplied"
    assert run["candle_origin"] == "supplied"
    assert run["candle_count"] == 25
    assert run["spread_pips"] == 1.0
    assert run["slippage_pips"] == 0.5
    assert "rule engine only" in run["note"]
    assert len(run["trades"]) == 1
    trade = run["trades"][0]
    assert trade["direction"] == "BUY"
    assert trade["signal_bar"] == 21
    assert trade["entry_bar"] == 22
    assert trade["entry"] == 1.08565  # 1.0855 open + 1.5 pips costs
    assert trade["fill_cost_pips"] == 1.5
    assert trade["exit_price"] == 1.0856  # slipped 0.5 pips off 1.08565
    assert trade["outcome_r"] == 0.99
    # The same candles through the engine directly give the same
    # trade — the endpoint adds no behaviour of its own.
    direct = run_backtest(
        DEFAULT_PLAN,
        list(PADDED),
        instrument="EUR/USD",
        timeframe="15M",
        candle_source="supplied",
        candle_origin="supplied",
        spread_pips=1.0,
        slippage_pips=0.5,
    )
    assert run["trades"] == direct["trades"]
    assert run["signals"] == direct["signals"]


def test_backtests_supplied_candles_validation(client):
    test_client, _ = client
    # No candles at all: 422.
    resp = test_client.post(
        "/backtests",
        json={"candle_source": "supplied", "candle_limit": 100},
    )
    assert resp.status_code == 422, resp.text
    # Fewer than 20 candles: 422.
    resp = test_client.post(
        "/backtests",
        json={
            "candle_source": "supplied",
            "candles": [_candle_json(b) for b in SCRIPTED],
        },
    )
    assert resp.status_code == 422, resp.text
    # A malformed candle (high below its open): 422 from the
    # request model, never silently repaired.
    bad = [_candle_json(b) for b in PADDED]
    bad[0]["high"] = 1.0800
    resp = test_client.post(
        "/backtests",
        json={"candle_source": "supplied", "candles": bad},
    )
    assert resp.status_code == 422, resp.text
    # Negative costs: 422.
    resp = test_client.post(
        "/backtests",
        json={
            "candle_source": "simulated",
            "candle_limit": 100,
            "spread_pips": -1.0,
        },
    )
    assert resp.status_code == 422, resp.text
    resp = test_client.post(
        "/backtests",
        json={
            "candle_source": "simulated",
            "candle_limit": 100,
            "slippage_pips": 51.0,
        },
    )
    assert resp.status_code == 422, resp.text

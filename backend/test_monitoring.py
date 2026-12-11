"""Tests for the Phase 4 live monitoring loop.

The loop under test: WATCHING -> WAITING (names what is missing)
-> CONFIRMATION (all conditions + engine approval) -> IN_TRADE
(confirm) -> MANAGING (hold / breakeven / partial / exit) -> EXITED
(outcome in R, plan closed) -> WATCHING for the next setup.

Ticks are driven by inline observations (price + per-rule
conditions + levels) and by scripted simulated-feed prices, so the
whole loop is testable without a market-data key. One test drives a
tick from a Phase 2 screenshot analysis through the mock provider.

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient

import main
import monitoring
from models import MonitoringState
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from test_analysis import BUY_READING, PNG_1X1
from vision_mock import MockVisionProvider

# The verified worked example from the brief (RR 1:2):
#   EUR/USD BUY, entry 1.08500, SL 1.08300, TP 1.08900
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
BUY_LEVELS = {"entry": 1.08500, "stop_loss": 1.08300, "take_profit": 1.08900}

BUY_MANUAL_PLAN = {
    "direction": "BUY",
    "instrument": "EUR/USD",
    "timeframe": "15M",
    "entry": 1.08500,
    "stop_loss": 1.08300,
    "take_profit": 1.08900,
    "account_balance": 10000.0,
    "risk_percent": 1.0,
}


def cond(rule, passed, evidence=""):
    return {"rule": rule, "passed": passed, "evidence": evidence}


def forming_conditions():
    """Only the liquidity sweep has happened — the shift is missing."""
    return [cond("liquidity_sweep", True, "swept the equal lows")]


def full_conditions():
    return [
        cond("liquidity_sweep", True, "swept the equal lows"),
        cond("market_structure_shift", True, "displacement broke the high"),
    ]


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores and a BUY mock provider."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    analysis_store = AnalysisStore(
        runtime_path=tmp_path / "runtime" / "analyses.json"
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
    journal_store = JournalStore(
        runtime_path=tmp_path / "runtime" / "journal.json"
    )
    provider = MockVisionProvider(BUY_READING)
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: analysis_store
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
    main.app.dependency_overrides[main.get_journal_store] = (
        lambda: journal_store
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def create_session(client, **body):
    resp = client.post("/monitoring/sessions", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["session"]


def tick(client, session_id, **body):
    return client.post(f"/monitoring/sessions/{session_id}/tick", json=body)


def drive_to_confirmation(client, session_id, **levels):
    """One tick with every condition met and valid levels."""
    body = {
        "price": 1.08500,
        "conditions": full_conditions(),
        "direction": "BUY",
        **BUY_LEVELS,
    }
    body.update(levels)
    resp = tick(client, session_id, **body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "CONFIRMATION", resp.text
    return resp.json()


def test_session_created_watching_simulated(client):
    session = create_session(client)
    assert session["state"] == "WATCHING"
    assert session["feed_mode"] == "simulated"
    assert "SIMULATED" in session["feed_label"]
    assert "not live market data" in session["feed_label"]
    assert session["strategy_name"] == "Default plan"
    assert session["instrument"] == "EUR/USD"
    assert session["timeframe"] == "15M"
    assert session["trades_today"] == 0
    assert len(session["instruction_log"]) == 1
    assert session["instruction_log"][0]["rule"] == "session started"


def test_live_mode_without_key_503(client, monkeypatch):
    monkeypatch.delenv("FEED_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    resp = client.post("/monitoring/sessions", json={"feed_mode": "live"})
    assert resp.status_code == 503
    assert "not configured" in resp.json()["detail"]


def test_watching_to_waiting_names_missing(client):
    session = create_session(client)
    resp = tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
        invalidation=1.0825,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WAITING"
    # WAITING names what is missing, what it watches for, what kills it.
    assert body["missing_conditions"] == ["market_structure_shift"]
    assert "market_structure_shift" in body["watch_for"]
    assert any("1.0825" in kill for kill in body["kill_conditions"])
    assert any("WAIT" in entry["instruction"] for entry in body["instruction_log"])
    assert all(entry["rule"] for entry in body["instruction_log"])


def test_waiting_to_confirmation_all_conditions(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    body = drive_to_confirmation(client, session["id"])
    assert body["state"] == "CONFIRMATION"
    assert body["levels"] == {
        "entry": 1.085,
        "stop_loss": 1.083,
        "take_profit": 1.089,
        "take_profit_2": None,
    }
    # Engine numbers: the worked example, computed by the engine.
    assert body["risk"]["risk_reward_ratio"] == 2.0
    assert body["risk"]["risk_amount"] == 100.0
    assert body["risk"]["position_size_lots"] == 0.5
    assert body["direction"] == "BUY"
    assert body["instruction_log"][-1]["instruction"].startswith("BUY")


def test_veto_rr_below_minimum_stays_waiting(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    # RR 1:0.5 — below the plan's 1:2 minimum.
    resp = tick(
        client,
        session["id"],
        price=1.08500,
        conditions=full_conditions(),
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08600,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WAITING"
    assert any("below the plan minimum" in r for r in body["reasons"])
    assert body["levels"] is None


def test_daily_limit_blocks_new_setups(client):
    # The default plan allows 3 trades/day; this trader already took 3.
    session = create_session(client, trades_today=3)
    resp = tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WATCHING"
    assert any(
        "Daily trade limit" in entry["instruction"]
        for entry in body["instruction_log"]
    )


def test_confirm_entry_activates_trade_plan(client):
    plan_id = client.post("/trade-plans", json=BUY_MANUAL_PLAN).json()[
        "trade_plan"
    ]["id"]
    session = create_session(client, trade_plan_id=plan_id)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session["id"])
    resp = client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "IN_TRADE"
    assert body["trades_today"] == 1
    assert (
        client.get(f"/trade-plans/{plan_id}").json()["status"] == "active"
    )
    # The next tick moves IN_TRADE -> MANAGING with a hold.
    resp = tick(client, session["id"], price=1.08500)
    assert resp.json()["state"] == "MANAGING"
    assert resp.json()["instruction_log"][-1]["instruction"].startswith("Hold")


def test_decline_returns_to_watching(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session["id"])
    resp = client.post(f"/monitoring/sessions/{session['id']}/decline")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WATCHING"
    assert "no chasing" in body["instruction_log"][-1]["instruction"]
    assert body["levels"] is None


def test_managing_breakeven_partial_exit_and_plan_close(client):
    plan_id = client.post("/trade-plans", json=BUY_MANUAL_PLAN).json()[
        "trade_plan"
    ]["id"]
    # Scripted simulated prices, one per tick after confirmation:
    # hold -> breakeven (+1R) -> partial (TP1) -> stop loss at breakeven.
    session = create_session(
        client,
        trade_plan_id=plan_id,
        simulation_prices=[1.08500, 1.08700, 1.08900, 1.08500],
    )
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session["id"])
    client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")

    # Tick 1 (1.08500): IN_TRADE -> MANAGING, hold.
    body = tick(client, session["id"]).json()
    assert body["state"] == "MANAGING"
    assert body["instruction_log"][-1]["instruction"].startswith("Hold")
    assert client.get(f"/trade-plans/{plan_id}").json()["status"] == "active"

    # Tick 2 (1.08700 = entry + 1R): move stop loss to breakeven.
    body = tick(client, session["id"]).json()
    last = body["instruction_log"][-1]
    assert "Move stop loss to breakeven" in last["instruction"]
    assert last["rule"] == "breakeven at +1R"
    assert client.get(f"/trade-plans/{plan_id}").json()["status"] == "managed"

    # Tick 3 (1.08900 = TP1): take the partial.
    body = tick(client, session["id"]).json()
    last = body["instruction_log"][-1]
    assert "Take partial profit" in last["instruction"]
    assert last["rule"] == "partial at first target (TP1)"

    # Tick 4 (1.08500 = breakeven): stop loss hit at breakeven.
    body = tick(client, session["id"]).json()
    assert body["state"] == "EXITED"
    assert body["outcome_r"] == 0.0
    assert "stop loss hit" in body["exit_reason"]
    closed = client.get(f"/trade-plans/{plan_id}").json()
    assert closed["status"] == "closed"
    assert closed["outcome_r"] == 0.0

    # The next tick returns the loop to WATCHING for the next setup —
    # with the last outcome still on the session.
    body = tick(client, session["id"], price=1.08500).json()
    assert body["state"] == "WATCHING"
    assert body["outcome_r"] == 0.0


def test_waiting_invalidation_returns_to_watching(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
        invalidation=1.0825,
    )
    resp = tick(client, session["id"], price=1.0825)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WATCHING"
    assert any(
        "invalidated" in entry["instruction"]
        for entry in body["instruction_log"]
    )


def test_excluded_condition_abandons_setup(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    resp = tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
        excluded_present=["high_impact_news"],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WATCHING"
    assert any(
        "excluded condition present: high_impact_news" in reason
        for entry in body["instruction_log"]
        for reason in entry["reasons"]
    )


def test_screenshot_tick_drives_confirmation(client):
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={},
    )
    assert resp.status_code == 200, resp.text
    analysis_id = resp.json()["id"]
    session = create_session(client)
    resp = tick(client, session["id"], screenshot_analysis_id=analysis_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "CONFIRMATION"
    assert body["direction"] == "BUY"
    assert body["levels"]["entry"] == 1.085
    assert body["risk"]["risk_reward_ratio"] == 2.0


def test_screenshot_for_wrong_instrument_422(client):
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={},
    )
    analysis_id = resp.json()["id"]
    session = create_session(client, instrument="GBP/USD")
    resp = tick(client, session["id"], screenshot_analysis_id=analysis_id)
    assert resp.status_code == 422
    assert "GBP/USD" in resp.json()["detail"]


def test_tick_on_stopped_session_409(client):
    session = create_session(client)
    client.post(f"/monitoring/sessions/{session['id']}/stop")
    resp = tick(client, session["id"], price=1.08500)
    assert resp.status_code == 409


def test_confirm_from_wrong_state_409(client):
    session = create_session(client)
    resp = client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")
    assert resp.status_code == 409
    resp = client.post(f"/monitoring/sessions/{session['id']}/decline")
    assert resp.status_code == 409


def test_reset_returns_to_watching(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    resp = client.post(f"/monitoring/sessions/{session['id']}/reset")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WATCHING"
    assert body["missing_conditions"] == []
    assert body["instruction_log"][-1]["rule"] == "session reset"


def test_stop_is_idempotent(client):
    session = create_session(client)
    resp = client.post(f"/monitoring/sessions/{session['id']}/stop")
    assert resp.status_code == 200
    assert resp.json()["state"] == "IDLE"
    assert resp.json()["stopped"] is True
    resp = client.post(f"/monitoring/sessions/{session['id']}/stop")
    assert resp.status_code == 200
    assert resp.json()["state"] == "IDLE"


def test_waiting_summary_names_missing():
    from models import DEFAULT_PLAN

    missing, watch_for, kill = monitoring.summarise_waiting(
        DEFAULT_PLAN,
        {"liquidity_sweep": (True, "swept")},
        invalidation=1.0825,
    )
    assert missing == ["market_structure_shift"]
    assert "market_structure_shift" in watch_for
    assert any("1.0825" in item for item in kill)


def test_instruction_log_names_a_rule_on_every_entry(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session["id"])
    body = client.get(f"/monitoring/sessions/{session['id']}").json()
    assert len(body["instruction_log"]) >= 3
    for entry in body["instruction_log"]:
        assert entry["rule"], "every instruction must name its rule"
        assert entry["state"] in [s.value for s in MonitoringState]


def test_unknown_session_404(client):
    assert client.get("/monitoring/sessions/nope").status_code == 404
    assert (
        client.post("/monitoring/sessions/nope/tick", json={}).status_code
        == 404
    )
    assert (
        client.post(
            "/monitoring/sessions/nope/confirm-entry"
        ).status_code
        == 404
    )


def test_sessions_listed_newest_first(client):
    first = create_session(client)
    second = create_session(client, instrument="GBP/USD")
    listed = client.get("/monitoring/sessions").json()["sessions"]
    assert [s["id"] for s in listed] == [second["id"], first["id"]]


def test_tick_entry_equals_stop_loss_stays_waiting(client):
    # Regression: a tick whose levels have entry == stop loss
    # crashed the monitoring loop with an uncaught ValueError
    # (HTTP 500). The loop must stay in WAITING with the veto.
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    resp = tick(
        client,
        session["id"],
        price=1.08500,
        conditions=full_conditions(),
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08500,
        take_profit=1.08900,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "WAITING"
    assert any("risk distance" in r for r in body["reasons"])
    assert body["levels"] is None

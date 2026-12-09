"""Tests for the Phase 3 executable trade plans.

A trade plan is an approved setup packaged with engine numbers and
management rules. The flow under test: approved analysis -> trade
plan (exact engine numbers, correct management rules) -> lifecycle
(planned -> active -> managed -> closed with an outcome in R).

The vision provider is a mock injected through FastAPI's dependency
override, so approved and vetoed analyses are both testable without
an API key.

Run with:  python3 -m pytest backend/ -v
"""

import base64

import pytest
from fastapi.testclient import TestClient

import main
from store import (
    AnalysisStore,
    JournalStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from test_analysis import BUY_READING, LOW_RR_READING, PNG_1X1, set_provider
from vision_mock import MockVisionProvider

# Manual SELL worked example (mirror of the BUY one):
#   EUR/USD SELL, entry 1.08500, SL 1.08700, TP 1.08100
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
SELL_MANUAL = {
    "direction": "SELL",
    "instrument": "EUR/USD",
    "timeframe": "15M",
    "entry": 1.08500,
    "stop_loss": 1.08700,
    "take_profit": 1.08100,
    "account_balance": 10000.0,
    "risk_percent": 1.0,
}

BUY_MANUAL = {
    "direction": "BUY",
    "instrument": "EUR/USD",
    "timeframe": "15M",
    "entry": 1.08500,
    "stop_loss": 1.08300,
    "take_profit": 1.08900,
    "account_balance": 10000.0,
    "risk_percent": 1.0,
}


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
    journal_store = JournalStore(
        runtime_path=tmp_path / "runtime" / "journal.json"
    )
    notification_store = NotificationStore(
        runtime_path=tmp_path / "runtime" / "notifications.json"
    )
    provider = MockVisionProvider(BUY_READING)
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: analysis_store
    )
    main.app.dependency_overrides[main.get_trade_plan_store] = (
        lambda: trade_plan_store
    )
    main.app.dependency_overrides[main.get_journal_store] = (
        lambda: journal_store
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: notification_store
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def run_analysis(client, **data):
    """Run one mock chart analysis and return its id."""
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data=data,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def create_plan(client, **body):
    return client.post("/trade-plans", json=body)


def test_plan_from_approved_analysis(client):
    analysis_id = run_analysis(client)
    resp = create_plan(client, analysis_id=analysis_id)
    assert resp.status_code == 201, resp.text
    plan = resp.json()["trade_plan"]
    assert plan["status"] == "planned"
    assert plan["analysis_id"] == analysis_id
    assert plan["strategy_id"] == "default"
    assert plan["strategy_name"] == "Default plan"
    assert plan["direction"] == "BUY"
    assert plan["instrument"] == "EUR/USD"
    assert plan["timeframe"] == "15M"
    assert plan["entry"] == 1.085
    assert plan["stop_loss"] == 1.083
    assert plan["take_profit"] == 1.089
    assert plan["take_profit_2"] is None
    # Engine numbers: the worked example, computed by the engine.
    assert plan["risk_pips"] == 20.0
    assert plan["reward_pips"] == 40.0
    assert plan["risk_reward_ratio"] == 2.0
    assert plan["risk_amount"] == 100.0
    assert plan["position_size_lots"] == 0.5
    # Invalidation defaults to the stop loss when not supplied.
    assert plan["invalidation"] == 1.083
    # Management rules, derived from the engine numbers (1R = 20 pips).
    mgmt = plan["management"]
    assert mgmt["breakeven_trigger"] == 1.087  # entry + 1R for a BUY
    assert mgmt["partial_target"] == 1.089  # TP1
    assert mgmt["partial_percent"] == 50.0
    assert mgmt["trailing_trigger"] == 1.089
    assert "1.087" in mgmt["trailing_rule"]  # locks in +1R after TP1
    assert "1.083" in mgmt["exit_rule"]  # invalidation level named
    assert plan["outcome_r"] is None
    assert plan["closed_at"] is None
    assert [h["status"] for h in plan["status_history"]] == ["planned"]


def test_plan_rejected_from_vetoed_analysis(client):
    set_provider(LOW_RR_READING)
    analysis_id = run_analysis(client)
    resp = create_plan(client, analysis_id=analysis_id)
    assert resp.status_code == 422
    assert "vetoed" in resp.json()["detail"] or "NO TRADE" in resp.json()["detail"]
    # No plan was created.
    assert client.get("/trade-plans").json()["trade_plans"] == []


def test_plan_from_manual_levels_sell(client):
    resp = create_plan(client, **SELL_MANUAL)
    assert resp.status_code == 201, resp.text
    plan = resp.json()["trade_plan"]
    assert plan["analysis_id"] is None
    assert plan["direction"] == "SELL"
    assert plan["risk_pips"] == 20.0
    assert plan["reward_pips"] == 40.0
    assert plan["risk_reward_ratio"] == 2.0
    assert plan["risk_amount"] == 100.0
    assert plan["position_size_lots"] == 0.5
    # Breakeven trigger is entry - 1R for a SELL.
    assert plan["management"]["breakeven_trigger"] == 1.083
    assert plan["management"]["partial_target"] == 1.081


def test_manual_levels_failing_plan_rules_rejected(client):
    bad = {**BUY_MANUAL, "take_profit": 1.086}  # RR 1:0.5, below 1:2
    resp = create_plan(client, **bad)
    assert resp.status_code == 422
    assert "below the plan minimum" in resp.json()["detail"]
    assert client.get("/trade-plans").json()["trade_plans"] == []


def test_tp2_support(client):
    resp = create_plan(client, **BUY_MANUAL, take_profit_2=1.093)
    assert resp.status_code == 201, resp.text
    plan = resp.json()["trade_plan"]
    assert plan["take_profit"] == 1.089
    assert plan["take_profit_2"] == 1.093
    # TP2 numbers also come from the engine: 80 pips reward, RR 1:4.
    assert plan["reward_pips_2"] == 80.0
    assert plan["risk_reward_ratio_2"] == 4.0
    # The partial is still taken at TP1, not TP2.
    assert plan["management"]["partial_target"] == 1.089


def test_tp2_inside_tp1_rejected(client):
    resp = create_plan(client, **BUY_MANUAL, take_profit_2=1.087)
    assert resp.status_code == 422
    assert client.get("/trade-plans").json()["trade_plans"] == []


def test_explicit_invalidation(client):
    resp = create_plan(client, **BUY_MANUAL, invalidation=1.0825)
    assert resp.status_code == 201, resp.text
    plan = resp.json()["trade_plan"]
    assert plan["invalidation"] == 1.0825
    assert "1.0825" in plan["management"]["exit_rule"]


def test_status_lifecycle(client):
    plan_id = create_plan(client, **BUY_MANUAL).json()["trade_plan"]["id"]

    def move(status, **extra):
        return client.post(
            f"/trade-plans/{plan_id}/status",
            json={"status": status, **extra},
        )

    resp = move("active")
    assert resp.status_code == 200, resp.text
    assert resp.json()["trade_plan"]["status"] == "active"

    resp = move("managed")
    assert resp.status_code == 200
    assert resp.json()["trade_plan"]["status"] == "managed"

    resp = move("closed", outcome_r=1.5)
    assert resp.status_code == 200
    closed = resp.json()["trade_plan"]
    assert closed["status"] == "closed"
    assert closed["outcome_r"] == 1.5
    assert closed["closed_at"] is not None
    assert [h["status"] for h in closed["status_history"]] == [
        "planned",
        "active",
        "managed",
        "closed",
    ]


def test_active_can_close_directly_with_loss(client):
    plan_id = create_plan(client, **BUY_MANUAL).json()["trade_plan"]["id"]
    client.post(f"/trade-plans/{plan_id}/status", json={"status": "active"})
    resp = client.post(
        f"/trade-plans/{plan_id}/status",
        json={"status": "closed", "outcome_r": -1.0},
    )
    assert resp.status_code == 200
    assert resp.json()["trade_plan"]["outcome_r"] == -1.0


def test_invalid_transitions_rejected(client):
    plan_id = create_plan(client, **BUY_MANUAL).json()["trade_plan"]["id"]

    # planned -> managed skips a step.
    resp = client.post(
        f"/trade-plans/{plan_id}/status", json={"status": "managed"}
    )
    assert resp.status_code == 409
    # planned -> closed is not a lifecycle step (delete instead).
    resp = client.post(
        f"/trade-plans/{plan_id}/status",
        json={"status": "closed", "outcome_r": 0.0},
    )
    assert resp.status_code == 409

    # Closed is terminal.
    client.post(f"/trade-plans/{plan_id}/status", json={"status": "active"})
    client.post(
        f"/trade-plans/{plan_id}/status",
        json={"status": "closed", "outcome_r": 2.0},
    )
    resp = client.post(
        f"/trade-plans/{plan_id}/status", json={"status": "active"}
    )
    assert resp.status_code == 409
    # Status is still closed.
    assert (
        client.get(f"/trade-plans/{plan_id}").json()["status"] == "closed"
    )


def test_close_requires_outcome_r(client):
    plan_id = create_plan(client, **BUY_MANUAL).json()["trade_plan"]["id"]
    client.post(f"/trade-plans/{plan_id}/status", json={"status": "active"})
    resp = client.post(
        f"/trade-plans/{plan_id}/status", json={"status": "closed"}
    )
    assert resp.status_code == 409
    assert "outcome_r" in resp.json()["detail"]


def test_outcome_r_only_on_close(client):
    plan_id = create_plan(client, **BUY_MANUAL).json()["trade_plan"]["id"]
    resp = client.post(
        f"/trade-plans/{plan_id}/status",
        json={"status": "active", "outcome_r": 1.0},
    )
    assert resp.status_code == 409


def test_unknown_analysis_404(client):
    resp = create_plan(client, analysis_id="nope")
    assert resp.status_code == 404


def test_unknown_strategy_404(client):
    resp = create_plan(client, **BUY_MANUAL, strategy_id="nope")
    assert resp.status_code == 404


def test_both_sources_422(client):
    analysis_id = run_analysis(client)
    resp = create_plan(client, analysis_id=analysis_id, **BUY_MANUAL)
    assert resp.status_code == 422


def test_manual_levels_incomplete_422(client):
    resp = create_plan(client, direction="BUY", entry=1.085)
    assert resp.status_code == 422


def test_no_active_plan_404_for_manual(client):
    client.delete("/strategies/default")
    resp = create_plan(client, **BUY_MANUAL)
    assert resp.status_code == 404


def test_list_newest_first_and_delete(client):
    first = create_plan(client, **BUY_MANUAL).json()["trade_plan"]
    second = create_plan(client, **SELL_MANUAL).json()["trade_plan"]
    listed = client.get("/trade-plans").json()["trade_plans"]
    assert [p["id"] for p in listed] == [second["id"], first["id"]]

    # Filter by status.
    client.post(
        f"/trade-plans/{second['id']}/status", json={"status": "active"}
    )
    active = client.get("/trade-plans?status=active").json()["trade_plans"]
    assert [p["id"] for p in active] == [second["id"]]

    # Delete.
    assert client.delete(f"/trade-plans/{first['id']}").status_code == 204
    assert client.get(f"/trade-plans/{first['id']}").status_code == 404
    assert client.delete(f"/trade-plans/{first['id']}").status_code == 404


def test_get_unknown_plan_404(client):
    assert client.get("/trade-plans/nope").status_code == 404
    assert (
        client.post("/trade-plans/nope/status", json={"status": "active"}).status_code
        == 404
    )


def test_manual_levels_entry_equals_stop_loss_rejected(client):
    # Regression: entry == stop loss crashed the endpoint with an
    # uncaught ValueError (HTTP 500) instead of the intended 422.
    bad = {**BUY_MANUAL, "stop_loss": 1.08500}  # entry == stop loss
    resp = create_plan(client, **bad)
    assert resp.status_code == 422
    assert "risk distance" in resp.json()["detail"]
    assert client.get("/trade-plans").json()["trade_plans"] == []

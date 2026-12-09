"""Tests for the Phase 7 execution gate (``execution.py``).

The gate is the only path from a trade plan to an order. It is
tested directly (no HTTP) with temp stores: idempotency, vetoes,
closed plans, and the live refusals (no credentials -> 503, live
not enabled -> 403).

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient

import main
from execution import ExecutionError, place_order_from_plan
from store import (
    BrokerStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)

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


@pytest.fixture()
def stores(tmp_path):
    """Temp stores wired into the app, returned for direct gate calls."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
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
    broker_store = BrokerStore(
        runtime_path=tmp_path / "runtime" / "broker.json"
    )
    main.app.dependency_overrides[main.get_store] = lambda: store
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
    main.app.dependency_overrides[main.get_broker_store] = (
        lambda: broker_store
    )
    with TestClient(main.app) as test_client:
        yield test_client, store, trade_plan_store, broker_store
    main.app.dependency_overrides.clear()


def create_plan(client, **body):
    resp = client.post("/trade-plans", json={**BUY_MANUAL_PLAN, **body})
    assert resp.status_code == 201, resp.text
    return resp.json()["trade_plan"]


def gate(stores, plan_id, **kwargs):
    _, store, trade_plan_store, broker_store = stores
    return place_order_from_plan(
        plan_id,
        trade_plan_store=trade_plan_store,
        strategy_store=store,
        broker_store=broker_store,
        **kwargs,
    )


def test_gate_places_paper_order_with_engine_units(stores):
    client, *_ = stores
    plan = create_plan(client)
    placed = gate(stores, plan["id"])
    assert placed["created"] is True
    assert placed["broker"] == "paper"
    order = placed["order"]
    assert order["status"] == "filled"
    assert order["filled_price"] == 1.085
    assert order["units_lots"] == 0.5  # engine: $100 / (20 x $10)
    assert order["risk_amount"] == 100.0
    assert order["risk_reward_ratio"] == 2.0


def test_gate_is_idempotent(stores):
    client, *_ = stores
    plan = create_plan(client)
    first = gate(stores, plan["id"])
    second = gate(stores, plan["id"])
    assert second["created"] is False
    assert second["order"]["id"] == first["order"]["id"]
    _, _, _, broker_store = stores
    assert len(broker_store.list_orders()) == 1


def test_gate_veto_blocks_the_order(stores):
    client, _, trade_plan_store, _ = stores
    plan = create_plan(client)
    # Tamper the stored plan so its levels now fail the plan rules
    # (TP 1.08600 is RR 1:0.5, below the 1:2 minimum).
    raw = dict(trade_plan_store.get(plan["id"]))
    raw["take_profit"] = 1.08600
    trade_plan_store.update(raw)
    with pytest.raises(ExecutionError) as excinfo:
        gate(stores, plan["id"])
    assert excinfo.value.status_code == 422
    assert "below the plan minimum" in excinfo.value.detail
    _, _, _, broker_store = stores
    assert broker_store.list_orders() == []


def test_gate_refuses_closed_plan(stores):
    client, *_ = stores
    plan = create_plan(client)
    # planned -> active -> closed, with no order ever placed.
    assert (
        client.post(
            f"/trade-plans/{plan['id']}/status", json={"status": "active"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/trade-plans/{plan['id']}/status",
            json={"status": "closed", "outcome_r": -1.0},
        ).status_code
        == 200
    )
    with pytest.raises(ExecutionError) as excinfo:
        gate(stores, plan["id"])
    assert excinfo.value.status_code == 409
    assert "closed" in excinfo.value.detail


def test_gate_unknown_plan_404(stores):
    with pytest.raises(ExecutionError) as excinfo:
        gate(stores, "no-such-plan")
    assert excinfo.value.status_code == 404


def test_gate_live_without_credentials_503(stores, monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    client, *_ = stores
    plan = create_plan(client)
    with pytest.raises(ExecutionError) as excinfo:
        gate(stores, plan["id"], broker="live", live_trading_confirmed=True)
    assert excinfo.value.status_code == 503
    _, _, _, broker_store = stores
    assert broker_store.list_orders() == []


def test_gate_live_with_credentials_but_disabled_403(stores, monkeypatch):
    monkeypatch.setenv("OANDA_API_KEY", "fake-practice-key")
    monkeypatch.setenv("OANDA_ACCOUNT_ID", "101-001-1234567-001")
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    client, *_ = stores
    plan = create_plan(client)
    with pytest.raises(ExecutionError) as excinfo:
        gate(stores, plan["id"], broker="live", live_trading_confirmed=True)
    assert excinfo.value.status_code == 403
    _, _, _, broker_store = stores
    assert broker_store.list_orders() == []


def test_gate_entry_equals_stop_loss_vetoed(stores):
    # Regression: entry == stop loss crashed the execution gate
    # with an uncaught ValueError (HTTP 500) instead of the
    # intended 422 veto. No order may be placed.
    client, _, trade_plan_store, _ = stores
    plan = create_plan(client)
    # Tamper the stored plan so entry == stop loss.
    raw = dict(trade_plan_store.get(plan["id"]))
    raw["stop_loss"] = 1.08500
    trade_plan_store.update(raw)
    with pytest.raises(ExecutionError) as excinfo:
        gate(stores, plan["id"])
    assert excinfo.value.status_code == 422
    assert "risk distance" in excinfo.value.detail
    _, _, _, broker_store = stores
    assert broker_store.list_orders() == []

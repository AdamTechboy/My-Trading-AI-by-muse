"""Tests for the read-only broker desk (Decision D2, 10 Dec 2026).

The co-pilot never places, modifies or cancels orders: there is no
execution gate and no order placement anywhere in the app. These
tests cover only what remains — the paper account summary, broker
status, read-only positions, the live (OANDA) read-only 503 without
credentials, and proof that the order routes are gone. The old
order-placement / fill / cancel / close tests were removed with D2.

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient

import main
from broker import BrokerNotConfiguredError, OandaBroker
from store import (
    BrokerStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)

# The verified worked example from the brief (RR 1:2):
#   EUR/USD BUY, entry 1.08500, SL 1.08300, TP 1.08900
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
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


def full_conditions():
    return [
        cond("liquidity_sweep", True, "swept the equal lows"),
        cond("market_structure_shift", True, "displacement broke the high"),
    ]


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores (strategy store falls back to
    the built-in default plan, active from the start)."""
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
        yield test_client
    main.app.dependency_overrides.clear()


def create_plan(client, **body):
    resp = client.post("/trade-plans", json={**BUY_MANUAL_PLAN, **body})
    assert resp.status_code == 201, resp.text
    return resp.json()["trade_plan"]


def test_account_summary_shows_paper_balances_only(client):
    account = client.get("/broker/account").json()
    assert account["broker"] == "paper"
    assert account["simulated"] is True
    assert "PAPER" in account["label"]
    assert account["balance"] == 10000.0
    assert account["currency"] == "USD"
    assert account["open_positions"] == 0


def test_paper_positions_empty_initially(client):
    # No order can ever be placed, so no paper position can exist.
    assert client.get("/broker/positions").json() == {"positions": []}
    assert (
        client.get("/broker/positions?open_only=true").json()
        == {"positions": []}
    )


def test_broker_status(client, monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    status = client.get("/broker/status").json()
    assert status["paper"]["available"] is True
    assert status["live"]["configured"] is False
    assert "live_trading_enabled" not in status
    assert "live_trading_enabled" not in status["live"]
    assert "Read-only" in status["warning"]
    assert "never places" in status["warning"]


def test_live_account_and_positions_503_without_credentials(
    client, monkeypatch
):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    assert client.get("/broker/account?broker=live").status_code == 503
    assert client.get("/broker/positions?broker=live").status_code == 503


def test_oanda_broker_from_env_needs_credentials(monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    with pytest.raises(BrokerNotConfiguredError):
        OandaBroker.from_env()
    assert OandaBroker.is_configured() is False


def test_order_routes_are_gone(client):
    # Decision D2: no order placement, modification or cancellation
    # endpoint exists any more — not even a refusal, the routes
    # themselves are gone.
    assert client.post("/broker/orders", json={}).status_code == 404
    assert client.get("/broker/orders").status_code == 404
    assert client.get("/broker/orders/nope").status_code == 404
    assert client.post("/broker/orders/nope/cancel").status_code == 404
    assert (
        client.post(
            "/broker/positions/nope/close", json={"exit_price": 1.089}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/broker/tick", json={"instrument": "EUR/USD", "price": 1.085}
        ).status_code
        == 404
    )


def _drive_to_confirmation(client, session_id):
    tick = {
        "price": 1.08500,
        "conditions": full_conditions(),
        "direction": "BUY",
        "entry": 1.08500,
        "stop_loss": 1.08300,
        "take_profit": 1.08900,
    }
    resp = client.post(f"/monitoring/sessions/{session_id}/tick", json=tick)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "CONFIRMATION", resp.text


def test_monitoring_confirm_places_no_order(client):
    # Confirming an entry never trades: no order is placed, and the
    # response carries no order at all — even with the old
    # ?place_order=true query, which is now ignored.
    plan = create_plan(client)
    session = client.post(
        "/monitoring/sessions", json={"trade_plan_id": plan["id"]}
    ).json()["session"]
    _drive_to_confirmation(client, session["id"])
    resp = client.post(
        f"/monitoring/sessions/{session['id']}/confirm-entry"
        "?place_order=true"
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "IN_TRADE"
    assert "order" not in body
    assert "order_placed" not in body

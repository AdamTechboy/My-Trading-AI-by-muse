"""Tests for Phase 7 broker integration (API + paper broker engine).

Paper trading is the default: market orders fill immediately at the
requested price (the documented simulation assumption), limit orders
fill only when a price tick crosses them, and every paper order and
position is labelled PAPER. Live (OANDA) orders are refused without
credentials (503) or without live trading explicitly enabled (403) —
never silently downgraded to paper. Closing a position writes exactly
one journal entry (source ``broker_close``) and closes the linked
trade plan.

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient

import main
from broker import (
    LiveTradingNotEnabledError,
    OandaBroker,
    PaperBroker,
    outcome_in_r,
)
from broker import BrokerNotConfiguredError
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

BUY_MANUAL_ORDER = dict(BUY_MANUAL_PLAN)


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


@pytest.fixture()
def broker_store(tmp_path):
    return BrokerStore(runtime_path=tmp_path / "broker.json")


def create_plan(client, **body):
    resp = client.post("/trade-plans", json={**BUY_MANUAL_PLAN, **body})
    assert resp.status_code == 201, resp.text
    return resp.json()["trade_plan"]


def place_order(client, **body):
    return client.post("/broker/orders", json=body)


def test_paper_market_order_fills_at_requested_price(client):
    plan = create_plan(client)
    resp = place_order(client, trade_plan_id=plan["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["created"] is True
    order = body["order"]
    assert order["broker"] == "paper"
    assert order["simulated"] is True
    assert "PAPER" in order["label"]
    assert order["status"] == "filled"
    assert order["filled_price"] == 1.085
    # Units come from the risk engine: $100 risk / (20 pips x $10) = 0.50.
    assert order["units_lots"] == 0.5
    assert order["trade_plan_id"] == plan["id"]
    # The filled order opened a paper position at the entry price.
    positions = client.get("/broker/positions").json()["positions"]
    assert len(positions) == 1
    assert positions[0]["status"] == "open"
    assert positions[0]["entry_price"] == 1.085
    assert positions[0]["order_id"] == order["id"]
    assert positions[0]["simulated"] is True
    # The filled order activated the trade plan.
    assert client.get(f"/trade-plans/{plan['id']}").json()["status"] == "active"


def test_paper_limit_order_fills_only_when_price_crosses(client):
    # BUY limit at 1.08500; the current price (1.08600) is above it,
    # so the limit has not been crossed yet.
    resp = place_order(
        client,
        **BUY_MANUAL_ORDER,
        entry_type="limit",
        current_price=1.08600,
    )
    assert resp.status_code == 201, resp.text
    order = resp.json()["order"]
    assert order["status"] == "pending"
    assert order["filled_price"] is None
    assert client.get("/broker/positions").json()["positions"] == []

    # A tick above the limit does not fill a BUY limit.
    ticked = client.post(
        "/broker/tick", json={"instrument": "EUR/USD", "price": 1.08600}
    )
    assert ticked.status_code == 200, ticked.text
    assert ticked.json()["filled"] == []
    assert client.get(f"/broker/orders/{order['id']}").json()["status"] == "pending"

    # A tick at/below the limit fills it — at the limit price.
    ticked = client.post(
        "/broker/tick", json={"instrument": "EUR/USD", "price": 1.08400}
    )
    assert ticked.status_code == 200, ticked.text
    assert len(ticked.json()["filled"]) == 1
    filled = client.get(f"/broker/orders/{order['id']}").json()
    assert filled["status"] == "filled"
    assert filled["filled_price"] == 1.085
    positions = client.get("/broker/positions").json()["positions"]
    assert len(positions) == 1
    assert positions[0]["entry_price"] == 1.085


def test_manual_order_veto_blocks_the_order(client):
    # RR 1:0.5 — below the default plan's 1:2 minimum.
    resp = place_order(
        client,
        direction="BUY",
        instrument="EUR/USD",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08600,
    )
    assert resp.status_code == 422, resp.text
    assert "below the plan minimum" in resp.json()["detail"]
    assert client.get("/broker/orders").json()["orders"] == []
    assert client.get("/broker/positions").json()["positions"] == []


def test_live_without_credentials_503(client, monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    plan = create_plan(client)
    resp = place_order(
        client,
        trade_plan_id=plan["id"],
        broker="live",
        live_trading_confirmed=True,
    )
    assert resp.status_code == 503, resp.text
    assert "not configured" in resp.json()["detail"]
    # Nothing was placed — and nothing was silently downgraded to paper.
    assert client.get("/broker/orders").json()["orders"] == []
    assert client.get("/broker/account?broker=live").status_code == 503
    assert client.get("/broker/positions?broker=live").status_code == 503


def test_live_with_credentials_but_disabled_403(client, monkeypatch):
    monkeypatch.setenv("OANDA_API_KEY", "fake-practice-key")
    monkeypatch.setenv("OANDA_ACCOUNT_ID", "101-001-1234567-001")
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    plan = create_plan(client)
    resp = place_order(
        client,
        trade_plan_id=plan["id"],
        broker="live",
        live_trading_confirmed=True,
    )
    assert resp.status_code == 403, resp.text
    assert "Live trading is not enabled" in resp.json()["detail"]
    # Still nothing placed, and no paper order either.
    assert client.get("/broker/orders").json()["orders"] == []
    # Live trading enabled but the order itself not confirmed: also refused.
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    resp = place_order(
        client,
        trade_plan_id=plan["id"],
        broker="live",
        live_trading_confirmed=False,
    )
    assert resp.status_code == 403, resp.text


def test_plan_executed_twice_returns_same_order(client):
    plan = create_plan(client)
    first = place_order(client, trade_plan_id=plan["id"])
    assert first.status_code == 201, first.text
    second = place_order(client, trade_plan_id=plan["id"])
    assert second.status_code == 200, second.text
    assert second.json()["created"] is False
    assert second.json()["order"]["id"] == first.json()["order"]["id"]
    assert len(client.get("/broker/orders").json()["orders"]) == 1
    assert len(client.get("/broker/positions").json()["positions"]) == 1


def test_position_close_journals_once_and_closes_plan(client):
    plan = create_plan(client)
    order = place_order(client, trade_plan_id=plan["id"]).json()["order"]
    position = client.get("/broker/positions").json()["positions"][0]
    assert position["order_id"] == order["id"]

    # Close at TP1 (1.08900): (1.089 - 1.085) / (1.085 - 1.083) = +2.0R.
    resp = client.post(
        f"/broker/positions/{position['id']}/close",
        json={"exit_price": 1.08900, "exit_reason": "take profit hit"},
    )
    assert resp.status_code == 200, resp.text
    closed = resp.json()
    assert closed["status"] == "closed"
    assert closed["outcome_r"] == 2.0
    assert closed["exit_price"] == 1.089
    assert closed["realised_amount"] == 200.0  # 2.0R x $100 risk

    # Exactly one journal entry, with the right outcome in R.
    entries = client.get("/journal").json()["entries"]
    assert len(entries) == 1
    assert entries[0]["source"] == "broker_close"
    assert entries[0]["outcome_r"] == 2.0
    assert entries[0]["trade_plan_id"] == plan["id"]

    # The linked trade plan closed with the same outcome.
    closed_plan = client.get(f"/trade-plans/{plan['id']}").json()
    assert closed_plan["status"] == "closed"
    assert closed_plan["outcome_r"] == 2.0

    # The paper account moved by the realised amount only.
    account = client.get("/broker/account").json()
    assert account["balance"] == 10200.0

    # Closing again is refused — and the journal is not duplicated.
    resp = client.post(
        f"/broker/positions/{position['id']}/close",
        json={"exit_price": 1.08900},
    )
    assert resp.status_code == 409, resp.text
    assert len(client.get("/journal").json()["entries"]) == 1


def test_cancel_pending_limit_order(client):
    resp = place_order(
        client,
        **BUY_MANUAL_ORDER,
        entry_type="limit",
        current_price=1.08600,
    )
    order = resp.json()["order"]
    assert order["status"] == "pending"
    cancelled = client.post(f"/broker/orders/{order['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    # Cancelling again is idempotent; a filled order cannot be cancelled.
    again = client.post(f"/broker/orders/{order['id']}/cancel")
    assert again.status_code == 200
    assert again.json()["status"] == "cancelled"
    filled = place_order(client, **BUY_MANUAL_ORDER).json()["order"]
    resp = client.post(f"/broker/orders/{filled['id']}/cancel")
    assert resp.status_code == 409, resp.text


def test_account_summary_shows_paper_balances_only(client):
    account = client.get("/broker/account").json()
    assert account["broker"] == "paper"
    assert account["simulated"] is True
    assert "PAPER" in account["label"]
    assert account["balance"] == 10000.0
    assert account["currency"] == "USD"
    assert account["open_positions"] == 0


def test_broker_status(client, monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    status = client.get("/broker/status").json()
    assert status["paper"]["available"] is True
    assert status["default_broker"] == "paper"
    assert status["live"]["configured"] is False
    assert status["live"]["live_trading_enabled"] is False
    assert "Paper trading is the default" in status["warning"]


def test_paper_broker_direct_limit_fill_and_outcome(broker_store):
    broker = PaperBroker(broker_store)
    order = broker.place_order(
        direction="BUY",
        instrument="EUR/USD",
        units_lots=0.5,
        entry_type="limit",
        entry_price=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
        risk_amount=100.0,
        risk_reward_ratio=2.0,
        current_price=1.08600,
    )
    assert order["status"] == "pending"
    assert broker.process_price("EUR/USD", 1.08600)["filled"] == []
    filled = broker.process_price("EUR/USD", 1.08500)["filled"]
    assert len(filled) == 1
    assert filled[0]["filled_price"] == 1.085
    position = broker.list_positions(open_only=True)[0]
    # Unrealised P&L in R tracks the tick: at entry it is 0.
    assert position["unrealised_pnl_r"] == 0.0
    broker.process_price("EUR/USD", 1.08700)
    assert broker.get_position(position["id"])["unrealised_pnl_r"] == 1.0
    # Outcome arithmetic: stop loss is exactly -1R, TP exactly +2R.
    assert outcome_in_r("BUY", 1.08500, 1.08300, 1.08300) == -1.0
    assert outcome_in_r("BUY", 1.08500, 1.08300, 1.08900) == 2.0
    assert outcome_in_r("SELL", 1.08500, 1.08700, 1.08100) == 2.0
    closed = broker.close_position(position["id"], exit_price=1.08300)
    assert closed["outcome_r"] == -1.0
    assert closed["realised_amount"] == -100.0
    assert broker.get_account()["balance"] == 9900.0


def test_oanda_broker_refuses_without_live_enabled(monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    with pytest.raises(BrokerNotConfiguredError):
        OandaBroker.from_env()
    broker = OandaBroker(api_key="fake-key", account_id="101-001-1")
    # Credentials present, live trading not enabled: refused before
    # any HTTP call is made.
    with pytest.raises(LiveTradingNotEnabledError):
        broker.place_order(
            direction="BUY",
            instrument="EUR/USD",
            units_lots=0.5,
            entry_price=1.08500,
            stop_loss=1.08300,
            take_profit=1.08900,
            live_trading_confirmed=True,
        )
    with pytest.raises(LiveTradingNotEnabledError):
        broker.live_trading_enabled = True
        broker.place_order(
            direction="BUY",
            instrument="EUR/USD",
            units_lots=0.5,
            entry_price=1.08500,
            stop_loss=1.08300,
            take_profit=1.08900,
            live_trading_confirmed=False,
        )


def test_oanda_units_are_signed_lots_times_100k(monkeypatch):
    # The v20 mapping itself (units = lots x 100,000, negative for
    # SELL) is checked without a network call by stubbing _request.
    broker = OandaBroker(api_key="fake-key", account_id="101-001-1")
    broker.live_trading_enabled = True
    seen: dict = {}

    def fake_request(method, path, payload=None):
        seen["method"] = method
        seen["path"] = path
        seen["payload"] = payload
        return {
            "orderCreateTransaction": {"id": "123"},
            "orderFillTransaction": {"price": "1.08500"},
        }

    broker._request = fake_request  # type: ignore[method-assign]
    order = broker.place_order(
        direction="SELL",
        instrument="EUR/USD",
        units_lots=0.5,
        entry_price=1.08500,
        stop_loss=1.08700,
        take_profit=1.08100,
        live_trading_confirmed=True,
    )
    assert seen["path"] == "/v3/accounts/101-001-1/orders"
    body = seen["payload"]["order"]
    assert body["instrument"] == "EUR_USD"
    assert body["units"] == "-50000"  # 0.5 lots, SELL = negative
    assert body["type"] == "MARKET"
    assert body["stopLossOnFill"]["price"] == "1.087"
    assert body["takeProfitOnFill"]["price"] == "1.081"
    assert order["status"] == "filled"
    assert order["filled_price"] == 1.085
    assert order["broker"] == "live"
    assert order["simulated"] is False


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


def test_monitoring_confirm_places_paper_order(client):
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
    assert body["order_placed"] is True
    order = body["order"]
    assert order["broker"] == "paper"
    assert order["status"] == "filled"
    assert order["trade_plan_id"] == plan["id"]
    assert order["units_lots"] == 0.5
    # Confirming alone (default) places no order.
    session2 = client.post(
        "/monitoring/sessions", json={"trade_plan_id": plan["id"]}
    ).json()["session"]
    _drive_to_confirmation(client, session2["id"])
    resp = client.post(f"/monitoring/sessions/{session2['id']}/confirm-entry")
    assert resp.status_code == 200, resp.text
    assert "order" not in resp.json()


def test_monitoring_confirm_place_order_without_plan_409(client):
    session = client.post("/monitoring/sessions", json={}).json()["session"]
    _drive_to_confirmation(client, session["id"])
    resp = client.post(
        f"/monitoring/sessions/{session['id']}/confirm-entry"
        "?place_order=true"
    )
    assert resp.status_code == 409, resp.text
    assert "no linked trade plan" in resp.json()["detail"]
    # The session was left untouched — still CONFIRMATION.
    assert (
        client.get(f"/monitoring/sessions/{session['id']}").json()["state"]
        == "CONFIRMATION"
    )


def test_unknown_order_and_position_404(client):
    assert client.get("/broker/orders/nope").status_code == 404
    assert client.post("/broker/orders/nope/cancel").status_code == 404
    assert (
        client.post(
            "/broker/positions/nope/close", json={"exit_price": 1.089}
        ).status_code
        == 404
    )

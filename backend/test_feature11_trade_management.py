"""Tests for Feature 11: trade management after entry.

"I took this trade" logs the trade the AI called (journal, open)
and flags it open in the session; "I closed it" takes the exit
price and stores the outcome in R — computed by the backend risk
engine, never by the frontend or the model. The app never places
trades: taking a trade means the trader took it in their broker.

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient

import main
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from test_analysis import PNG_1X1
from test_monitoring import (
    BUY_LEVELS,
    BUY_MANUAL_PLAN,
    cond,
    create_session,
    drive_to_confirmation,
    forming_conditions,
    full_conditions,
    tick,
)
from test_structured_analysis import BUY
from vision_mock import MockVisionProvider


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores and an ENTER_BUY mock provider."""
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
    provider = MockVisionProvider(BUY)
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


def took_trade(client, session_id):
    return client.post(f"/monitoring/sessions/{session_id}/took-trade")


def close_trade(client, session_id, exit_price):
    return client.post(
        f"/monitoring/sessions/{session_id}/close-trade",
        json={"exit_price": exit_price},
    )


def journal(client):
    resp = client.get("/journal")
    assert resp.status_code == 200, resp.text
    return resp.json()["entries"]


def drive_to_open_trade(client, session_id):
    """CONFIRMATION, then the trader takes it. Returns the response."""
    tick(
        client,
        session_id,
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session_id)
    resp = took_trade(client, session_id)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ----------------------------------------------------------------------
# "I took this trade"
# ----------------------------------------------------------------------


def test_took_trade_from_confirmation_logs_open_entry(client):
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session["id"])
    resp = took_trade(client, session["id"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # The session flags the trade open — this is the flag the live
    # monitor reads for the 8s fast cadence (screen-monitor
    # isFastCadence: IN_TRADE/MANAGING -> 8s).
    assert body["session"]["state"] == "IN_TRADE"
    assert body["session"]["trade"] is not None
    assert body["session"]["trades_today"] == 1
    assert body["already_taken"] is False
    # Exactly one open journal entry, from the validated levels.
    entries = journal(client)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["status"] == "open"
    assert entry["source"] == "user_took_trade"
    assert entry["direction"] == "BUY"
    assert entry["entry"] == 1.08500
    assert entry["stop_loss"] == 1.08300
    assert entry["take_profit"] == 1.08900
    assert entry["lots"] == 0.5
    assert entry["outcome_r"] is None
    assert entry["monitoring_session_id"] == session["id"]


def test_took_trade_activates_linked_trade_plan(client):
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
    resp = took_trade(client, session["id"])
    assert resp.status_code == 200, resp.text
    assert (
        client.get(f"/trade-plans/{plan_id}").json()["status"] == "active"
    )
    entries = journal(client)
    assert len(entries) == 1
    assert entries[0]["trade_plan_id"] == plan_id


def test_took_trade_is_idempotent_double_call(client):
    session = create_session(client)
    drive_to_open_trade(client, session["id"])
    # Second call (double-click): same entry, nothing changes.
    resp = took_trade(client, session["id"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["already_taken"] is True
    assert resp.json()["session"]["trades_today"] == 1
    assert len(journal(client)) == 1


def test_took_trade_from_in_trade_after_confirm(client):
    # Confirm in the app first, take it in the broker later.
    session = create_session(client)
    tick(
        client,
        session["id"],
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(client, session["id"])
    resp = client.post(
        f"/monitoring/sessions/{session['id']}/confirm-entry"
    )
    assert resp.status_code == 200, resp.text
    assert len(journal(client)) == 0  # confirming alone logs nothing
    resp = took_trade(client, session["id"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["session"]["trades_today"] == 1  # not counted twice
    assert len(journal(client)) == 1
    assert journal(client)[0]["status"] == "open"


def test_took_trade_without_entry_called_is_409(client):
    session = create_session(client)
    resp = took_trade(client, session["id"])
    assert resp.status_code == 409, resp.text
    assert len(journal(client)) == 0


def test_took_trade_on_stopped_session_is_409(client):
    session = create_session(client)
    drive_to_open_trade(client, session["id"])
    client.post(f"/monitoring/sessions/{session['id']}/stop")
    resp = took_trade(client, session["id"])
    assert resp.status_code == 409, resp.text


# ----------------------------------------------------------------------
# "I closed it" — outcome in R from the backend engine
# ----------------------------------------------------------------------


def _open_trade_with_plan(client):
    """A session with a linked plan, trade taken. Returns ids."""
    plan_id = client.post("/trade-plans", json=BUY_MANUAL_PLAN).json()[
        "trade_plan"
    ]["id"]
    session = create_session(client, trade_plan_id=plan_id)
    drive_to_open_trade(client, session["id"])
    return session, plan_id


def test_close_trade_win_stores_plus_2r(client):
    # Entry 1.08500, risk 20 pips; exit 1.08900 is +40 pips = +2.0R.
    session, plan_id = _open_trade_with_plan(client)
    resp = close_trade(client, session["id"], 1.08900)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["outcome_r"] == 2.0
    assert body["session"]["state"] == "EXITED"
    assert body["session"]["outcome_r"] == 2.0
    assert body["session"]["exit_reason"] == (
        "trader closed the trade at 1.089"
    )
    # One journal entry, closed in place with the same outcome.
    entries = journal(client)
    assert len(entries) == 1
    assert entries[0]["status"] == "closed"
    assert entries[0]["outcome_r"] == 2.0
    assert entries[0]["exit_price"] == 1.089
    assert entries[0]["source"] == "user_took_trade"
    # The linked plan closed with the same outcome.
    assert client.get(f"/trade-plans/{plan_id}").json()[
        "outcome_r"
    ] == 2.0
    assert (
        client.get(f"/trade-plans/{plan_id}").json()["status"] == "closed"
    )


def test_close_trade_loss_stores_minus_half_r(client):
    # Exit 1.08400 is 10 pips against the trade: -10/20 = -0.5R.
    session, _plan_id = _open_trade_with_plan(client)
    resp = close_trade(client, session["id"], 1.08400)
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome_r"] == -0.5
    assert journal(client)[0]["outcome_r"] == -0.5


def test_close_trade_breakeven_is_zero_r(client):
    session, _plan_id = _open_trade_with_plan(client)
    resp = close_trade(client, session["id"], 1.08500)
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome_r"] == 0.0
    assert journal(client)[0]["outcome_r"] == 0.0


def test_close_trade_at_stop_loss_is_minus_1r(client):
    session, _plan_id = _open_trade_with_plan(client)
    resp = close_trade(client, session["id"], 1.08300)
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome_r"] == -1.0
    assert journal(client)[0]["outcome_r"] == -1.0


def test_close_trade_without_open_trade_is_409(client):
    session = create_session(client)
    resp = close_trade(client, session["id"], 1.08900)
    assert resp.status_code == 409, resp.text
    assert len(journal(client)) == 0


def test_close_trade_twice_second_is_409(client):
    session, _plan_id = _open_trade_with_plan(client)
    resp = close_trade(client, session["id"], 1.08900)
    assert resp.status_code == 200, resp.text
    resp = close_trade(client, session["id"], 1.08900)
    assert resp.status_code == 409, resp.text
    assert len(journal(client)) == 1  # still exactly one entry


def test_close_trade_without_took_trade_writes_closed_entry(client):
    # Confirmed in the app, taken in the broker without logging it,
    # then closed: one closed entry, no open entry left behind.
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
    client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")
    resp = close_trade(client, session["id"], 1.08900)
    assert resp.status_code == 200, resp.text
    entries = journal(client)
    assert len(entries) == 1
    assert entries[0]["status"] == "closed"
    assert entries[0]["outcome_r"] == 2.0
    assert entries[0]["source"] == "user_closed_trade"


def test_close_trade_rejects_bad_exit_price(client):
    session, _plan_id = _open_trade_with_plan(client)
    resp = client.post(
        f"/monitoring/sessions/{session['id']}/close-trade",
        json={"exit_price": 0},
    )
    assert resp.status_code == 422, resp.text
    resp = client.post(
        f"/monitoring/sessions/{session['id']}/close-trade",
        json={},
    )
    assert resp.status_code == 422, resp.text
    # The trade is still open after the rejected closes.
    assert (
        client.get(f"/monitoring/sessions/{session['id']}").json()["state"]
        in ("IN_TRADE", "MANAGING")
    )


# ----------------------------------------------------------------------
# Loop exit after "I took this trade": one journal row, not two
# ----------------------------------------------------------------------


def test_loop_exit_after_took_trade_closes_the_same_entry(client):
    session, plan_id = _open_trade_with_plan(client)
    # Price hits the stop loss: the loop exits the trade itself.
    body = tick(client, session["id"], price=1.08300).json()
    assert body["state"] == "EXITED"
    assert body["outcome_r"] == -1.0
    entries = journal(client)
    assert len(entries) == 1
    assert entries[0]["status"] == "closed"
    assert entries[0]["outcome_r"] == -1.0
    assert entries[0]["source"] == "user_took_trade"
    assert (
        client.get(f"/trade-plans/{plan_id}").json()["status"] == "closed"
    )


# ----------------------------------------------------------------------
# Daily limits with an open trade: STOP TRADING, trade still managed
# ----------------------------------------------------------------------


def test_daily_limit_stop_trading_with_open_trade(client):
    # Default plan allows 3 trades/day; start at 2 so taking this
    # one reaches the limit.
    session = create_session(client, trades_today=2)
    body = drive_to_open_trade(client, session["id"])
    assert body["session"]["trades_today"] == 3
    # The model calls ENTER_BUY again — the guard overrides it.
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={"monitoring_session_id": session["id"]},
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["status"] == "STOP_TRADING", result
    assert any("daily limit" in r for r in result["reasons"])
    # The open trade is still managed: a tick holds, it is not
    # abandoned back to WATCHING.
    body = tick(client, session["id"], price=1.08500).json()
    assert body["state"] in ("IN_TRADE", "MANAGING")
    assert body["trade"] is not None
    assert body["instruction_log"][-1]["instruction"].startswith("Hold")

"""Tests for Feature 12: journal AI notes, performance by session,
and the Feature 11 flow counting in performance.

The contract under test:

* Every journal entry carries ``ai_notes`` — the AI's own words
  for the trade (its latest instruction, or the linked analysis's
  spoken instruction). Notes are never invented: an entry whose
  trade the AI never spoke about has empty notes.
* Every journal entry carries ``session`` — the trading session in
  effect when the trade was logged.
* The Feature 11 flow (took-trade -> close-trade) is a live trade:
  its outcome in R is computed by the backend risk engine from the
  exit price, and GET /performance counts it — before Feature 12
  it was journaled but invisible there.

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
from test_monitoring import (
    BUY_MANUAL_PLAN,
    create_session,
    drive_to_confirmation,
    forming_conditions,
    tick,
)


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores (auth bypassed by conftest)."""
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
    with TestClient(main.app) as test_client:
        yield test_client, analysis_store
    main.app.dependency_overrides.clear()


def _journal(test_client):
    resp = test_client.get("/journal")
    assert resp.status_code == 200, resp.text
    return resp.json()["entries"]


def _drive_to_open_trade(test_client, session_id):
    """Forming tick, then confirmation, then the trader takes it."""
    tick(
        test_client,
        session_id,
        price=1.0840,
        conditions=forming_conditions(),
        direction="BUY",
    )
    drive_to_confirmation(test_client, session_id)
    resp = test_client.post(
        f"/monitoring/sessions/{session_id}/took-trade"
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _open_trade(test_client):
    """A manual plan + session driven to a taken trade."""
    plan = test_client.post("/trade-plans", json=BUY_MANUAL_PLAN).json()[
        "trade_plan"
    ]
    session = create_session(test_client, trade_plan_id=plan["id"])
    _drive_to_open_trade(test_client, session["id"])
    return session["id"]


# ----------------------------------------------------------------------
# AI notes + session on the Feature 11 flow
# ----------------------------------------------------------------------


def test_took_trade_journal_entry_carries_ai_notes(client):
    test_client, _ = client
    session_id = _open_trade(test_client)
    entries = _journal(test_client)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["source"] == "user_took_trade"
    assert entry["status"] == "open"
    assert entry["entry"] == 1.08500
    assert entry["stop_loss"] == 1.08300
    assert entry["take_profit"] == 1.08900
    assert entry["lots"] is not None
    # The AI's own words: its latest instruction — taking the trade
    # confirms the entry first (CONFIRMATION -> IN_TRADE), so the
    # last line is the entry confirmation, prefixed with the state
    # that produced it.
    assert entry["ai_notes"]
    assert entry["ai_notes"].startswith("IN_TRADE:")
    assert "BUY" in entry["ai_notes"]
    # The session in effect when the trade was logged.
    assert entry["session"] in ("Asian", "London", "New York", "Off-hours")


def test_close_trade_keeps_ai_notes_and_counts_in_performance(client):
    test_client, _ = client
    session_id = _open_trade(test_client)
    notes_before = _journal(test_client)[0]["ai_notes"]
    # Exit 20 pips above entry 1.08500 on a 20-pip risk: +1.0R.
    resp = test_client.post(
        f"/monitoring/sessions/{session_id}/close-trade",
        json={"exit_price": 1.08700},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome_r"] == 1.0

    entries = _journal(test_client)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["status"] == "closed"
    assert entry["outcome_r"] == 1.0
    assert entry["exit_price"] == 1.08700
    # Closing in place keeps the notes from when the trade was
    # taken — they are only ever added, never overwritten.
    assert entry["ai_notes"] == notes_before

    perf = test_client.get("/performance").json()
    assert perf["total_trades"] == 1
    assert perf["wins"] == 1
    assert perf["losses"] == 0
    assert perf["win_rate"] == 1.0
    assert perf["total_r"] == 1.0
    assert perf["average_r"] == 1.0
    assert entry["session"] in perf["by_session"]
    assert perf["by_session"][entry["session"]]["trades"] == 1
    assert perf["by_session"][entry["session"]]["total_r"] == 1.0


def test_close_trade_loss_maths(client):
    test_client, _ = client
    session_id = _open_trade(test_client)
    # Exit 10 pips below entry on a 20-pip risk: -0.5R.
    resp = test_client.post(
        f"/monitoring/sessions/{session_id}/close-trade",
        json={"exit_price": 1.08400},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome_r"] == -0.5

    perf = test_client.get("/performance").json()
    assert perf["total_trades"] == 1
    assert perf["wins"] == 0
    assert perf["losses"] == 1
    assert perf["total_r"] == -0.5


# ----------------------------------------------------------------------
# AI notes from the linked analysis (trade-plan close)
# ----------------------------------------------------------------------


def test_trade_plan_close_carries_ai_notes_from_analysis(client):
    test_client, analysis_store = client
    strategies = test_client.get("/strategies").json()["plans"]
    active = next(s for s in strategies if s["active"])
    record = analysis_store.record(
        {
            "strategy_id": active["id"],
            "strategy_name": active["name"],
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "verdict": "BUY",
            "levels": {
                "entry": 1.08500,
                "stop_loss": 1.08300,
                "take_profit": 1.08900,
            },
            "spoken_instruction": (
                "Buy EUR/USD now at 1.08500, stop 1.08300, "
                "target 1.08900."
            ),
        }
    )
    plan = test_client.post(
        "/trade-plans", json={"analysis_id": record["id"]}
    ).json()["trade_plan"]
    assert test_client.post(
        f"/trade-plans/{plan['id']}/status", json={"status": "active"}
    ).status_code == 200
    resp = test_client.post(
        f"/trade-plans/{plan['id']}/status",
        json={"status": "closed", "outcome_r": 1.5},
    )
    assert resp.status_code == 200, resp.text

    entries = _journal(test_client)
    assert len(entries) == 1
    assert entries[0]["source"] == "trade_plan_close"
    assert entries[0]["ai_notes"] == (
        "AI: Buy EUR/USD now at 1.08500, stop 1.08300, "
        "target 1.08900."
    )
    assert entries[0]["session"] in (
        "Asian",
        "London",
        "New York",
        "Off-hours",
    )
    assert test_client.get("/performance").json()["total_trades"] == 1


def test_trade_plan_close_without_analysis_has_empty_notes(client):
    # No linked analysis, no instruction log: notes stay empty —
    # never invented.
    test_client, _ = client
    plan = test_client.post("/trade-plans", json=BUY_MANUAL_PLAN).json()[
        "trade_plan"
    ]
    assert test_client.post(
        f"/trade-plans/{plan['id']}/status", json={"status": "active"}
    ).status_code == 200
    assert test_client.post(
        f"/trade-plans/{plan['id']}/status",
        json={"status": "closed", "outcome_r": -1.0},
    ).status_code == 200
    entry = _journal(test_client)[0]
    assert entry["ai_notes"] == ""
    assert entry["session"] in ("Asian", "London", "New York", "Off-hours")

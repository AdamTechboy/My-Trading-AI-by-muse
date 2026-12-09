"""Tests for the Phase 1 strategy API and its enforcement in the risk
calculator.

The API is exercised through FastAPI's TestClient against a store
pointed at a temporary directory, so tests never touch the real seed
or runtime files.

Run with:  python3 -m pytest backend/ -v
"""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
from store import StrategyStore

SEED_PATH = Path(__file__).parent / "data" / "strategies.json"

# The verified worked example from the brief (RR 1:2):
#   EUR/USD BUY, entry 1.08500, SL 1.08300, TP 1.08900
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
WORKED_EXAMPLE = {
    "direction": "BUY",
    "entry": 1.08500,
    "stop_loss": 1.08300,
    "take_profit": 1.08900,
    "account_balance": 10_000,
    "risk_percent": 1.0,
}

VALID_PLAN = {
    "name": "SMC test plan",
    "trading_style": "Day trading",
    "market": "Forex",
    "timeframes": ["1H", "15M"],
    "strategy": "SMC",
    "entry_conditions": ["liquidity_sweep", "order_block_tap"],
    "excluded_conditions": ["high_impact_news"],
    "stop_loss_rule": "beyond_structure",
    "minimum_rr": 2.0,
    "max_account_risk_percent": 1.0,
    "max_trades_per_day": 2,
}


@pytest.fixture()
def client(tmp_path):
    """A TestClient whose store lives in a fresh temp directory."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    main.app.dependency_overrides[main.get_store] = lambda: store
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_list_seeded_default_plan(client):
    # No seed or runtime file exists in tmp: the store falls back to
    # the built-in default plan from the brief, and it is active.
    resp = client.get("/strategies")
    assert resp.status_code == 200
    plans = resp.json()["plans"]
    assert len(plans) == 1
    plan = plans[0]
    assert plan["id"] == "default"
    assert plan["active"] is True
    assert plan["trading_style"] == "Scalping"
    assert plan["market"] == "Forex"
    assert plan["timeframes"] == ["15M", "5M"]
    assert plan["minimum_rr"] == 2.0
    assert plan["max_account_risk_percent"] == 1.0
    assert plan["max_trades_per_day"] == 3


def test_seed_file_loads(client, tmp_path):
    # Copy the real committed seed into the store's seed path and
    # confirm a fresh store reads the default plan from it.
    shutil.copy(SEED_PATH, tmp_path / "seed.json")
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    assert store.get("default") is not None
    assert store.get("default").name == "Default plan"
    assert store.get_active().id == "default"


def test_create_and_get_strategy(client):
    resp = client.post("/strategies", json=VALID_PLAN)
    assert resp.status_code == 201
    created = resp.json()["plan"]
    assert created["id"]
    assert created["active"] is False  # new plans start inactive
    assert created["strategy"] == "SMC"

    resp = client.get(f"/strategies/{created['id']}")
    assert resp.status_code == 200
    assert resp.json()["name"] == "SMC test plan"

    resp = client.get("/strategies")
    assert len(resp.json()["plans"]) == 2  # default + new


def test_create_validation_rejects_bad_plan(client):
    # Minimum RR below 1:1 — a plan that demands less reward than risk.
    bad_rr = {**VALID_PLAN, "minimum_rr": 0.5}
    assert client.post("/strategies", json=bad_rr).status_code == 422

    # Risk above 100% of the account.
    bad_risk = {**VALID_PLAN, "max_account_risk_percent": 150}
    assert client.post("/strategies", json=bad_risk).status_code == 422

    # No entry conditions at all.
    bad_conditions = {**VALID_PLAN, "entry_conditions": []}
    assert client.post("/strategies", json=bad_conditions).status_code == 422

    # Unknown trading style / stop-loss rule.
    bad_style = {**VALID_PLAN, "trading_style": "Gambling"}
    assert client.post("/strategies", json=bad_style).status_code == 422
    bad_rule = {**VALID_PLAN, "stop_loss_rule": "wherever"}
    assert client.post("/strategies", json=bad_rule).status_code == 422


def test_update_strategy(client):
    created = client.post("/strategies", json=VALID_PLAN).json()["plan"]
    updated = {**VALID_PLAN, "name": "SMC updated", "minimum_rr": 3.0}
    resp = client.put(f"/strategies/{created['id']}", json=updated)
    assert resp.status_code == 200
    assert resp.json()["plan"]["name"] == "SMC updated"
    assert resp.json()["plan"]["minimum_rr"] == 3.0
    assert resp.json()["plan"]["id"] == created["id"]

    assert client.put("/strategies/nope", json=updated).status_code == 404


def test_delete_strategy(client):
    created = client.post("/strategies", json=VALID_PLAN).json()["plan"]
    resp = client.delete(f"/strategies/{created['id']}")
    assert resp.status_code == 204
    assert client.get(f"/strategies/{created['id']}").status_code == 404
    assert len(client.get("/strategies").json()["plans"]) == 1
    assert client.delete("/strategies/nope").status_code == 404


def test_activate_strategy(client):
    created = client.post("/strategies", json=VALID_PLAN).json()["plan"]

    # The default plan starts active.
    assert client.get("/strategies/active").json()["id"] == "default"

    resp = client.post(f"/strategies/{created['id']}/activate")
    assert resp.status_code == 200
    assert resp.json()["activated"] is True

    assert client.get("/strategies/active").json()["id"] == created["id"]
    plans = {p["id"]: p for p in client.get("/strategies").json()["plans"]}
    assert plans["default"]["active"] is False
    assert plans[created["id"]]["active"] is True

    assert client.post("/strategies/nope/activate").status_code == 404


def test_get_active_when_none(client):
    # Deleting the active (default) plan leaves no active plan.
    client.delete("/strategies/default")
    assert client.get("/strategies/active").status_code == 404


def test_risk_calculate_vetoed_by_strategy_min_rr(client):
    strict = {**VALID_PLAN, "minimum_rr": 3.0}
    plan = client.post("/strategies", json=strict).json()["plan"]
    client.post(f"/strategies/{plan['id']}/activate")

    # The worked example is RR 1:2 — below this plan's 1:3 minimum.
    resp = client.post(
        "/risk/calculate", json={**WORKED_EXAMPLE, "strategy_id": plan["id"]}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is False
    assert any("below the plan minimum" in v for v in body["vetoes"])
    assert body["strategy_enforced"]["id"] == plan["id"]
    assert body["strategy_enforced"]["minimum_rr"] == 3.0


def test_risk_calculate_approved_under_strategy(client):
    strict = {**VALID_PLAN, "minimum_rr": 3.0}
    plan = client.post("/strategies", json=strict).json()["plan"]
    client.post(f"/strategies/{plan['id']}/activate")

    # Same entry/SL, TP moved to 1.09100: 20 risk, 60 reward, RR 1:3.
    resp = client.post(
        "/risk/calculate",
        json={**WORKED_EXAMPLE, "take_profit": 1.09100, "strategy_id": plan["id"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is True
    assert body["vetoes"] == []
    assert body["risk_reward_ratio"] == 3.0
    assert body["strategy_enforced"]["name"] == "SMC test plan"


def test_risk_calculate_unknown_strategy(client):
    resp = client.post(
        "/risk/calculate", json={**WORKED_EXAMPLE, "strategy_id": "nope"}
    )
    assert resp.status_code == 404


def test_risk_calculate_without_strategy_uses_request_values(client):
    # No strategy_id: the request's own min_rr applies (default 2.0),
    # and the worked example is approved.
    resp = client.post("/risk/calculate", json=WORKED_EXAMPLE)
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is True
    assert body["risk_reward_ratio"] == 2.0
    assert body["strategy_enforced"] is None


def test_risk_calculate_vetoed_by_strategy_max_risk(client):
    tight = {**VALID_PLAN, "max_account_risk_percent": 0.5}
    plan = client.post("/strategies", json=tight).json()["plan"]
    # The request risks 1% — above this plan's 0.5% cap.
    resp = client.post(
        "/risk/calculate", json={**WORKED_EXAMPLE, "strategy_id": plan["id"]}
    )
    body = resp.json()
    assert body["approved"] is False
    assert any("exceeds the plan maximum" in v for v in body["vetoes"])


def test_store_persists_to_runtime_file(tmp_path):
    # A mutation writes the runtime file; a new store instance reading
    # the same paths sees the change.
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    assert store.get("default") is not None  # built-in fallback
    created = store.create(
        # Reuse the validated model directly.
        __import__("models").TradingPlanCreate(**VALID_PLAN)
    )
    assert (tmp_path / "runtime" / "strategies.json").exists()
    again = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    assert again.get(created.id) is not None
    assert again.get(created.id).name == "SMC test plan"
    assert json.loads(
        (tmp_path / "runtime" / "strategies.json").read_text(encoding="utf-8")
    )["active_id"] == "default"


def test_risk_calculate_entry_equals_stop_loss_vetoed(client):
    # Regression: entry == stop loss crashed the endpoint with an
    # uncaught ValueError (HTTP 500). It must answer 200 with the
    # setup vetoed, like every other engine veto.
    resp = client.post(
        "/risk/calculate", json={**WORKED_EXAMPLE, "stop_loss": 1.08500}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved"] is False
    assert body["risk_pips"] == 0
    assert body["risk_reward_ratio"] == 0.0
    assert body["position_size_lots"] == 0.0
    assert any("risk distance" in v for v in body["vetoes"])

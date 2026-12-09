"""Tests for Feature 5: the saved-plans editor (Trade Plans page).

The saved plan is the whole product's source of truth: the Strategy
tab edits it, and Analyse + Monitoring read the ACTIVE plan only.
These tests cover:

* the full plan fields (name, strategies multi-select, ordered
  timeframes, min R:R, risk % per trade, max trades per day, max
  daily loss in R, sessions, instruments, free-text entry rules,
  notes, active flag) — create/read/update/delete and validation;
* one-active enforcement (backend, not just UI): activating a plan
  deactivates all others; activating an unknown plan is a 404;
  deleting the active plan leaves no active plan;
* backward compatibility: plans stored before the Feature 5 fields
  existed load with sensible defaults, never a crash;
* the active plan driving analysis and monitoring: a new analysis
  (no strategy_id) and a new monitoring session (no strategy_id)
  use the active plan, and switching the active plan changes what
  the next call uses.

Run with:  python3 -m pytest backend/ -v
"""

import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
from models import TradingPlan
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from vision_mock import MockVisionProvider

# A real 1x1 transparent PNG (valid bytes, tiny).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

VALID_PLAN = {
    "name": "SMC test plan",
    "trading_style": "Day trading",
    "market": "Forex",
    "timeframes": ["1H", "15M"],
    "strategy": "SMC",
    "strategies": ["smc"],
    "entry_rules": "Only trade after a liquidity sweep and a market structure shift.",
    "entry_conditions": ["liquidity_sweep", "market_structure_shift"],
    "excluded_conditions": ["high_impact_news"],
    "stop_loss_rule": "beyond_structure",
    "minimum_rr": 2.0,
    "max_account_risk_percent": 1.0,
    "max_trades_per_day": 2,
    "max_daily_loss_r": 2.0,
    "sessions": ["London", "New York"],
    "instruments": ["EUR/USD", "GBP/USD"],
    "notes": "Do not chase. Do not revenge-trade after a loss.",
}

# The mock model's answer: the verified worked example (RR 1:2).
BUY_READING = {
    "status": "ENTER_BUY",
    "symbol": "EUR/USD",
    "direction": "BUY",
    "timeframe": "15M",
    "timeframe_bias": [],
    "narrative": "Bullish structure after a liquidity sweep of the lows.",
    "waiting_for": [],
    "checklist": [
        {
            "rule": "liquidity_sweep",
            "passed": True,
            "evidence": "Price swept the equal lows at 1.0830 and closed back above.",
        },
        {
            "rule": "market_structure_shift",
            "passed": True,
            "evidence": "Displacement up broke the last lower high at 1.0845.",
        },
    ],
    "levels_to_draw": [
        {"label": "Entry", "price": 1.085, "kind": "entry"},
        {"label": "Stop loss", "price": 1.083, "kind": "stop_loss"},
        {"label": "Take profit", "price": 1.089, "kind": "take_profit"},
    ],
    "fib_anchors": [
        {
            "from": 1.0830,
            "to": 1.0890,
            "note": "Swing from the sweep low to the displacement high.",
        }
    ],
    "trade": {
        "entry": 1.085,
        "stop_loss": 1.083,
        "take_profits": [1.089],
        "invalidation": 1.083,
    },
    "management": "Partial at TP1, move stop to breakeven.",
    "spoken_instruction": "Buy now at 1.085, stop 1.083, target 1.089.",
    "confidence": 82,
    "next_check_seconds": 60,
    "warnings": [],
}


@pytest.fixture()
def env(tmp_path):
    """TestClient + temp stores for every record the plan touches."""
    runtime = tmp_path / "runtime"
    stores = {
        "strategies": StrategyStore(
            seed_path=tmp_path / "seed.json",
            runtime_path=runtime / "strategies.json",
        ),
        "analyses": AnalysisStore(runtime_path=runtime / "analyses.json"),
        "notifications": NotificationStore(
            runtime_path=runtime / "notifications.json"
        ),
        "journal": JournalStore(runtime_path=runtime / "journal.json"),
        "trade_plans": TradePlanStore(
            runtime_path=runtime / "trade_plans.json"
        ),
        "sessions": MonitoringSessionStore(
            runtime_path=runtime / "sessions.json"
        ),
    }
    provider = MockVisionProvider(BUY_READING)
    main.app.dependency_overrides[main.get_store] = (
        lambda: stores["strategies"]
    )
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: stores["analyses"]
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: stores["notifications"]
    )
    main.app.dependency_overrides[main.get_journal_store] = (
        lambda: stores["journal"]
    )
    main.app.dependency_overrides[main.get_trade_plan_store] = (
        lambda: stores["trade_plans"]
    )
    main.app.dependency_overrides[main.get_monitoring_store] = (
        lambda: stores["sessions"]
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    with TestClient(main.app) as test_client:
        yield {"client": test_client, "provider": provider, **stores}
    main.app.dependency_overrides.clear()


def post_chart(env, **data):
    return env["client"].post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data=data,
    )


def create_plan(env, **overrides):
    payload = {**VALID_PLAN, **overrides}
    resp = env["client"].post("/strategies", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["plan"]


# ----------------------------------------------------------------------
# Full-field CRUD
# ----------------------------------------------------------------------


def test_create_plan_with_all_new_fields(env):
    plan = create_plan(env)
    assert plan["strategies"] == ["smc"]
    assert (
        plan["entry_rules"]
        == "Only trade after a liquidity sweep and a market structure shift."
    )
    assert plan["max_daily_loss_r"] == 2.0
    assert plan["sessions"] == ["London", "New York"]
    assert plan["instruments"] == ["EUR/USD", "GBP/USD"]
    assert plan["notes"] == "Do not chase. Do not revenge-trade after a loss."
    assert plan["active"] is False  # new plans start inactive


def test_create_plan_defaults_new_fields(env):
    # A payload without the Feature 4/5 fields gets sensible
    # defaults — the editor may omit them, the API must not 422.
    payload = {
        k: v
        for k, v in VALID_PLAN.items()
        if k
        not in (
            "strategies",
            "entry_rules",
            "max_daily_loss_r",
            "sessions",
            "instruments",
            "notes",
        )
    }
    resp = env["client"].post("/strategies", json=payload)
    assert resp.status_code == 201, resp.text
    plan = resp.json()["plan"]
    assert plan["strategies"] == []
    assert plan["entry_rules"] == ""
    assert plan["max_daily_loss_r"] == 2.0
    assert plan["sessions"] == ["London", "New York"]
    assert plan["instruments"] == ["EUR/USD"]
    assert plan["notes"] == ""


def test_update_plan_new_fields(env):
    plan = create_plan(env)
    updated = {
        **VALID_PLAN,
        "sessions": ["Asian"],
        "instruments": ["XAU/USD"],
        "notes": "Updated note.",
        "strategies": ["ict", "fibonacci"],
        "entry_rules": "Wait for the OTE retracement.",
        "max_daily_loss_r": 1.5,
    }
    resp = env["client"].put(f"/strategies/{plan['id']}", json=updated)
    assert resp.status_code == 200, resp.text
    saved = resp.json()["plan"]
    assert saved["id"] == plan["id"]
    assert saved["sessions"] == ["Asian"]
    assert saved["instruments"] == ["XAU/USD"]
    assert saved["notes"] == "Updated note."
    assert saved["strategies"] == ["ict", "fibonacci"]
    assert saved["entry_rules"] == "Wait for the OTE retracement."
    assert saved["max_daily_loss_r"] == 1.5


def test_validation_rejects_bad_new_fields(env):
    cases = [
        {**VALID_PLAN, "sessions": []},
        {**VALID_PLAN, "sessions": ["London", "  "]},
        {**VALID_PLAN, "sessions": ["x" * 51]},
        {**VALID_PLAN, "instruments": []},
        {**VALID_PLAN, "instruments": [""]},
        {**VALID_PLAN, "notes": "x" * 2001},
        {**VALID_PLAN, "strategies": ["not_a_strategy"]},
        {**VALID_PLAN, "max_daily_loss_r": 0},
        {**VALID_PLAN, "max_daily_loss_r": -1},
        {**VALID_PLAN, "minimum_rr": 0.5},
        {**VALID_PLAN, "max_account_risk_percent": 0},
        {**VALID_PLAN, "max_account_risk_percent": 101},
        {**VALID_PLAN, "max_trades_per_day": 0},
        {**VALID_PLAN, "timeframes": []},
    ]
    for bad in cases:
        resp = env["client"].post("/strategies", json=bad)
        assert resp.status_code == 422, bad


def test_legacy_plan_loads_with_defaults(tmp_path):
    # A plan stored before Feature 4/5 has none of the new fields.
    # It must load with defaults — never crash, never be skipped.
    legacy = {
        "active_id": "legacy",
        "plans": [
            {
                "id": "legacy",
                "name": "Legacy plan",
                "trading_style": "Scalping",
                "market": "Forex",
                "timeframes": ["15M", "5M"],
                "strategy": "Market structure + liquidity + order blocks",
                "entry_conditions": ["liquidity_sweep"],
                "excluded_conditions": [],
                "stop_loss_rule": "beyond_invalidation_point",
                "minimum_rr": 2.0,
                "max_account_risk_percent": 1.0,
                "max_trades_per_day": 3,
            }
        ],
    }
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps(legacy), encoding="utf-8")
    store = StrategyStore(
        seed_path=seed_path,
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    plan = store.get("legacy")
    assert plan is not None
    assert plan.strategies == []
    assert plan.entry_rules == ""
    assert plan.max_daily_loss_r == 2.0
    assert plan.sessions == ["London", "New York"]
    assert plan.instruments == ["EUR/USD"]
    assert plan.notes == ""
    assert store.get_active().id == "legacy"

    # And the Pydantic model itself fills the defaults.
    bare = TradingPlan(id="bare", **{k: v for k, v in legacy["plans"][0].items() if k != "id"})
    assert bare.sessions == ["London", "New York"]
    assert bare.instruments == ["EUR/USD"]


# ----------------------------------------------------------------------
# One-active enforcement
# ----------------------------------------------------------------------


def test_one_active_enforcement(env):
    a = create_plan(env, name="Plan A")
    b = create_plan(env, name="Plan B")

    # The built-in default plan starts active.
    assert env["client"].get("/strategies/active").json()["id"] == "default"

    env["client"].post(f"/strategies/{a['id']}/activate")
    plans = {p["id"]: p for p in env["client"].get("/strategies").json()["plans"]}
    assert plans["default"]["active"] is False
    assert plans[a["id"]]["active"] is True
    assert plans[b["id"]]["active"] is False
    assert env["client"].get("/strategies/active").json()["id"] == a["id"]

    env["client"].post(f"/strategies/{b['id']}/activate")
    plans = {p["id"]: p for p in env["client"].get("/strategies").json()["plans"]}
    assert plans[a["id"]]["active"] is False
    assert plans[b["id"]]["active"] is True
    assert plans["default"]["active"] is False


def test_activate_unknown_plan_404(env):
    assert env["client"].post("/strategies/nope/activate").status_code == 404


def test_delete_active_plan_leaves_no_active(env):
    plan = create_plan(env)
    env["client"].post(f"/strategies/{plan['id']}/activate")
    assert env["client"].get("/strategies/active").json()["id"] == plan["id"]
    assert env["client"].delete(f"/strategies/{plan['id']}").status_code == 204
    assert env["client"].get("/strategies/active").status_code == 404
    remaining = env["client"].get("/strategies").json()["plans"]
    assert all(p["active"] is False for p in remaining)


def test_update_preserves_active_flag(env):
    plan = create_plan(env)
    env["client"].post(f"/strategies/{plan['id']}/activate")
    resp = env["client"].put(
        f"/strategies/{plan['id']}", json={**VALID_PLAN, "name": "Renamed"}
    )
    assert resp.status_code == 200
    assert resp.json()["plan"]["active"] is True
    assert resp.json()["plan"]["name"] == "Renamed"


# ----------------------------------------------------------------------
# The active plan drives analysis and monitoring
# ----------------------------------------------------------------------


def test_analysis_uses_active_plan(env):
    # A strict plan (min RR 1:3) is active: the worked-example RR 1:2
    # setup the mock proposes must be downgraded to WAIT by the
    # guard — proving the ACTIVE plan's rules were enforced.
    strict = create_plan(
        env,
        name="Strict plan",
        minimum_rr=3.0,
        strategies=["ict"],
        entry_rules="No sweep, no trade.",
    )
    env["client"].post(f"/strategies/{strict['id']}/activate")
    resp = post_chart(env, account_balance="10000", risk_percent="1")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["strategy_enforced"]["id"] == strict["id"]
    assert body["strategy_enforced"]["name"] == "Strict plan"
    assert body["status"] == "WAIT"
    # The prompt was built from the active plan, not the default:
    # its entry-rules text and its 1:3 minimum are in the prompt.
    prompt = env["provider"].last_prompt
    assert "No sweep, no trade." in prompt
    assert "Minimum risk-to-reward: 1:3.0" in prompt


def test_analysis_follows_active_plan_switch(env):
    # Same chart, same mock answer. With the lenient plan active the
    # RR 1:2 setup is an ENTER; switch to the strict plan and the
    # identical setup becomes a WAIT.
    lenient = create_plan(env, name="Lenient plan", minimum_rr=1.0)
    strict = create_plan(env, name="Strict plan", minimum_rr=3.0)

    env["client"].post(f"/strategies/{lenient['id']}/activate")
    resp = post_chart(env, account_balance="10000", risk_percent="1")
    assert resp.status_code == 200, resp.text
    assert resp.json()["strategy_enforced"]["id"] == lenient["id"]
    assert resp.json()["status"] == "ENTER_BUY"

    env["client"].post(f"/strategies/{strict['id']}/activate")
    resp = post_chart(env, account_balance="10000", risk_percent="1")
    assert resp.status_code == 200, resp.text
    assert resp.json()["strategy_enforced"]["id"] == strict["id"]
    assert resp.json()["status"] == "WAIT"


def test_monitoring_session_defaults_to_active_plan(env):
    a = create_plan(env, name="Plan A")
    b = create_plan(env, name="Plan B")
    env["client"].post(f"/strategies/{a['id']}/activate")

    resp = env["client"].post("/monitoring/sessions", json={})
    assert resp.status_code == 201, resp.text
    session = resp.json()["session"]
    assert session["strategy_id"] == a["id"]
    assert session["strategy_name"] == "Plan A"

    # Switch the active plan: the NEXT session follows it; the old
    # session keeps the plan it was created with.
    env["client"].post(f"/strategies/{b['id']}/activate")
    resp = env["client"].post("/monitoring/sessions", json={})
    assert resp.status_code == 201, resp.text
    assert resp.json()["session"]["strategy_id"] == b["id"]
    assert resp.json()["session"]["strategy_name"] == "Plan B"
    assert session["strategy_id"] == a["id"]


def test_monitoring_session_explicit_plan_still_respected(env):
    # The API keeps its explicit strategy_id parameter (used by
    # trade-plan flows and the risk calculator); the Monitoring PAGE
    # no longer sends one, so new sessions always use the active
    # plan. This test pins the API behaviour, not the page.
    plan = create_plan(env, name="Explicit plan")
    resp = env["client"].post(
        "/monitoring/sessions", json={"strategy_id": plan["id"]}
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["session"]["strategy_id"] == plan["id"]

    resp = env["client"].post(
        "/monitoring/sessions", json={"strategy_id": "nope"}
    )
    assert resp.status_code == 404


def test_monitoring_session_no_active_plan_404(env):
    env["client"].delete("/strategies/default")
    assert env["client"].get("/strategies/active").status_code == 404
    resp = env["client"].post("/monitoring/sessions", json={})
    assert resp.status_code == 404


def test_seed_file_loads_new_fields(tmp_path):
    # The committed seed carries the Feature 5 fields on the
    # default plan.
    seed_path = Path(__file__).parent / "data" / "strategies.json"
    store = StrategyStore(
        seed_path=seed_path,
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    plan = store.get("default")
    assert plan is not None
    assert plan.sessions == ["London", "New York"]
    assert plan.instruments == ["EUR/USD"]
    assert plan.notes == ""
    assert plan.strategies == ["ict", "smc"]
    assert plan.max_daily_loss_r == 2.0

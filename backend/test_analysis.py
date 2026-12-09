"""Tests for the Phase 2 chart screenshot analysis endpoint.

The vision provider is a mock injected through FastAPI's dependency
override, so the full flow is testable without an API key: mock read
-> per-rule checklist -> deterministic engine verdict.

Run with:  python3 -m pytest backend/ -v
"""

import base64

import pytest
from fastapi.testclient import TestClient

import main
from store import AnalysisStore, NotificationStore, StrategyStore
from vision_mock import MockVisionProvider

# A real 1x1 transparent PNG (valid bytes, tiny).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# The verified worked example from the brief (RR 1:2):
#   EUR/USD BUY, entry 1.08500, SL 1.08300, TP 1.08900
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
# Feature 3: the mock now returns the structured tool-call answer
# (status, trade proposal, spoken instruction, next check).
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
        {
            "label": "Order block at the sweep low",
            "price": 1.0830,
            "kind": "order_block",
        },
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
        "entry": 1.08500,
        "stop_loss": 1.08300,
        "take_profits": [1.08900],
        "invalidation": 1.08280,
    },
    "management": "Partial at TP1, then move the stop loss to breakeven.",
    "spoken_instruction": (
        "Buy EUR/USD now at 1.08500, stop 1.08300, target 1.08900."
    ),
    "confidence": 78,
    "next_check_seconds": 60,
    "warnings": [],
}

SELL_READING = {
    **BUY_READING,
    "status": "ENTER_SELL",
    "direction": "SELL",
    "narrative": "Bearish structure after a liquidity sweep of the highs.",
    "checklist": [
        {
            "rule": "liquidity_sweep",
            "passed": True,
            "evidence": "Price swept the equal highs at 1.0870 and closed back below.",
        },
        {
            "rule": "market_structure_shift",
            "passed": True,
            "evidence": "Displacement down broke the last higher low at 1.0855.",
        },
    ],
    "trade": {
        "entry": 1.08500,
        "stop_loss": 1.08700,
        "take_profits": [1.08100],
        "invalidation": 1.08720,
    },
    "spoken_instruction": (
        "Sell EUR/USD now at 1.08500, stop 1.08700, target 1.08100."
    ),
}

INCOMPLETE_READING = {
    **BUY_READING,
    "status": "WAIT",
    "direction": "NONE",
    "waiting_for": [
        "market structure shift — price has not broken the last lower high"
    ],
    "checklist": [
        {
            "rule": "liquidity_sweep",
            "passed": True,
            "evidence": "Price swept the equal lows at 1.0830 and closed back above.",
        },
        {
            "rule": "market_structure_shift",
            "passed": False,
            "evidence": "No shift yet — price has not broken the last lower high.",
        },
    ],
    "trade": None,
    "spoken_instruction": (
        "Wait — the sweep happened but the structure shift has not."
    ),
    "confidence": 55,
    "next_check_seconds": 30,
}

LOW_RR_READING = {
    **BUY_READING,
    "trade": {
        "entry": 1.08500,
        "stop_loss": 1.08300,
        # 20 risk, 10 reward — RR 1:0.5, below the 1:2 minimum
        "take_profits": [1.08600],
        "invalidation": 1.08280,
    },
    "spoken_instruction": "Buy EUR/USD now at 1.08500, stop 1.08300, target 1.08600.",
}

NO_LEVELS_READING = {
    **BUY_READING,
    "trade": None,
    "spoken_instruction": (
        "Wait — the direction is clear but the levels cannot be read."
    ),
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
    notification_store = NotificationStore(
        runtime_path=tmp_path / "runtime" / "notifications.json"
    )
    provider = MockVisionProvider(BUY_READING)
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: analysis_store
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


def set_provider(reading=None, *, raise_parse_error=False):
    """Swap the mock provider for the next request in this test."""
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: MockVisionProvider(
            reading, raise_parse_error=raise_parse_error
        )
    )


def post_chart(client, *, filename="chart.png", content=b"", mime="image/png", **data):
    return client.post(
        "/analysis/screenshot",
        files={"file": (filename, content, mime)},
        data=data,
    )


def test_buy_setup_approved(client):
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ENTER_BUY"
    assert body["verdict"] == "BUY"
    assert body["direction"] == "BUY"
    assert body["instrument"] == "EUR/USD"
    assert body["timeframe"] == "15M"
    assert body["spoken_instruction"].startswith("Buy EUR/USD now")
    assert body["next_check_seconds"] == 60
    assert body["confidence"] == 78
    assert body["levels"] == {
        "entry": 1.085,
        "stop_loss": 1.083,
        "take_profit": 1.089,
    }
    # Engine numbers: the worked example, computed by the engine.
    assert body["risk"]["risk_pips"] == 20.0
    assert body["risk"]["reward_pips"] == 40.0
    assert body["risk"]["risk_reward_ratio"] == 2.0
    assert body["risk"]["risk_amount"] == 100.0
    assert body["risk"]["position_size_lots"] == 0.5
    assert body["vetoes"] == []
    assert body["strategy_enforced"]["name"] == "Default plan"
    assert body["strategy_enforced"]["minimum_rr"] == 2.0
    assert len(body["checklist"]) == 2
    assert all(item["passed"] for item in body["checklist"])


def test_prompt_built_from_active_plan(client):
    # Install one mock instance so the test can inspect the prompt it
    # actually received.
    mock = MockVisionProvider(BUY_READING)
    main.app.dependency_overrides[main.get_vision_provider_dep] = lambda: mock
    post_chart(client, content=PNG_1X1)
    assert mock.last_prompt is not None
    assert "Market structure + liquidity + order blocks" in mock.last_prompt
    assert "liquidity_sweep" in mock.last_prompt
    assert "market_structure_shift" in mock.last_prompt
    assert "1:2.0" in mock.last_prompt
    assert mock.last_mime_type == "image/png"
    assert mock.last_image_size == len(PNG_1X1)


def test_sell_setup_approved(client):
    set_provider(SELL_READING)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ENTER_SELL"
    assert body["verdict"] == "SELL"
    assert body["levels"]["stop_loss"] == 1.087
    assert body["risk"]["risk_reward_ratio"] == 2.0
    assert body["risk"]["position_size_lots"] == 0.5


def test_incomplete_setup_is_no_trade(client):
    set_provider(INCOMPLETE_READING)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["direction"] == "NONE"
    # A vetoed setup is never presented with levels.
    assert body["levels"] is None
    assert body["risk"] is None
    assert any(
        "market_structure_shift" in reason for reason in body["reasons"]
    )


def test_engine_veto_overrides_model(client):
    # The model likes the setup, but RR 1:0.5 is below the plan's 1:2.
    set_provider(LOW_RR_READING)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200
    body = resp.json()
    # The engine veto downgrades the ENTER call to WAIT.
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert any("below the plan minimum" in v for v in body["vetoes"])


def test_missing_levels_is_no_trade(client):
    set_provider(NO_LEVELS_READING)
    resp = post_chart(client, content=PNG_1X1)
    body = resp.json()
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert any("complete" in reason for reason in body["reasons"])


def test_no_api_key_returns_503(client, monkeypatch):
    # Drop the mock override so the real dependency runs, with no key.
    del main.app.dependency_overrides[main.get_vision_provider_dep]
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 503
    assert "not configured" in resp.json()["detail"]


def test_non_image_upload_422(client):
    resp = post_chart(
        client, filename="notes.txt", content=b"hello", mime="text/plain"
    )
    assert resp.status_code == 422
    assert "PNG or JPEG" in resp.json()["detail"]


def test_oversized_upload_422(client):
    resp = post_chart(client, content=b"\x00" * (10 * 1024 * 1024 + 1))
    assert resp.status_code == 422
    assert "too large" in resp.json()["detail"]


def test_malformed_model_json_502(client):
    set_provider(raise_parse_error=True)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 502
    assert "could not be read" in resp.json()["detail"]


def test_unknown_strategy_404(client):
    resp = post_chart(client, content=PNG_1X1, strategy_id="nope")
    assert resp.status_code == 404


def test_no_active_plan_404(client):
    client.delete("/strategies/default")
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 404


def test_named_strategy_enforced(client):
    strict = {
        "name": "Strict ICT",
        "trading_style": "Day trading",
        "market": "Forex",
        "timeframes": ["1H", "15M"],
        "strategy": "ICT",
        "entry_conditions": ["liquidity_sweep", "market_structure_shift"],
        "excluded_conditions": [],
        "stop_loss_rule": "beyond_invalidation_point",
        "minimum_rr": 3.0,
        "max_account_risk_percent": 1.0,
        "max_trades_per_day": 2,
    }
    plan = client.post("/strategies", json=strict).json()["plan"]
    # The 1:2 worked example must be vetoed under this plan's 1:3 minimum.
    resp = post_chart(client, content=PNG_1X1, strategy_id=plan["id"])
    body = resp.json()
    assert body["verdict"] == "NO TRADE"
    assert body["strategy_enforced"]["name"] == "Strict ICT"
    assert body["strategy_enforced"]["minimum_rr"] == 3.0


def test_analyses_are_listed(client):
    assert client.get("/analyses").json()["analyses"] == []
    post_chart(client, content=PNG_1X1, strategy_id="default")
    set_provider(INCOMPLETE_READING)
    post_chart(client, content=PNG_1X1)
    listed = client.get("/analyses").json()["analyses"]
    assert len(listed) == 2
    # Newest first.
    assert listed[0]["verdict"] == "NO TRADE"
    assert listed[1]["verdict"] == "BUY"
    # Metadata only — no image bytes anywhere in the record.
    for entry in listed:
        assert entry["filename"] == "chart.png"
        assert entry["size_bytes"] == len(PNG_1X1)
        assert "image_bytes" not in entry
        assert "image" not in entry


EQUAL_SL_READING = {
    **BUY_READING,
    # The model proposes entry == stop loss: no risk distance.
    "trade": {**BUY_READING["trade"], "stop_loss": 1.08500},
}


def test_model_proposing_entry_equals_stop_loss_is_no_trade(client):
    # Regression: a model-proposed entry == stop loss crashed the
    # endpoint with an uncaught ValueError (HTTP 500). The engine
    # veto must win and the verdict must be NO TRADE.
    set_provider(EQUAL_SL_READING)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert body["risk"] is None
    assert any("risk distance" in v for v in body["vetoes"])

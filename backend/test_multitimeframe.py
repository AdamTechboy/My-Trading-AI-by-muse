"""Tests for Feature 2: multi-timeframe top-down analysis.

One call sends the live frame plus one captured snapshot per other
timeframe in the plan, each labelled with its timeframe and age.
The backend sorts the frames into the plan's timeframe order
(highest first), tells the model to read top-down with the higher
timeframe winning conflicts, and returns the model's per-timeframe
bias alongside the usual verdict (checklist + deterministic engine).

The single-image endpoint is untouched by this feature except for
one additive field (``timeframe_bias``); its existing tests still
cover it, and one test here pins the backward-compatible shape.

Run with:  python3 -m pytest backend/ -v
"""

import base64

import pytest
from fastapi.testclient import TestClient

import main
from analysis import (
    MultiTimeframeFrame,
    StructuredAnalysis,
    build_multitimeframe_prompt,
    frame_label,
)
from models import DEFAULT_PLAN
from store import AnalysisStore, NotificationStore, StrategyStore
from vision_mock import MockVisionProvider

# A real 1x1 transparent PNG (valid bytes, tiny).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# The verified worked example from the brief (RR 1:2):
#   EUR/USD BUY, entry 1.08500, SL 1.08300, TP 1.08900
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
# Feature 3: the mock now returns the structured tool-call answer.
MULTI_BUY_READING = {
    "status": "ENTER_BUY",
    "symbol": "EUR/USD",
    "direction": "BUY",
    "timeframe": "15M",
    "timeframe_bias": [
        {
            "timeframe": "D1",
            "bias": "bullish",
            "reason": "Higher highs above the dealing range.",
        },
        {
            "timeframe": "H4",
            "bias": "bullish",
            "reason": "Displacement up through the last lower high.",
        },
        {
            "timeframe": "15M",
            "bias": "bullish",
            "reason": "Sweep of the lows, then market structure shift.",
        },
    ],
    "narrative": (
        "Bullish top-down: D1 and H4 bullish, 15M swept the lows "
        "then shifted."
    ),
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
    "fib_anchors": [],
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
    "confidence": 82,
    "next_check_seconds": 60,
    "warnings": [],
}

# The model obeying the HTF-wins prompt: the daily chart is bearish,
# so even though the 15M looks like a buy, the answer is WAIT.
# Feature 3: the backend guard now enforces this too, so the same
# fixture also covers an ENTER_BUY the model sent anyway (see the
# guard tests in test_structured_analysis.py).
CONFLICTING_READING = {
    **MULTI_BUY_READING,
    "status": "WAIT",
    "direction": "NONE",
    "timeframe_bias": [
        {
            "timeframe": "D1",
            "bias": "bearish",
            "reason": "Lower highs, premium, no sweep of the highs yet.",
        },
        {
            "timeframe": "H4",
            "bias": "bearish",
            "reason": "Structure still bearish below the last lower high.",
        },
        {
            "timeframe": "15M",
            "bias": "bullish",
            "reason": "Small sweep of the lows, but against the daily bias.",
        },
    ],
    "narrative": (
        "The 15M sweep is against the daily bias, so there is no trade."
    ),
    "waiting_for": ["daily bias to turn, or a sweep of the daily highs"],
    "trade": None,
    "spoken_instruction": (
        "Wait — the 15-minute sweep is against the daily bias."
    ),
    "confidence": 61,
    "next_check_seconds": 120,
}

# A plan with three timeframes, for the multi-frame tests.
WIDE_PLAN = {
    "name": "Top-down ICT",
    "trading_style": "Day trading",
    "market": "Forex",
    "timeframes": ["D1", "H4", "15M"],
    "strategy": "ICT",
    "entry_conditions": ["liquidity_sweep", "market_structure_shift"],
    "excluded_conditions": [],
    "stop_loss_rule": "beyond_invalidation_point",
    "minimum_rr": 2.0,
    "max_account_risk_percent": 1.0,
    "max_trades_per_day": 2,
}


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores and a multi-frame BUY mock."""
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
    provider = MockVisionProvider(MULTI_BUY_READING)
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


def make_wide_plan(client) -> str:
    return client.post("/strategies", json=WIDE_PLAN).json()["plan"]["id"]


def post_multi(
    client,
    *,
    timeframes=("D1", "H4", "15M"),
    ages=("120", "45", "0"),
    live_timeframe="15M",
    strategy_id=None,
):
    files = [
        ("files", (f"{tf.lower()}.png", PNG_1X1, "image/png"))
        for tf in timeframes
    ]
    data = {
        "timeframes": list(timeframes),
        "age_seconds": list(ages),
        "live_timeframe": live_timeframe,
    }
    if strategy_id is not None:
        data["strategy_id"] = strategy_id
    return client.post("/analysis/multi-timeframe", files=files, data=data)


# ----------------------------------------------------------------------
# Prompt + labels (pure logic)
# ----------------------------------------------------------------------


def test_frame_label_live_and_snapshot():
    assert frame_label(
        MultiTimeframeFrame(timeframe="15M", age_seconds=0, live=True)
    ) == "15M — live frame"
    assert frame_label(
        MultiTimeframeFrame(timeframe="D1", age_seconds=45, live=False)
    ) == "D1 — captured 45s ago"
    # A stale snapshot's age is stated, never hidden.
    assert frame_label(
        MultiTimeframeFrame(timeframe="H4", age_seconds=3600, live=False)
    ) == "H4 — captured 3600s ago"
    # Negative ages cannot happen (the endpoint rejects them); the
    # label clamps defensively.
    assert frame_label(
        MultiTimeframeFrame(timeframe="H1", age_seconds=-5, live=False)
    ) == "H1 — captured 0s ago"


def test_multitimeframe_prompt_is_htf_first_and_htf_wins():
    frames = [
        MultiTimeframeFrame(timeframe="D1", age_seconds=120),
        MultiTimeframeFrame(timeframe="H4", age_seconds=45),
        MultiTimeframeFrame(
            timeframe="15M", age_seconds=0, live=True
        ),
    ]
    prompt = build_multitimeframe_prompt(DEFAULT_PLAN, frames)
    # The frames are listed in the order to read them, with ages.
    assert "D1 — captured 120s ago" in prompt
    assert "H4 — captured 45s ago" in prompt
    assert "15M — live frame" in prompt
    assert prompt.index("D1 — captured") < prompt.index("H4 — captured")
    assert prompt.index("H4 — captured") < prompt.index("15M — live")
    # The HTF-first / HTF-wins rule is explicit, not implied.
    assert "highest timeframe first" in prompt
    assert "higher timeframe wins conflicts" in prompt
    assert "against the higher-timeframe bias is NO TRADE" in prompt
    # A stale snapshot must be flagged, not trusted silently.
    assert "old enough that the structure may have changed" in prompt
    # One bias entry per timeframe, and levels come from the live frame.
    assert '"timeframe_bias"' in prompt
    assert "read from the LIVE frame" in prompt
    # Still the plan's rules, not generic signals.
    assert "liquidity_sweep" in prompt
    assert "1:2.0" in prompt


def test_reading_parses_timeframe_bias_and_defaults_empty():
    reading = StructuredAnalysis.model_validate(MULTI_BUY_READING)
    assert len(reading.timeframe_bias) == 3
    assert reading.timeframe_bias[0].timeframe == "D1"
    assert reading.timeframe_bias[0].bias == "bullish"
    assert reading.timeframe_bias[2].reason.startswith("Sweep")
    # A single-image reading has no bias field: it defaults to empty.
    single = {k: v for k, v in MULTI_BUY_READING.items() if k != "timeframe_bias"}
    assert StructuredAnalysis.model_validate(single).timeframe_bias == []


# ----------------------------------------------------------------------
# Multi-timeframe endpoint
# ----------------------------------------------------------------------


def test_multi_timeframe_buy_approved(client):
    plan_id = make_wide_plan(client)
    resp = post_multi(client, strategy_id=plan_id)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ENTER_BUY"
    assert body["verdict"] == "BUY"
    assert body["direction"] == "BUY"
    assert body["instrument"] == "EUR/USD"
    # The entry timeframe is the live frame, not the highest one.
    assert body["timeframe"] == "15M"
    # Engine numbers: the worked example, computed by the engine.
    assert body["levels"] == {
        "entry": 1.085,
        "stop_loss": 1.083,
        "take_profit": 1.089,
    }
    assert body["risk"]["risk_reward_ratio"] == 2.0
    assert body["risk"]["position_size_lots"] == 0.5
    # What was sent is echoed back, in plan order, with ages.
    assert body["frames"] == [
        {"timeframe": "D1", "age_seconds": 120.0, "live": False},
        {"timeframe": "H4", "age_seconds": 45.0, "live": False},
        {"timeframe": "15M", "age_seconds": 0.0, "live": True},
    ]
    # Per-timeframe bias comes back, in plan order.
    assert [b["timeframe"] for b in body["timeframe_bias"]] == [
        "D1",
        "H4",
        "15M",
    ]
    assert all(b["bias"] == "bullish" for b in body["timeframe_bias"])
    assert body["strategy_enforced"]["name"] == "Top-down ICT"


def test_frames_sorted_to_plan_order_when_sent_reversed(client):
    plan_id = make_wide_plan(client)
    mock = MockVisionProvider(MULTI_BUY_READING)
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: mock
    )
    # Sent lowest-first; the model must still receive highest-first.
    resp = post_multi(
        client,
        timeframes=("15M", "H4", "D1"),
        ages=("0", "45", "120"),
        strategy_id=plan_id,
    )
    assert resp.status_code == 200
    assert [b["timeframe"] for b in resp.json()["timeframe_bias"]] == [
        "D1",
        "H4",
        "15M",
    ]
    # The provider received the images in plan order, with labels.
    assert [label for _, _, label in mock.last_images] == [
        "D1 — captured 120s ago",
        "H4 — captured 45s ago",
        "15M — live frame",
    ]
    assert mock.last_prompt is not None
    assert mock.last_prompt.index("D1 — captured") < mock.last_prompt.index(
        "15M — live"
    )


def test_htf_conflict_returns_no_trade_with_bias(client):
    # The model obeyed the HTF-wins prompt: daily bearish, so the
    # 15M sweep is not a trade. The bias is returned verbatim.
    set_provider(CONFLICTING_READING)
    plan_id = make_wide_plan(client)
    resp = post_multi(client, strategy_id=plan_id)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["direction"] == "NONE"
    assert body["levels"] is None
    assert body["risk"] is None
    assert body["timeframe_bias"][0] == {
        "timeframe": "D1",
        "bias": "bearish",
        "reason": "Lower highs, premium, no sweep of the highs yet.",
    }
    assert body["timeframe_bias"][2]["bias"] == "bullish"


def test_htf_conflict_is_now_enforced_by_the_guard(client):
    # Feature 3 flips the Feature 2 boundary: the per-timeframe
    # bias is now ENFORCED by the backend guard, not just reported.
    # The model returns ENTER_BUY with a bearish daily bias — the
    # guard downgrades it to WAIT and the verdict is NO TRADE.
    conflicting_buy = {
        **MULTI_BUY_READING,
        "timeframe_bias": [
            {
                "timeframe": "D1",
                "bias": "bearish",
                "reason": "Lower highs.",
            },
            {"timeframe": "H4", "bias": "bullish", "reason": "Shift up."},
            {
                "timeframe": "15M",
                "bias": "bullish",
                "reason": "Sweep then shift.",
            },
        ],
    }
    set_provider(conflicting_buy)
    plan_id = make_wide_plan(client)
    resp = post_multi(client, strategy_id=plan_id)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert body["timeframe_bias"][0]["bias"] == "bearish"
    assert any(
        "higher timeframe" in reason for reason in body["reasons"]
    )


def test_engine_veto_still_wins_on_multi_timeframe(client):
    low_rr = {
        **MULTI_BUY_READING,
        "trade": {
            **MULTI_BUY_READING["trade"],
            # 20 risk, 10 reward — RR 1:0.5
            "take_profits": [1.08600],
        },
    }
    set_provider(low_rr)
    plan_id = make_wide_plan(client)
    resp = post_multi(client, strategy_id=plan_id)
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert any("below the plan minimum" in v for v in body["vetoes"])
    # The bias still comes back — a veto does not hide the read.
    assert len(body["timeframe_bias"]) == 3


def test_multi_timeframe_uses_default_plan_timeframes(client):
    # The default plan lists ["15M", "5M"]: two frames, live 15M.
    resp = post_multi(
        client, timeframes=("15M", "5M"), ages=("0", "30")
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["frames"] == [
        {"timeframe": "15M", "age_seconds": 0.0, "live": True},
        {"timeframe": "5M", "age_seconds": 30.0, "live": False},
    ]


def test_multi_timeframe_record_is_listed(client):
    plan_id = make_wide_plan(client)
    post_multi(client, strategy_id=plan_id)
    listed = client.get("/analyses").json()["analyses"]
    assert len(listed) == 1
    entry = listed[0]
    assert entry["verdict"] == "BUY"
    assert entry["timeframe"] == "15M"
    assert entry["frames"][0]["timeframe"] == "D1"
    assert len(entry["timeframe_bias"]) == 3
    # Metadata only — no image bytes anywhere in the record.
    assert "image_bytes" not in entry
    assert "image" not in entry


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------


def test_mismatched_counts_422(client):
    files = [
        ("files", ("d1.png", PNG_1X1, "image/png")),
        ("files", ("h4.png", PNG_1X1, "image/png")),
    ]
    resp = client.post(
        "/analysis/multi-timeframe",
        files=files,
        data={
            "timeframes": ["D1"],  # 2 files, 1 timeframe
            "age_seconds": ["120", "45"],
            "live_timeframe": "H4",
        },
    )
    assert resp.status_code == 422


def test_unknown_timeframe_422(client):
    plan_id = make_wide_plan(client)
    resp = post_multi(
        client,
        timeframes=("D1", "1W"),
        ages=("120", "0"),
        live_timeframe="D1",
        strategy_id=plan_id,
    )
    assert resp.status_code == 422
    assert "1W" in resp.json()["detail"]


def test_live_timeframe_not_in_plan_422(client):
    plan_id = make_wide_plan(client)
    resp = post_multi(
        client,
        timeframes=("D1", "H4"),
        ages=("120", "45"),
        live_timeframe="1M",
        strategy_id=plan_id,
    )
    assert resp.status_code == 422


def test_duplicate_timeframe_422(client):
    plan_id = make_wide_plan(client)
    resp = post_multi(
        client,
        timeframes=("H4", "H4"),
        ages=("45", "0"),
        live_timeframe="H4",
        strategy_id=plan_id,
    )
    assert resp.status_code == 422


def test_negative_age_422(client):
    plan_id = make_wide_plan(client)
    resp = post_multi(
        client,
        timeframes=("D1", "H4"),
        ages=("-5", "0"),
        live_timeframe="H4",
        strategy_id=plan_id,
    )
    assert resp.status_code == 422


def test_non_image_upload_422(client):
    files = [("files", ("notes.txt", b"hello", "text/plain"))]
    resp = client.post(
        "/analysis/multi-timeframe",
        files=files,
        data={
            "timeframes": ["D1"],
            "age_seconds": ["0"],
            "live_timeframe": "D1",
        },
    )
    assert resp.status_code == 422
    assert "PNG or JPEG" in resp.json()["detail"]


def test_no_provider_503(client, monkeypatch):
    del main.app.dependency_overrides[main.get_vision_provider_dep]
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    plan_id = make_wide_plan(client)
    resp = post_multi(client, strategy_id=plan_id)
    assert resp.status_code == 503
    assert "not configured" in resp.json()["detail"]


def test_malformed_model_json_502(client):
    set_provider(raise_parse_error=True)
    plan_id = make_wide_plan(client)
    resp = post_multi(client, strategy_id=plan_id)
    assert resp.status_code == 502


def test_unknown_strategy_404(client):
    resp = post_multi(client, strategy_id="nope")
    assert resp.status_code == 404


# ----------------------------------------------------------------------
# Single-image backward compatibility
# ----------------------------------------------------------------------


def test_single_image_still_works_and_reports_empty_bias(client):
    # The single-image schema never asks for per-timeframe bias, so
    # a single-image reading carries none — the field is present
    # and empty, and nothing else about the response changed.
    single_reading = {
        k: v for k, v in MULTI_BUY_READING.items() if k != "timeframe_bias"
    }
    set_provider(single_reading)
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"] == "BUY"
    assert body["levels"]["entry"] == 1.085
    # Additive only: the bias list is present and empty.
    assert body["timeframe_bias"] == []
    assert "frames" not in body

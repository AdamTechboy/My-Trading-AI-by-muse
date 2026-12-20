"""Phase R4 tests: data-first analysis.

Deterministic facts outrank the vision reading: each material
conflict case downgrades ENTER/GET_READY to WAIT with both
readings in the response; agreement flows normally; screenshot-only
mode carries the banner flag and the stricter checklist. Fixtures
and mocked vision only — no live provider, no fabricated data.
"""

import copy

import pytest
from fastapi.testclient import TestClient

import main
from analysis import (
    build_vision_prompt,
    finalise_structured,
    parse_structured_analysis,
)
from data_first import build_fact_layer, validate_against_facts
from models import DEFAULT_PLAN
from store import AnalysisStore, NotificationStore, StrategyStore
from structure import analyse_structure
from test_analysis import BUY_READING, PNG_1X1
from test_structure import S1
from vision_mock import MockVisionProvider

# Plan whose only entry condition the S1 series truly confirms
# (BOS measured; S1 has no measured sweep).
PLAN = DEFAULT_PLAN.model_copy(
    update={"entry_conditions": ["market_structure_shift"]}
)


def structure(**overrides):
    result = analyse_structure(S1, symbol="EUR/USD", timeframe="15M")
    result.update(overrides)
    return result


def answer(**overrides):
    """ENTER_BUY agreeing with S1 facts (price 1.0910, bullish)."""
    reading = {
        "status": "ENTER_BUY",
        "symbol": "EUR/USD",
        "direction": "BUY",
        "timeframe": "15M",
        "timeframe_bias": [],
        "narrative": "Bullish BOS measured; entry at the open FVG.",
        "waiting_for": [],
        "checklist": [{
            "rule": "market_structure_shift",
            "passed": True,
            "evidence": "BOS up through 1.0905 measured.",
        }],
        "levels_to_draw": [
            {"label": "FVG", "price": 1.0902, "kind": "fair_value_gap"},
            {"label": "OB", "price": 1.0880, "kind": "order_block"},
        ],
        "fib_anchors": [],
        "trade": {
            "entry": 1.0908,
            "stop_loss": 1.0888,
            "take_profits": [1.0948],
            "invalidation": 1.0885,
        },
        "management": "",
        "spoken_instruction": "Buy EUR/USD now at 1.09080.",
        "confidence": 80,
        "next_check_seconds": 30,
        "warnings": [],
        "fact_disagreements": [],
    }
    reading.update(overrides)
    return parse_structured_analysis(reading)


def finalise(structured, **kwargs):
    kwargs.setdefault("structure_result", structure())
    kwargs.setdefault("structure_source", "oanda")
    kwargs.setdefault("reference_time", "2026-12-09T11:50:00Z")
    return finalise_structured(structured, PLAN, **kwargs)


def codes(final):
    return {c["code"] for c in final["data_first"]["conflicts"]}


# ------------------------------------------------------------------
# Agreement + fact layer
# ------------------------------------------------------------------


def test_agreement_enters_with_fact_summary():
    final = finalise(answer())
    assert final["status"] == "ENTER_BUY"
    assert final["verdict"] == "BUY"
    assert final["levels"] is not None
    data_first = final["data_first"]
    assert data_first["mode"] == "data_backed"
    assert data_first["banner"] is None
    assert data_first["conflicts"] == []
    assert data_first["facts"]["source"] == "oanda"
    assert data_first["facts"]["candle_count"] == 12
    assert data_first["facts"]["freshness"] == "fresh"
    assert data_first["engine_reading"]["bias"] == "bullish"
    assert data_first["ai_reading"]["direction"] == "BUY"
    assert data_first["order_of_truth"][0] == "candles_structure_facts"


def test_fact_layer_screenshot_only_shape():
    facts = build_fact_layer(None, source=None)
    assert facts["mode"] == "screenshot_only"
    assert facts["reliability"] == "lower"
    assert facts["banner"] == "Screenshot-only — lower reliability"
    assert facts["candle_count"] == 0


def test_prompt_states_ground_truth_and_screenshot_only():
    backed = build_vision_prompt(PLAN, structure_text="MEASURED")
    assert "MEASURED FACTS ARE GROUND TRUTH" in backed
    assert "fact_disagreements" in backed
    assert "SCREENSHOT-ONLY MODE" not in backed
    bare = build_vision_prompt(PLAN)
    assert "SCREENSHOT-ONLY MODE" in bare


# ------------------------------------------------------------------
# Conflict catalogue: each material case => WAIT + both readings
# ------------------------------------------------------------------


def test_direction_against_measured_bias_waits():
    final = finalise(answer(), structure_result=structure(bias="bearish"))
    assert final["status"] == "WAIT"
    assert final["verdict"] == "NO TRADE"
    assert final["levels"] is None
    assert "direction_vs_bias" in codes(final)
    assert final["data_first"]["engine_reading"]["bias"] == "bearish"
    assert final["data_first"]["ai_reading"]["direction"] == "BUY"
    assert any("data-first conflict" in r for r in final["reasons"])


@pytest.mark.parametrize(
    "claim,evidence,empty",
    [
        ("sweep", "Liquidity sweep of the lows happened.",
         {}),  # S1 measures no sweep
        ("fvg", "Fair value gap entry zone is open.",
         {"fair_value_gaps": []}),
        ("order_block", "Order block demand below price.",
         {"order_blocks": []}),
        ("bos", "BOS up confirmed the trend.",
         {"bos_choch": []}),
        ("choch", "CHoCH flipped structure bullish.",
         {"bos_choch": []}),
    ],
)
def test_claimed_structure_not_measured_waits(claim, evidence, empty):
    structured = answer(
        narrative=evidence,
        checklist=[{
            "rule": "market_structure_shift",
            "passed": True,
            "evidence": evidence,
        }],
        levels_to_draw=[],
    )
    final = finalise(structured, structure_result=structure(**empty))
    assert final["status"] == "WAIT", claim
    assert f"claimed_{claim}_not_measured" in codes(final)


def test_drawn_zone_far_from_measured_zone_waits():
    structured = answer(levels_to_draw=[
        {"label": "OB", "price": 1.0950, "kind": "order_block"},
    ])
    final = finalise(structured)
    assert final["status"] == "WAIT"
    assert "claimed_order_block_level_not_measured" in codes(final)


def test_entry_far_from_current_price_waits():
    structured = answer(trade={
        "entry": 1.0850, "stop_loss": 1.0830,
        "take_profits": [1.0890], "invalidation": 1.0828,
    })
    final = finalise(structured)
    assert final["status"] == "WAIT"
    assert "entry_far_from_price" in codes(final)


def test_level_far_outside_candle_range_waits():
    structured = answer(trade={
        "entry": 1.0908, "stop_loss": 1.0888,
        "take_profits": [1.1200], "invalidation": 1.0885,
    })
    final = finalise(structured)
    assert final["status"] == "WAIT"
    assert "level_outside_candle_range" in codes(final)


def test_unreadable_levels_wait():
    structured = answer(trade={
        "entry": 1.0908, "stop_loss": None,
        "take_profits": [], "invalidation": None,
    })
    final = finalise(structured)
    assert final["status"] == "WAIT"
    assert "unreadable_level" in codes(final)


def test_stale_candles_against_screenshot_wait():
    final = finalise(
        answer(), reference_time="2026-12-09T14:00:00Z"
    )
    assert final["status"] == "WAIT"
    assert "stale_candles" in codes(final)
    assert final["data_first"]["facts"]["freshness"] == "stale"


def test_symbol_and_timeframe_mismatch_wait():
    final = finalise(answer(symbol="GBP/USD", timeframe="1H"))
    assert final["status"] == "WAIT"
    assert {"symbol_mismatch", "timeframe_mismatch"} <= codes(final)


def test_model_reported_disagreement_waits():
    final = finalise(answer(
        fact_disagreements=["chart shows a sweep the facts do not"],
    ))
    assert final["status"] == "WAIT"
    assert "model_reported_disagreement" in codes(final)


def test_get_ready_conflict_downgrades_to_wait():
    structured = answer(
        status="GET_READY", direction="NONE", trade=None,
        waiting_for=["retest of the FVG"],
    )
    final = finalise(
        structured, structure_result=structure(bias="bearish")
    )
    # Direction is NONE for GET_READY, so bias alone cannot
    # conflict; the claimed BOS against no measured break can.
    structured2 = answer(
        status="GET_READY", direction="NONE", trade=None,
        waiting_for=["retest"],
    )
    final2 = finalise(
        structured2, structure_result=structure(bos_choch=[])
    )
    assert final2["status"] == "WAIT"
    assert "claimed_bos_not_measured" in codes(final2)
    assert final["data_first"]["mode"] == "data_backed"


def test_management_conflict_warns_but_never_abandons_trade():
    structured = answer(
        status="HOLD", direction="BUY",
        management="Hold the open trade.",
    )
    final = finalise(
        structured,
        structure_result=structure(bias="bearish"),
        open_trade={"direction": "BUY", "entry": 1.0908},
    )
    assert final["status"] == "HOLD"
    assert "direction_vs_bias" in codes(final)
    assert any("data-first warning" in r for r in final["reasons"])


def test_non_blocking_notes_do_not_wait():
    # S1 price is in premium and swing bias is neutral: notes only.
    final = finalise(answer())
    assert final["status"] == "ENTER_BUY"
    note_codes = {n["code"] for n in final["data_first"]["notes"]}
    assert "premium_buy" in note_codes


def test_guards_still_final_veto_over_conflict():
    final = finalise(
        answer(),
        structure_result=structure(bias="bearish"),
        kill_switch_reason="kill switch is ON",
    )
    assert final["status"] == "STOP_TRADING"
    assert final["verdict"] == "NO TRADE"


def test_validate_directly_reports_both_readings():
    facts = build_fact_layer(
        structure(bias="bearish"), source="mt5_bridge",
        reference_time="2026-12-09T11:50:00Z",
    )
    result = validate_against_facts(answer(), facts)
    assert result["conflicts"]
    assert result["engine_reading"]["source"] == "mt5_bridge"
    assert result["ai_reading"]["entry"] == 1.0908


# ------------------------------------------------------------------
# Screenshot-only mode
# ------------------------------------------------------------------


def screenshot_answer(**overrides):
    reading = copy.deepcopy(BUY_READING)
    reading.update(overrides)
    return parse_structured_analysis(reading)


def test_screenshot_only_banner_and_stricter_pass_enters():
    final = finalise_structured(screenshot_answer(), DEFAULT_PLAN)
    assert final["status"] == "ENTER_BUY"
    data_first = final["data_first"]
    assert data_first["mode"] == "screenshot_only"
    assert data_first["reliability"] == "lower"
    assert data_first["banner"] == "Screenshot-only — lower reliability"
    assert data_first["screenshot_checklist"]["passed"] is True


def test_screenshot_only_missing_evidence_waits():
    reading = copy.deepcopy(BUY_READING)
    reading["checklist"][0]["evidence"] = ""
    final = finalise_structured(
        parse_structured_analysis(reading), DEFAULT_PLAN
    )
    assert final["status"] == "WAIT"
    assert final["levels"] is None
    missing = final["data_first"]["screenshot_checklist"]["missing"]
    assert any("liquidity_sweep" in item for item in missing)
    assert any("screenshot-only" in r for r in final["reasons"])


def test_screenshot_only_warning_downgrades_to_get_ready():
    final = finalise_structured(
        screenshot_answer(warnings=["axis labels partly unreadable"]),
        DEFAULT_PLAN,
    )
    assert final["status"] == "GET_READY"
    assert final["verdict"] == "NO TRADE"
    assert final["data_first"]["banner"] is not None


def test_screenshot_only_missing_invalidation_waits():
    reading = copy.deepcopy(BUY_READING)
    reading["trade"]["invalidation"] = None
    final = finalise_structured(
        parse_structured_analysis(reading), DEFAULT_PLAN
    )
    assert final["status"] == "WAIT"


# ------------------------------------------------------------------
# Entry points: HTTP screenshot + worker carry the same rules
# ------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: AnalysisStore(
            runtime_path=tmp_path / "runtime" / "analyses.json"
        )
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: NotificationStore(
            runtime_path=tmp_path / "runtime" / "notifications.json"
        )
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: MockVisionProvider(BUY_READING)
    )
    main.app.dependency_overrides[main.get_oanda_feed_dep] = lambda: None
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_http_screenshot_only_response_carries_banner(client):
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_first"]["mode"] == "screenshot_only"
    assert body["data_first"]["banner"] == (
        "Screenshot-only — lower reliability"
    )
    assert body["scorecard_call_id"]  # capture intact on ENTER


def test_worker_analysis_applies_conflict_rules():
    from session_worker import SessionWorker
    from test_session_worker import FakeFeed, make_deps, make_session

    # S1 facts are bullish with no measured sweep; BUY_READING
    # claims a sweep, so the worker verdict must WAIT.
    provider = MockVisionProvider(copy.deepcopy(BUY_READING))
    feed = FakeFeed([S1[:6], S1])
    deps = make_deps(feed=feed, provider=provider)
    make_session(deps)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    worker.tick_once()  # baseline
    summary = worker.tick_once()[0]
    assert summary["status"] == "analysed"
    record = deps.analysis_store.get(summary["analysis_id"])
    assert record["status"] == "WAIT"
    assert record["data_first"]["mode"] == "data_backed"
    assert record["data_first"]["conflicts"]

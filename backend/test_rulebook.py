"""Tests for Feature 4: the strategy rulebook.

The rulebook (``rulebook.py``) holds the operational rules for each
strategy. Only the strategies the active plan selects are injected
into the analysis prompt; the trader's own entry-rules text
overrides the generic rules. Fibonacci levels are computed by the
backend from the model's anchors — never invented by the model.

Run with:  python3 -m pytest backend/ -v
"""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import main
from analysis import (
    build_vision_prompt,
    finalise_structured,
    parse_structured_analysis,
)
from models import DEFAULT_PLAN, TradingPlanCreate
from rulebook import (
    FIB_EXTENSION_RATIOS,
    FIB_RETRACEMENT_RATIOS,
    GOLDEN_POCKET,
    OVERRIDE_MARKER,
    RULEBOOK,
    RULEBOOK_ORDER,
    build_rulebook_section,
    fib_extensions,
    fib_level,
    fib_levels_for_anchor,
    fib_retracements,
    selected_strategy_keys,
    validate_strategy_keys,
)
from store import StrategyStore

# The verified worked example from the brief (RR 1:2):
#   EUR/USD BUY, entry 1.08500, SL 1.08300, TP 1.08900
#   => 20 pips risk, 40 pips reward, $100 risk, 0.50 lots on $10,000 @ 1%
WORKED_TRADE = {
    "entry": 1.08500,
    "stop_loss": 1.08300,
    "take_profits": [1.08900],
    "invalidation": 1.08300,
}


def _plan(**overrides):
    """A copy of the default plan with the given fields replaced."""
    return DEFAULT_PLAN.model_copy(update=overrides)


def _structured_answer(**overrides):
    """A valid structured answer dict, as the model would return it."""
    answer = {
        "status": "ENTER_BUY",
        "symbol": "EUR/USD",
        "direction": "BUY",
        "timeframe": "15M",
        "timeframe_bias": [],
        "narrative": "Bullish structure after a liquidity sweep.",
        "waiting_for": [],
        "checklist": [
            {
                "rule": "liquidity_sweep",
                "passed": True,
                "evidence": "Swept the equal lows and closed back above.",
            },
            {
                "rule": "market_structure_shift",
                "passed": True,
                "evidence": "Displacement up broke the last lower high.",
            },
        ],
        "levels_to_draw": [],
        "fib_anchors": [],
        "trade": dict(WORKED_TRADE),
        "management": "",
        "spoken_instruction": "Buy EUR/USD now at 1.08500.",
        "confidence": 80,
        "next_check_seconds": 30,
        "warnings": [],
    }
    answer.update(overrides)
    return parse_structured_analysis(answer)


# ----------------------------------------------------------------------
# Rulebook contents
# ----------------------------------------------------------------------


def test_rulebook_covers_all_seven_strategies():
    assert set(RULEBOOK) == set(RULEBOOK_ORDER)
    assert len(RULEBOOK) == 7
    # Every entry is operational rule text, not a one-line summary.
    for key, text in RULEBOOK.items():
        assert len(text) > 500, key
    assert "NO SWEEP / NO DISPLACEMENT / NO MSS = WAIT" in RULEBOOK["ict"]
    assert "BODY close" in RULEBOOK["smc"]
    assert "golden pocket" in RULEBOOK["fibonacci"].lower()
    assert "spring" in RULEBOOK["wyckoff"].lower()
    assert "pullback" in RULEBOOK["trend_following"].lower()


def test_fibonacci_constants_match_the_checklist():
    assert FIB_RETRACEMENT_RATIOS == (0.382, 0.5, 0.618, 0.705, 0.786)
    assert GOLDEN_POCKET == (0.618, 0.65)
    assert FIB_EXTENSION_RATIOS == (-0.27, -0.618, -1.0, -1.618)


def test_validate_strategy_keys_normalises_and_rejects_unknown():
    assert validate_strategy_keys(["ICT", " smc ", "ict"]) == ["ict", "smc"]
    with pytest.raises(ValueError, match="unknown strategy"):
        validate_strategy_keys(["ict", "made_up_strategy"])


def test_unknown_strategy_key_rejected_by_the_model():
    with pytest.raises(ValidationError):
        TradingPlanCreate(strategies=["ict", "not_a_strategy"])


# ----------------------------------------------------------------------
# Selection: only the selected strategies are injected
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "selected,present,absent",
    [
        (["ict"], ["ICT — OPERATIONAL RULES"], ["SMC — OPERATIONAL RULES", "WYCKOFF"]),
        (["smc"], ["SMC — OPERATIONAL RULES"], ["ICT — OPERATIONAL RULES", "WYCKOFF"]),
        (
            ["wyckoff", "trend_following"],
            ["WYCKOFF — OPERATIONAL RULES", "TREND FOLLOWING — OPERATIONAL RULES"],
            ["ICT — OPERATIONAL RULES", "SMC — OPERATIONAL RULES"],
        ),
        (
            ["fibonacci"],
            ["FIBONACCI — OPERATIONAL RULES", "GOLDEN POCKET"],
            ["ICT — OPERATIONAL RULES", "SMC — OPERATIONAL RULES"],
        ),
        (
            ["price_action", "supply_demand"],
            ["PRICE ACTION — OPERATIONAL RULES", "SUPPLY AND DEMAND — OPERATIONAL RULES"],
            ["ICT — OPERATIONAL RULES", "SMC — OPERATIONAL RULES"],
        ),
    ],
)
def test_only_selected_strategies_are_injected(selected, present, absent):
    section = build_rulebook_section(_plan(strategies=selected))
    for text in present:
        assert text in section
    for text in absent:
        assert text not in section
    # The universal rules always follow the selected strategies.
    assert "UNIVERSAL RULES (APPLY TO EVERY STRATEGY)" in section


def test_only_selected_strategies_in_the_full_prompt():
    prompt = build_vision_prompt(_plan(strategies=["ict"]))
    assert "ICT — OPERATIONAL RULES" in prompt
    assert "SMC — OPERATIONAL RULES" not in prompt
    assert "WYCKOFF — OPERATIONAL RULES" not in prompt
    prompt = build_vision_prompt(_plan(strategies=["smc", "fibonacci"]))
    assert "SMC — OPERATIONAL RULES" in prompt
    assert "FIBONACCI — OPERATIONAL RULES" in prompt
    assert "ICT — OPERATIONAL RULES" not in prompt


def test_default_plan_injects_ict_and_smc():
    section = build_rulebook_section(DEFAULT_PLAN)
    assert "ICT — OPERATIONAL RULES" in section
    assert "SMC — OPERATIONAL RULES" in section
    assert "WYCKOFF — OPERATIONAL RULES" not in section


def test_legacy_strategy_text_maps_to_rulebook_keys():
    assert selected_strategy_keys(_plan(strategies=[], strategy="ICT")) == ["ict"]
    assert selected_strategy_keys(_plan(strategies=[], strategy="SMC")) == ["smc"]
    assert selected_strategy_keys(
        _plan(strategies=[], strategy="Market structure + liquidity + order blocks")
    ) == ["ict", "smc"]
    assert selected_strategy_keys(
        _plan(strategies=[], strategy="Wyckoff accumulation")
    ) == ["wyckoff"]
    # An explicit selection always wins over the legacy text.
    assert selected_strategy_keys(
        _plan(strategies=["wyckoff"], strategy="ICT")
    ) == ["wyckoff"]


# ----------------------------------------------------------------------
# Override: the trader's own entry rules win
# ----------------------------------------------------------------------


def test_user_entry_rules_override_generic_rules():
    rules = (
        "Never trade EUR/USD on Mondays. "
        "Only take longs after a London session sweep."
    )
    prompt = build_vision_prompt(_plan(entry_rules=rules))
    assert OVERRIDE_MARKER in prompt
    assert rules in prompt
    # The override sits AFTER the generic rules, so it takes
    # precedence: the marker comes after the universal rules and
    # after every selected strategy's section.
    assert prompt.index(OVERRIDE_MARKER) > prompt.index("UNIVERSAL RULES")
    assert prompt.index(OVERRIDE_MARKER) > prompt.index("ICT — OPERATIONAL RULES")
    assert prompt.index(rules) > prompt.index(OVERRIDE_MARKER)
    # The generic rules are still there — the override replaces
    # them only where it disagrees.
    assert "ICT — OPERATIONAL RULES" in prompt


def test_no_entry_rules_means_no_override_marker():
    prompt = build_vision_prompt(_plan(entry_rules=""))
    assert OVERRIDE_MARKER not in prompt
    assert "TRADER'S OWN ENTRY RULES: none supplied" in prompt


# ----------------------------------------------------------------------
# Fibonacci formulas
# ----------------------------------------------------------------------

# One swing, both directions: low 1.0800, high 1.0900, span 0.0100.
LOW = 1.0800
HIGH = 1.0900


def test_fib_retracements_uptrend():
    levels = fib_retracements(direction="uptrend", low=LOW, high=HIGH)
    assert levels == {
        "0.382": pytest.approx(1.08618),
        "0.5": pytest.approx(1.085),
        "0.618": pytest.approx(1.08382),
        "0.705": pytest.approx(1.08295),
        "0.786": pytest.approx(1.08214),
    }


def test_fib_retracements_downtrend():
    levels = fib_retracements(direction="downtrend", low=LOW, high=HIGH)
    assert levels == {
        "0.382": pytest.approx(1.08382),
        "0.5": pytest.approx(1.085),
        "0.618": pytest.approx(1.08618),
        "0.705": pytest.approx(1.08705),
        "0.786": pytest.approx(1.08786),
    }


def test_fib_extensions_go_past_the_swing_extreme():
    up = fib_extensions(direction="uptrend", low=LOW, high=HIGH)
    assert up == {
        "-0.27": pytest.approx(1.0927),
        "-0.618": pytest.approx(1.09618),
        "-1": pytest.approx(1.10),
        "-1.618": pytest.approx(1.10618),
    }
    down = fib_extensions(direction="downtrend", low=LOW, high=HIGH)
    assert down == {
        "-0.27": pytest.approx(1.0773),
        "-0.618": pytest.approx(1.07382),
        "-1": pytest.approx(1.07),
        "-1.618": pytest.approx(1.06382),
    }


def test_fib_golden_pocket_is_0618_to_065():
    up = fib_levels_for_anchor(LOW, HIGH)
    assert up["direction"] == "uptrend"
    assert up["low"] == LOW
    assert up["high"] == HIGH
    assert up["golden_pocket"] == [
        pytest.approx(1.0835),
        pytest.approx(1.08382),
    ]
    down = fib_levels_for_anchor(HIGH, LOW)
    assert down["direction"] == "downtrend"
    assert down["golden_pocket"] == [
        pytest.approx(1.08618),
        pytest.approx(1.0865),
    ]


def test_fib_level_rejects_bad_inputs():
    with pytest.raises(ValueError):
        fib_level(direction="uptrend", low=1.09, high=1.09, ratio=0.5)
    with pytest.raises(ValueError):
        fib_level(direction="sideways", low=LOW, high=HIGH, ratio=0.5)
    with pytest.raises(ValueError):
        fib_levels_for_anchor(1.085, 1.085)


# ----------------------------------------------------------------------
# Guard path: an ICT setup without sweep / displacement / MSS is WAIT
# ----------------------------------------------------------------------


def test_ict_setup_without_sweep_and_mss_returns_wait():
    # The prompt itself states the rule the guards then enforce.
    prompt = build_vision_prompt(_plan(strategies=["ict"]))
    assert "NO SWEEP / NO DISPLACEMENT / NO MSS = WAIT" in prompt
    # The mock model calls ENTER_BUY with good levels (the worked
    # example, RR 1:2 — the engine would approve the levels), but
    # its checklist says the sweep and the shift never happened.
    answer = _structured_answer(
        checklist=[
            {
                "rule": "liquidity_sweep",
                "passed": False,
                "evidence": "No sweep of the equal lows visible.",
            },
            {
                "rule": "market_structure_shift",
                "passed": False,
                "evidence": "No displacement, no break of structure.",
            },
        ]
    )
    final = finalise_structured(answer, DEFAULT_PLAN)
    assert final["status"] == "WAIT"
    assert final["verdict"] == "NO TRADE"
    assert final["levels"] is None
    assert final["risk"] is None


def test_same_setup_with_sweep_and_mss_enters():
    # Control: the identical levels and the identical plan DO enter
    # when the checklist says the sweep and the shift happened —
    # so the WAIT above is caused by the missing confirmation,
    # not by the levels or the plan.
    final = finalise_structured(_structured_answer(), DEFAULT_PLAN)
    assert final["status"] == "ENTER_BUY"
    assert final["verdict"] == "BUY"
    assert final["levels"] is not None


def test_fib_levels_computed_from_anchors_not_invented():
    answer = _structured_answer(
        status="WAIT",
        direction="NONE",
        trade=None,
        fib_anchors=[
            {
                "from": 1.08,
                "to": 1.09,
                "note": "Swing low to swing high into the BOS.",
            },
            {
                "from": 1.09,
                "to": 1.08,
                "note": "Swing high to swing low of the drop.",
            },
            # An anchor with a missing end is skipped, not guessed.
            {"from": 1.08, "to": None, "note": "Only one end readable."},
        ],
    )
    final = finalise_structured(answer, DEFAULT_PLAN)
    levels = final["fib_levels"]
    assert len(levels) == 2
    up, down = levels
    assert up["direction"] == "uptrend"
    assert up["retracements"]["0.618"] == pytest.approx(1.08382)
    assert up["note"] == "Swing low to swing high into the BOS."
    assert down["direction"] == "downtrend"
    assert down["retracements"]["0.618"] == pytest.approx(1.08618)


# ----------------------------------------------------------------------
# API: the new plan fields persist, and unknown keys are rejected
# ----------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    """A TestClient whose strategy store lives in a temp directory."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    main.app.dependency_overrides[main.get_store] = lambda: store
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def test_create_plan_with_strategies_and_entry_rules(client):
    resp = client.post(
        "/strategies",
        json={
            "name": "ICT plan",
            "trading_style": "Day trading",
            "market": "Forex",
            "timeframes": ["1H", "15M"],
            "strategy": "ICT",
            "strategies": ["ict", "fibonacci"],
            "entry_rules": "Only trade the New York AM killzone.",
            "entry_conditions": ["liquidity_sweep", "market_structure_shift"],
            "stop_loss_rule": "beyond_invalidation_point",
            "minimum_rr": 2.0,
            "max_account_risk_percent": 1.0,
            "max_trades_per_day": 3,
        },
    )
    assert resp.status_code == 201
    plan = resp.json()["plan"]
    assert plan["strategies"] == ["ict", "fibonacci"]
    assert plan["entry_rules"] == "Only trade the New York AM killzone."
    # And it reads back the same way.
    resp = client.get(f"/strategies/{plan['id']}")
    assert resp.status_code == 200
    assert resp.json()["strategies"] == ["ict", "fibonacci"]


def test_create_plan_with_unknown_strategy_is_rejected(client):
    resp = client.post(
        "/strategies",
        json={
            "name": "Bad plan",
            "trading_style": "Day trading",
            "market": "Forex",
            "timeframes": ["1H", "15M"],
            "strategy": "ICT",
            "strategies": ["ict", "not_a_strategy"],
            "entry_conditions": ["liquidity_sweep"],
            "stop_loss_rule": "beyond_invalidation_point",
            "minimum_rr": 2.0,
            "max_account_risk_percent": 1.0,
            "max_trades_per_day": 3,
        },
    )
    assert resp.status_code == 422

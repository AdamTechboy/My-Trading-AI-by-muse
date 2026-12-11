"""Tests for Feature 3: the structured AI analysis call.

The model answers with ONE forced ``trading_analysis`` tool call
(status, per-timeframe bias, checklist, levels to draw, fib
anchors, trade proposal, spoken instruction, confidence,
nextCheckSeconds). The backend then runs the hard guards after
every answer: an ENTER call is downgraded to WAIT when the engine
vetoes it, the higher timeframe fights it, levels are missing, or
a daily limit is reached (STOP TRADING while a trade is open).
The engine's veto always wins.

Run with:  python3 -m pytest backend/ -v
"""

import base64
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import main
import vision as vision_module
from analysis import (
    ANALYSIS_STATUSES,
    STRUCTURED_ANALYSIS_TOOL,
    StructuredAnalysis,
    clamp_next_check_seconds,
    day_totals,
    format_history_context,
    parse_structured_analysis,
)
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from vision import (
    OpenAICompatibleVisionProvider,
    VisionParseError,
    VisionProviderError,
)
from vision_mock import MockVisionProvider

# A real 1x1 transparent PNG (valid bytes, tiny).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# The verified worked example from the brief (RR 1:2).
BUY = {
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


def buy(**overrides):
    """A fresh ENTER_BUY reading with top-level overrides."""
    reading = dict(BUY)
    reading.update(overrides)
    return reading


def buy_with_trade(**trade_overrides):
    """A fresh ENTER_BUY reading with trade-level overrides."""
    reading = dict(BUY)
    trade = dict(BUY["trade"])
    trade.update(trade_overrides)
    reading["trade"] = trade
    return reading


# ----------------------------------------------------------------------
# Fixture: a client with temp stores for every record the guards read
# ----------------------------------------------------------------------


@pytest.fixture()
def env(tmp_path):
    """TestClient + temp stores (strategies, analyses, journal,
    trade plans, monitoring sessions, notifications) + a BUY mock."""
    runtime = tmp_path / "runtime"
    stores = {
        "strategies": StrategyStore(
            seed_path=tmp_path / "seed.json",
            runtime_path=runtime / "strategies.json",
        ),
        "analyses": AnalysisStore(
            runtime_path=runtime / "analyses.json"
        ),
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
    provider = MockVisionProvider(BUY)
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


def set_provider(reading=None, *, raise_parse_error=False):
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: MockVisionProvider(
            reading, raise_parse_error=raise_parse_error
        )
    )


def post_chart(env, **data):
    return env["client"].post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data=data,
    )


def close_journal_trade(env, *, outcome_r, strategy_name="Default plan"):
    """Record one closed journal trade for today."""
    entry = env["journal"].create(
        {
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "direction": "BUY",
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profit": 1.089,
            "strategy_name": strategy_name,
            "source": "monitoring_exit",
        }
    )
    entry["status"] = "closed"
    entry["closed_at"] = datetime.now(timezone.utc).isoformat()
    entry["outcome_r"] = outcome_r
    return env["journal"].update(entry)


def open_trade_plan(env, *, strategy_id="default"):
    """An active (open) trade plan for the default strategy."""
    return env["trade_plans"].create(
        {
            "id": "open-trade-1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "analysis_id": None,
            "strategy_id": strategy_id,
            "strategy_name": "Default plan",
            "direction": "BUY",
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profit": 1.089,
            "take_profit_2": None,
            "invalidation": 1.0828,
            "status": "active",
        }
    )


# ----------------------------------------------------------------------
# Schema validation (strict: every field, every enum value)
# ----------------------------------------------------------------------


def test_valid_structured_answer_parses():
    parsed = parse_structured_analysis(dict(BUY))
    assert parsed.status == "ENTER_BUY"
    assert parsed.direction == "BUY"
    assert parsed.trade is not None
    assert parsed.trade.take_profits == [1.089]
    assert parsed.fib_anchors[0].from_ == 1.083
    assert parsed.fib_anchors[0].to_ == 1.089
    assert parsed.confidence == 78
    assert parsed.next_check_seconds == 60


@pytest.mark.parametrize("status", list(ANALYSIS_STATUSES))
def test_every_status_value_parses(status):
    reading = buy(status=status)
    if status == "ENTER_BUY":
        reading["direction"] = "BUY"
    elif status == "ENTER_SELL":
        reading["direction"] = "SELL"
        reading["trade"] = {
            "entry": 1.085,
            "stop_loss": 1.087,
            "take_profits": [1.081],
            "invalidation": 1.0872,
        }
    else:
        reading["direction"] = "NONE"
        reading["trade"] = None
    assert parse_structured_analysis(reading).status == status


@pytest.mark.parametrize(
    "missing",
    [
        "status",
        "symbol",
        "direction",
        "timeframe",
        "spoken_instruction",
        "confidence",
    ],
)
def test_missing_required_field_is_a_parse_error(missing):
    # "trade" and "checklist" are NOT in this list by design: a
    # WAIT has no trade (null) and a checklist may legitimately be
    # empty — both have defaults. Everything else is required.
    reading = dict(BUY)
    del reading[missing]
    with pytest.raises(VisionParseError):
        parse_structured_analysis(reading)


def test_unknown_status_is_a_parse_error():
    with pytest.raises(VisionParseError):
        parse_structured_analysis(buy(status="BUY_NOW"))


def test_unknown_direction_is_a_parse_error():
    with pytest.raises(VisionParseError):
        parse_structured_analysis(buy(direction="LONG"))


@pytest.mark.parametrize("confidence", [-1, 101])
def test_confidence_outside_0_100_is_a_parse_error(confidence):
    with pytest.raises(VisionParseError):
        parse_structured_analysis(buy(confidence=confidence))


def test_extra_field_is_a_parse_error():
    reading = buy(extra_field="surprise")
    with pytest.raises(VisionParseError):
        parse_structured_analysis(reading)


def test_extra_field_inside_trade_is_a_parse_error():
    reading = buy_with_trade(lots=0.5)
    with pytest.raises(VisionParseError):
        parse_structured_analysis(reading)


@pytest.mark.parametrize(
    "status,direction",
    [
        ("ENTER_BUY", "SELL"),
        ("ENTER_BUY", "NONE"),
        ("ENTER_SELL", "BUY"),
        ("ENTER_SELL", "NONE"),
        ("WAIT", "BUY"),
        ("GET_READY", "SELL"),
        ("NO_SETUP", "BUY"),
    ],
)
def test_status_direction_mismatch_is_a_parse_error(status, direction):
    with pytest.raises(VisionParseError):
        parse_structured_analysis(buy(status=status, direction=direction))


def test_empty_timeframe_is_a_parse_error():
    with pytest.raises(VisionParseError):
        parse_structured_analysis(buy(timeframe=""))


def test_empty_spoken_instruction_is_a_parse_error():
    with pytest.raises(VisionParseError):
        parse_structured_analysis(buy(spoken_instruction=""))


def test_non_object_is_a_parse_error():
    with pytest.raises(VisionParseError):
        parse_structured_analysis(["not", "an", "object"])  # type: ignore[arg-type]


def test_tool_schema_matches_the_model():
    tool = STRUCTURED_ANALYSIS_TOOL
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "trading_analysis"
    params = tool["function"]["parameters"]
    assert params["type"] == "object"
    assert params["additionalProperties"] is False
    # Field for field: the schema and the model stay in sync.
    model_fields = set(StructuredAnalysis.model_fields)
    assert set(params["properties"]) == model_fields
    assert set(params["required"]) == model_fields
    assert params["properties"]["status"]["enum"] == list(
        ANALYSIS_STATUSES
    )
    assert params["properties"]["confidence"]["minimum"] == 0
    assert params["properties"]["confidence"]["maximum"] == 100
    assert params["properties"]["trade"]["type"] == ["object", "null"]


# ----------------------------------------------------------------------
# nextCheckSeconds clamping + daily totals + history formatting
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [(None, None), (2, 5), (4, 5), (5, 5), (45, 45), (900, 900), (1200, 900)],
)
def test_next_check_seconds_clamping(value, expected):
    assert clamp_next_check_seconds(value) == expected


def test_day_totals_counts_only_todays_closed_trades_for_the_plan():
    today = datetime.now(timezone.utc).isoformat()
    entries = [
        {
            "strategy_name": "Default plan",
            "status": "closed",
            "closed_at": today,
            "outcome_r": 1.5,
        },
        {
            "strategy_name": "Default plan",
            "status": "closed",
            "closed_at": today,
            "outcome_r": -2.0,
        },
        # Open entries never count.
        {
            "strategy_name": "Default plan",
            "status": "open",
            "closed_at": None,
            "created_at": today,
            "outcome_r": None,
        },
        # Another strategy never counts.
        {
            "strategy_name": "Other plan",
            "status": "closed",
            "closed_at": today,
            "outcome_r": -5.0,
        },
        # Yesterday never counts.
        {
            "strategy_name": "Default plan",
            "status": "closed",
            "closed_at": "2020-01-01T00:00:00+00:00",
            "outcome_r": -5.0,
        },
    ]
    assert day_totals(entries, "Default plan") == (2, -0.5)


def test_history_context_is_empty_without_history_or_trade():
    assert format_history_context([], None) == ""


def test_history_context_lists_instructions_and_open_trade():
    text = format_history_context(
        [
            {
                "instruction": "Wait — the sweep has not happened yet.",
                "state": "WAITING",
                "rule": "wait for all entry conditions",
            },
            {
                "instruction": "Buy EUR/USD at 1.08500.",
                "state": "CONFIRMATION",
                "rule": "all entry conditions met and engine approved",
            },
        ],
        {
            "direction": "BUY",
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profit": 1.089,
            "invalidation": 1.0828,
        },
    )
    assert "PREVIOUS INSTRUCTIONS" in text
    assert "Wait — the sweep has not happened yet." in text
    assert "Buy EUR/USD at 1.08500." in text
    assert "OPEN TRADE: BUY entry 1.085" in text
    assert "Never propose a second entry while it is open." in text


# ----------------------------------------------------------------------
# Provider tool-call plumbing (fake HTTP transport)
# ----------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, *, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON body")
        return self._payload


class _FakeClient:
    """Stand-in for httpx.Client: records the payload, returns canned.

    Set ``_FakeClient.next_response`` before the call to change
    what the next instance returns (default: a tool-call reply).
    """

    instances = []
    next_response = None

    def __init__(self, *args, **kwargs):
        self.last_json = None
        self.last_url = None
        self.response = _FakeClient.next_response or _FakeResponse(
            status_code=200,
            payload={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "trading_analysis",
                                        "arguments": '{"status": "WAIT"}',
                                    }
                                }
                            ],
                        }
                    }
                ]
            },
        )
        _FakeClient.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, *, headers=None, json=None):
        self.last_url = url
        self.last_json = json
        return self.response


@pytest.fixture()
def fake_http(monkeypatch):
    _FakeClient.instances.clear()
    _FakeClient.next_response = None
    monkeypatch.setattr(vision_module.httpx, "Client", _FakeClient)
    yield _FakeClient
    _FakeClient.next_response = None


def _provider():
    return OpenAICompatibleVisionProvider(api_key="test-key", model="test-model")


def test_tool_call_is_forced_and_arguments_parsed(fake_http):
    provider = _provider()
    result = provider.analyse(
        b"fake-png", "image/png", "prompt",
        tools=[STRUCTURED_ANALYSIS_TOOL],
    )
    assert result == {"status": "WAIT"}
    sent = fake_http.instances[0].last_json
    assert sent["tools"] == [STRUCTURED_ANALYSIS_TOOL]
    assert sent["tool_choice"] == {
        "type": "function",
        "function": {"name": "trading_analysis"},
    }
    # response_format json_object is incompatible with tools.
    assert "response_format" not in sent


def test_without_tools_the_json_object_format_is_kept(fake_http):
    provider = _provider()
    result = provider.analyse(b"fake-png", "image/png", "prompt")
    assert result == {"status": "WAIT"}
    sent = fake_http.instances[0].last_json
    assert sent["response_format"] == {"type": "json_object"}
    assert "tools" not in sent


def test_plain_json_content_is_accepted_when_the_provider_ignores_tools(
    fake_http,
):
    # Some OpenAI-compatible endpoints ignore the tools instruction
    # and answer with plain JSON content instead. That is still
    # accepted (parsed strictly); only a reply with neither a tool
    # call nor readable content is an error.
    fake_http.next_response = _FakeResponse(
        status_code=200,
        payload={
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": '{"status": "WAIT"}',
                    }
                }
            ]
        },
    )
    result = _provider().analyse(
        b"fake-png", "image/png", "prompt",
        tools=[STRUCTURED_ANALYSIS_TOOL],
    )
    assert result == {"status": "WAIT"}
    sent = fake_http.instances[0].last_json
    assert sent["tools"] == [STRUCTURED_ANALYSIS_TOOL]


def test_no_tool_call_and_no_content_is_a_parse_error(fake_http):
    fake_http.next_response = _FakeResponse(
        status_code=200,
        payload={"choices": [{"message": {"role": "assistant"}}]},
    )
    with pytest.raises(VisionParseError):
        _provider().analyse(
            b"fake-png", "image/png", "prompt",
            tools=[STRUCTURED_ANALYSIS_TOOL],
        )


def test_malformed_tool_call_arguments_are_a_parse_error(fake_http):
    fake_http.next_response = _FakeResponse(
        status_code=200,
        payload={
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "trading_analysis",
                                    "arguments": "not json at all",
                                }
                            }
                        ],
                    }
                }
            ]
        },
    )
    with pytest.raises(VisionParseError):
        _provider().analyse(
            b"fake-png", "image/png", "prompt",
            tools=[STRUCTURED_ANALYSIS_TOOL],
        )


def test_non_200_is_a_provider_error(fake_http):
    fake_http.next_response = _FakeResponse(
        status_code=401, payload=None, text="bad key"
    )
    with pytest.raises(VisionProviderError):
        _provider().analyse(
            b"fake-png", "image/png", "prompt",
            tools=[STRUCTURED_ANALYSIS_TOOL],
        )


# ----------------------------------------------------------------------
# Endpoint: guards
# ----------------------------------------------------------------------


def test_approved_enter_returns_status_and_next_check(env):
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ENTER_BUY"
    assert body["verdict"] == "BUY"
    assert body["levels"]["entry"] == 1.085
    assert body["next_check_seconds"] == 60
    assert body["trade"]["take_profits"] == [1.089]
    assert body["trade"]["invalidation"] == 1.0828
    assert body["levels_to_draw"][0]["kind"] == "order_block"
    assert body["fib_anchors"][0]["from"] == 1.083
    assert body["confidence"] == 78


@pytest.mark.parametrize("next_check,expected", [(2, 5), (1200, 900), (45, 45)])
def test_next_check_seconds_is_clamped_in_the_response(
    env, next_check, expected
):
    set_provider(buy(next_check_seconds=next_check))
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["next_check_seconds"] == expected


def test_missing_next_check_seconds_is_null(env):
    set_provider(buy(next_check_seconds=None))
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["next_check_seconds"] is None


def test_wrong_side_stop_loss_downgrades_enter_to_wait(env):
    # BUY with the stop loss above the entry.
    set_provider(buy_with_trade(stop_loss=1.087))
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert any(
        "stop loss must be below entry" in v for v in body["vetoes"]
    )
    assert any("guard" in r for r in body["reasons"])


def test_wrong_side_take_profit_downgrades_enter_to_wait(env):
    # BUY with the take profit below the entry.
    set_provider(buy_with_trade(take_profits=[1.084]))
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None


def test_sell_with_wrong_side_stop_loss_downgrades_to_wait(env):
    sell = buy(
        status="ENTER_SELL",
        direction="SELL",
        trade={
            "entry": 1.085,
            "stop_loss": 1.083,  # SELL needs the stop above entry.
            "take_profits": [1.081],
            "invalidation": 1.0828,
        },
        spoken_instruction=(
            "Sell EUR/USD now at 1.08500, stop 1.08300, target 1.08100."
        ),
    )
    set_provider(sell)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"


def test_missing_entry_downgrades_enter_to_wait(env):
    set_provider(buy_with_trade(entry=None))
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert any("complete" in r for r in body["reasons"])


def test_missing_take_profit_downgrades_enter_to_wait(env):
    set_provider(buy_with_trade(take_profits=[]))
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None


def test_htf_conflict_downgrades_enter_to_wait(env):
    # The model says ENTER_BUY, but the plan's highest timeframe
    # (15M, the first in the default plan's order) is bearish. The
    # guard downgrades it; the bias is still returned verbatim.
    conflicting = buy(
        timeframe_bias=[
            {
                "timeframe": "15M",
                "bias": "bearish",
                "reason": "Lower highs, premium.",
            },
            {"timeframe": "5M", "bias": "bullish", "reason": "Sweep."},
        ]
    )
    set_provider(conflicting)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert any(
        "higher timeframe" in r for r in body["reasons"]
    )
    assert body["timeframe_bias"][0]["bias"] == "bearish"


def test_htf_guard_falls_back_to_the_first_bias_entry(env):
    # No bias entry names the plan's highest timeframe at all: the
    # guard falls back to the first entry the model gave.
    conflicting = buy(
        timeframe_bias=[
            {
                "timeframe": "D1",
                "bias": "bearish",
                "reason": "Lower highs, premium.",
            },
        ]
    )
    set_provider(conflicting)
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["status"] == "WAIT"
    assert resp.json()["verdict"] == "NO TRADE"


def test_htf_conflict_on_sell_downgrades_to_wait(env):
    sell = buy(
        status="ENTER_SELL",
        direction="SELL",
        timeframe_bias=[
            {
                "timeframe": "D1",
                "bias": "bullish",
                "reason": "Higher highs.",
            },
        ],
        trade={
            "entry": 1.085,
            "stop_loss": 1.087,
            "take_profits": [1.081],
            "invalidation": 1.0872,
        },
        spoken_instruction=(
            "Sell EUR/USD now at 1.08500, stop 1.08700, target 1.08100."
        ),
    )
    set_provider(sell)
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["status"] == "WAIT"
    assert resp.json()["verdict"] == "NO TRADE"


def test_neutral_htf_bias_does_not_block_an_entry(env):
    aligned = buy(
        timeframe_bias=[
            {"timeframe": "D1", "bias": "neutral", "reason": "Ranging."},
            {"timeframe": "15M", "bias": "bullish", "reason": "Sweep."},
        ]
    )
    set_provider(aligned)
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ENTER_BUY"
    assert resp.json()["verdict"] == "BUY"


def test_daily_trade_limit_downgrades_enter_to_wait(env):
    # The default plan allows 3 trades a day; 3 are already closed.
    for _ in range(3):
        close_journal_trade(env, outcome_r=0.5)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert any("daily limit" in r for r in body["reasons"])


def test_daily_loss_limit_downgrades_enter_to_wait(env):
    # Net -2.5R today; the default plan's daily loss limit is 2R.
    close_journal_trade(env, outcome_r=-1.5)
    close_journal_trade(env, outcome_r=-1.0)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert any("daily limit" in r for r in body["reasons"])


def test_daily_limit_with_an_open_trade_is_stop_trading(env):
    close_journal_trade(env, outcome_r=0.5)
    close_journal_trade(env, outcome_r=0.5)
    close_journal_trade(env, outcome_r=0.5)
    open_trade_plan(env)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "STOP_TRADING"
    assert body["verdict"] == "NO TRADE"
    assert any("daily limit" in r for r in body["reasons"])


def test_daily_limit_does_not_block_a_trade_already_open(env):
    # Same limit, but the model is managing the open trade: HOLD
    # survives the limit (it becomes STOP_TRADING, which still
    # manages the trade — it never becomes a new entry).
    close_journal_trade(env, outcome_r=0.5)
    close_journal_trade(env, outcome_r=0.5)
    close_journal_trade(env, outcome_r=0.5)
    open_trade_plan(env)
    hold = buy(
        status="HOLD",
        direction="BUY",
        trade={
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profits": [1.089],
            "invalidation": 1.0828,
        },
        management="Hold — trade developing as planned.",
        spoken_instruction="Hold — the trade is developing as planned.",
    )
    set_provider(hold)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "STOP_TRADING"
    assert body["verdict"] == "NO TRADE"


def test_management_status_without_an_open_trade_is_wait(env):
    hold = buy(
        status="HOLD",
        direction="BUY",
        trade={
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profits": [1.089],
            "invalidation": 1.0828,
        },
        management="Hold — trade developing as planned.",
        spoken_instruction="Hold — the trade is developing as planned.",
    )
    set_provider(hold)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert any("no open trade" in r for r in body["reasons"])


def test_management_status_with_an_open_trade_is_kept(env):
    open_trade_plan(env)
    hold = buy(
        status="HOLD",
        direction="BUY",
        trade={
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profits": [1.089],
            "invalidation": 1.0828,
        },
        management="Hold — trade developing as planned.",
        spoken_instruction="Hold — the trade is developing as planned.",
    )
    set_provider(hold)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "HOLD"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None  # no new entry from a HOLD


def test_exit_with_an_open_trade_is_kept(env):
    open_trade_plan(env)
    exit_call = buy(
        status="EXIT",
        direction="BUY",
        trade={
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profits": [1.089],
            "invalidation": 1.0828,
        },
        management="Exit now — invalidation is close.",
        spoken_instruction="Exit now — close the trade.",
    )
    set_provider(exit_call)
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["status"] == "EXIT"


def test_get_ready_is_not_downgraded_by_a_no_trade_verdict(env):
    ready = buy(
        status="GET_READY",
        direction="NONE",
        trade=None,
        waiting_for=["price to reach the entry zone at 1.08500"],
        spoken_instruction=(
            "Get ready — every condition is true, waiting for price "
            "to reach the entry zone."
        ),
    )
    set_provider(ready)
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "GET_READY"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None


def test_old_phase2_reading_shape_is_now_a_502(env):
    # The old reading (instrument/timeframe/direction/levels at the
    # top level) no longer matches the structured schema.
    set_provider(
        {
            "instrument": "EUR/USD",
            "timeframe": "15M",
            "direction": "BUY",
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profit": 1.089,
            "checklist": [],
        }
    )
    resp = post_chart(env)
    assert resp.status_code == 502


def test_malformed_structured_output_is_a_502(env):
    set_provider(raise_parse_error=True)
    resp = post_chart(env)
    assert resp.status_code == 502


# ----------------------------------------------------------------------
# Endpoint: previous 5 instructions + open trade (history)
# ----------------------------------------------------------------------


def _session_with_log(env, *, state="WATCHING", trade=None, log_count=7):
    log = [
        {
            "at": f"2026-12-09T10:0{i}:00+00:00",
            "state": "WAITING",
            "instruction": f"Instruction number {i}.",
            "rule": "wait for all entry conditions",
            "reasons": [],
        }
        for i in range(log_count)
    ]
    session = {
        "id": "session-history-1",
        "created_at": "2026-12-09T10:00:00+00:00",
        "updated_at": "2026-12-09T10:00:00+00:00",
        "strategy_id": "default",
        "strategy_name": "Default plan",
        "instrument": "EUR/USD",
        "timeframe": "15M",
        "feed_mode": "simulated",
        "feed_label": "simulated",
        "state": state,
        "stopped": False,
        "trades_today": 0,
        "instruction_log": log,
        "trade": trade,
    }
    return env["sessions"].create(session)


def test_history_sends_only_the_last_five_instructions(env):
    session = _session_with_log(env)
    resp = post_chart(env, monitoring_session_id=session["id"])
    assert resp.status_code == 200
    prompt = env["provider"].last_prompt
    assert prompt is not None
    # The last five (instructions 2-6) are in the prompt...
    for i in range(2, 7):
        assert f"Instruction number {i}." in prompt
    # ...the oldest two are not — the history is capped at five.
    assert "Instruction number 0." not in prompt
    assert "Instruction number 1." not in prompt
    assert "OPEN TRADE: none" in prompt
    # The record notes the history was used.
    listed = env["client"].get("/analyses").json()["analyses"]
    assert listed[0]["history_count"] == 5
    assert listed[0]["open_trade"] is False


def test_history_includes_the_open_trade(env):
    session = _session_with_log(
        env,
        state="MANAGING",
        trade={
            "direction": "BUY",
            "entry": 1.085,
            "stop_loss": 1.083,
            "take_profit": 1.089,
            "invalidation": 1.0828,
        },
    )
    resp = post_chart(env, monitoring_session_id=session["id"])
    assert resp.status_code == 200
    prompt = env["provider"].last_prompt
    assert "OPEN TRADE: BUY entry 1.085" in prompt
    assert "Never propose a second entry while it is open." in prompt


def test_unknown_monitoring_session_is_a_404(env):
    resp = post_chart(env, monitoring_session_id="no-such-session")
    assert resp.status_code == 404


def test_same_setup_twice_stays_consistent(env):
    # No flip-flop: the second identical call sees the first in its
    # history (via the analysis log) and returns the same status.
    first = post_chart(env)
    assert first.json()["status"] == "ENTER_BUY"
    second = post_chart(env)
    assert second.status_code == 200
    assert second.json()["status"] == "ENTER_BUY"
    assert second.json()["verdict"] == "BUY"

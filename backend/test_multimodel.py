"""Tests for Step 4: multi-model second opinion + AI spend cap.

Mock providers only — no live calls, no keys, and no real model
names anywhere: fixtures use the fake value "test-model", because
model names come from the environment only.
"""

import base64
import copy
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
import vision as vision_module
from ai_usage import AiCostCapError, check_daily_cap
from analysis import compare_second_opinion, parse_structured_analysis
from feed import Candle
from repositories import MemoryRepository
from store import (
    AiUsageStore,
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from structure import compute_atr
from test_structured_analysis import BUY, PNG_1X1, buy, buy_with_trade
from vision import (
    AnthropicProvider,
    OpenAIProvider,
    VisionNotConfiguredError,
    build_provider,
    get_second_vision_provider,
    get_vision_provider,
)
from vision_mock import MockVisionProvider


def wait_reading():
    return buy(
        status="WAIT",
        direction="NONE",
        trade=None,
        waiting_for=["liquidity sweep"],
        spoken_instruction="Wait — no sweep yet.",
    )


def get_ready_reading():
    return buy(
        status="GET_READY",
        direction="NONE",
        trade=None,
        waiting_for=["price to reach the entry zone"],
        spoken_instruction="Get ready — entry zone not reached yet.",
    )


def sell_reading():
    reading = buy_with_trade(
        entry=1.085, stop_loss=1.087, take_profits=[1.081]
    )
    reading.update(status="ENTER_SELL", direction="SELL")
    return reading


class NamedMock(MockVisionProvider):
    """Mock with a provider identity, for per-provider pricing."""

    def __init__(self, reading, provider_name, **kwargs):
        super().__init__(reading, **kwargs)
        self.provider_name = provider_name


@pytest.fixture()
def env(tmp_path):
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
        "usage": AiUsageStore(repo=MemoryRepository()),
    }
    primary = MockVisionProvider(BUY)
    second = MockVisionProvider(BUY)
    overrides = {
        main.get_store: lambda: stores["strategies"],
        main.get_analysis_store: lambda: stores["analyses"],
        main.get_notification_store: lambda: stores["notifications"],
        main.get_journal_store: lambda: stores["journal"],
        main.get_trade_plan_store: lambda: stores["trade_plans"],
        main.get_monitoring_store: lambda: stores["sessions"],
        main.get_ai_usage_store: lambda: stores["usage"],
        main.get_vision_provider_dep: lambda: primary,
        main.get_second_vision_provider_dep: lambda: (second, None),
    }
    main.app.dependency_overrides.update(overrides)
    with TestClient(main.app) as client:
        yield {
            "client": client,
            "primary": primary,
            "second": second,
            **stores,
        }
    for dep in overrides:
        main.app.dependency_overrides.pop(dep, None)


def set_primary(env, provider):
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    env["primary"] = provider


def set_second(env, provider):
    main.app.dependency_overrides[
        main.get_second_vision_provider_dep
    ] = lambda: (provider, None)
    env["second"] = provider


def post_chart(env):
    return env["client"].post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
    )


# ----------------------------------------------------------------------
# Ensemble agreement / disagreement
# ----------------------------------------------------------------------


def test_agreeing_models_enter_stands_and_both_readings_stored(env):
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ENTER_BUY"
    assert body["verdict"] == "BUY"
    assert body["levels"]["entry"] == 1.085
    ensemble = body["ensemble"]
    assert ensemble["configured"] is True
    assert ensemble["called"] is True
    assert ensemble["agreed"] is True
    # Same inputs to both models.
    assert env["second"].calls == 1
    assert env["second"].last_prompt == env["primary"].last_prompt
    assert env["second"].last_images == env["primary"].last_images
    # Both readings stored in the Postgres store layer record.
    record = env["analyses"].list(limit=1)[0]
    assert record["ensemble"]["primary_reading"]["status"] == "ENTER_BUY"
    assert record["ensemble"]["second_reading"]["status"] == "ENTER_BUY"
    # Per-call tracking: tokens, latency, cost estimate, role.
    assert [c["role"] for c in body["ai_calls"]] == ["primary", "second"]
    for call in body["ai_calls"]:
        assert call["model"] == "test-model"
        assert call["input_tokens"] == 100
        assert call["output_tokens"] == 50
        assert call["latency_ms"] is not None
        assert call["estimated_cost_usd"] > 0
    assert body["ai_usage_today"]["calls"] == 2
    assert "not the" in body["ai_usage_today"]["estimate_note"]


def test_levels_within_tolerance_agree(env):
    # Fallback tolerance (no candles): 0.25 x |1.085-1.083| = 0.0005.
    set_second(env, MockVisionProvider(buy_with_trade(entry=1.0854)))
    body = post_chart(env).json()
    assert body["ensemble"]["agreed"] is True
    assert body["ensemble"]["tolerance_basis"] == "risk_distance_fallback"
    assert body["status"] == "ENTER_BUY"


def test_disagree_direction_downgrades_to_wait(env):
    set_second(env, MockVisionProvider(sell_reading()))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert body["verdict"] == "NO TRADE"
    assert body["levels"] is None
    assert body["risk"] is None
    assert body["ensemble"]["agreed"] is False
    assert "models disagree" in body["ensemble"]["reason"]
    assert any("models disagree" in r for r in body["reasons"])
    record = env["analyses"].list(limit=1)[0]
    assert record["ensemble"]["second_reading"]["direction"] == "SELL"


def test_disagree_levels_beyond_tolerance_downgrades_to_wait(env):
    set_second(env, MockVisionProvider(buy_with_trade(entry=1.087)))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert body["levels"] is None
    assert "entry differs" in body["ensemble"]["reason"]


def test_second_model_wait_downgrades_enter(env):
    set_second(env, MockVisionProvider(wait_reading()))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert body["ensemble"]["agreed"] is False


def test_second_model_down_fails_to_wait(env):
    set_second(
        env, MockVisionProvider(BUY, raise_provider_error=True)
    )
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert body["levels"] is None
    assert "second model failed" in body["ensemble"]["reason"]
    assert body["ensemble"]["second_reading"] is None
    # The failed call is still tracked.
    assert body["ai_calls"][-1]["role"] == "second"
    assert body["ai_calls"][-1]["ok"] is False


def test_second_not_called_on_wait(env):
    set_primary(env, MockVisionProvider(wait_reading()))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert env["second"].calls == 0
    assert body["ensemble"]["called"] is False
    assert len(body["ai_calls"]) == 1


def test_second_not_called_when_guards_block_enter(env):
    # Primary proposes ENTER but a checklist rule fails: the guard
    # downgrades to WAIT and the ensemble never upgrades it — the
    # second model is not even asked.
    reading = copy.deepcopy(BUY)
    reading["checklist"][0]["passed"] = False
    set_primary(env, MockVisionProvider(reading))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert env["second"].calls == 0
    assert body["ensemble"]["agreed"] is None


def test_get_ready_confirmed_and_disagreed(env):
    set_primary(env, MockVisionProvider(get_ready_reading()))
    set_second(env, MockVisionProvider(get_ready_reading()))
    body = post_chart(env).json()
    assert body["status"] == "GET_READY"
    assert body["ensemble"]["agreed"] is True

    set_primary(env, MockVisionProvider(get_ready_reading()))
    set_second(env, MockVisionProvider(wait_reading()))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert "models disagree" in body["ensemble"]["reason"]


def test_second_configured_but_broken_waits_with_named_reason(env):
    main.app.dependency_overrides[
        main.get_second_vision_provider_dep
    ] = lambda: (None, "ANTHROPIC_MODEL is not set on the backend")
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert "ANTHROPIC_MODEL" in body["ensemble"]["reason"]


def test_single_model_mode_unchanged(env):
    main.app.dependency_overrides[
        main.get_second_vision_provider_dep
    ] = lambda: (None, None)
    body = post_chart(env).json()
    assert body["status"] == "ENTER_BUY"
    assert body["ensemble"]["configured"] is False
    assert env["second"].calls == 0


# ----------------------------------------------------------------------
# Daily cost cap
# ----------------------------------------------------------------------


def test_cap_reached_stops_primary_call(env, monkeypatch):
    monkeypatch.setenv("AI_DAILY_COST_CAP", "0.01")
    monkeypatch.setenv("OPENAI_INPUT_PRICE_PER_1K_USD", "100")
    monkeypatch.setenv("OPENAI_OUTPUT_PRICE_PER_1K_USD", "100")
    set_primary(env, NamedMock(BUY, "openai"))
    resp = post_chart(env)
    assert resp.status_code == 503
    assert "daily AI cost cap" in resp.json()["detail"]
    assert env["primary"].calls == 0


def test_cap_blocks_second_opinion_to_wait(env, monkeypatch):
    monkeypatch.setenv("AI_DAILY_COST_CAP", "1")
    monkeypatch.setenv("OPENAI_INPUT_PRICE_PER_1K_USD", "0.001")
    monkeypatch.setenv("OPENAI_OUTPUT_PRICE_PER_1K_USD", "0.001")
    monkeypatch.setenv("ANTHROPIC_INPUT_PRICE_PER_1K_USD", "1000")
    monkeypatch.setenv("ANTHROPIC_OUTPUT_PRICE_PER_1K_USD", "1000")
    set_primary(env, NamedMock(BUY, "openai"))
    set_second(env, NamedMock(BUY, "anthropic"))
    body = post_chart(env).json()
    assert body["status"] == "WAIT"
    assert "second opinion blocked" in body["ensemble"]["reason"]
    assert "AI_DAILY_COST_CAP" in body["ensemble"]["reason"]
    assert env["second"].calls == 0


def test_check_daily_cap_unit():
    check_daily_cap(spent_today_usd=0.5, estimated_call_usd=0.4, cap_usd=1.0)
    check_daily_cap(spent_today_usd=99, estimated_call_usd=99, cap_usd=None)
    with pytest.raises(AiCostCapError):
        check_daily_cap(
            spent_today_usd=0.9, estimated_call_usd=0.2, cap_usd=1.0
        )


def test_usage_counter_persists_across_store_instances(env):
    post_chart(env)
    # A new store over the same repository = backend restart.
    repo = env["usage"]._repo
    restarted = AiUsageStore(repo=repo)
    summary = restarted.today_summary(cap_usd=5.0)
    assert summary["calls"] == 2
    assert summary["estimated_cost_usd"] > 0
    assert summary["remaining_usd"] < 5.0
    resp = env["client"].get("/ai-usage/today")
    assert resp.status_code == 200
    assert resp.json()["calls"] == 2


# ----------------------------------------------------------------------
# Provider configuration: model names only from env
# ----------------------------------------------------------------------


def test_missing_model_env_fails_clearly(monkeypatch):
    monkeypatch.setenv("ANALYSIS_PRIMARY_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    with pytest.raises(VisionNotConfiguredError, match="ANTHROPIC_MODEL"):
        get_vision_provider()

    monkeypatch.setenv("ANALYSIS_PRIMARY_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_VISION_MODEL", raising=False)
    with pytest.raises(
        VisionNotConfiguredError, match="OPENAI_VISION_MODEL"
    ):
        get_vision_provider()


def test_second_provider_env(monkeypatch):
    monkeypatch.delenv("ANALYSIS_SECOND_PROVIDER", raising=False)
    assert get_second_vision_provider() is None
    monkeypatch.setenv("ANALYSIS_SECOND_PROVIDER", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(VisionNotConfiguredError, match="ANTHROPIC_API_KEY"):
        get_second_vision_provider()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_MODEL", "test-model")
    provider = get_second_vision_provider()
    assert isinstance(provider, AnthropicProvider)
    assert provider.model == "test-model"
    monkeypatch.setenv("ANALYSIS_SECOND_PROVIDER", "bogus")
    with pytest.raises(VisionNotConfiguredError, match="Unknown"):
        get_second_vision_provider()


def test_model_name_comes_from_env_only(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_VISION_MODEL", "test-model")
    provider = build_provider("openai")
    assert isinstance(provider, OpenAIProvider)
    assert provider.model == "test-model"
    with pytest.raises(VisionNotConfiguredError):
        OpenAIProvider(api_key="test-key", model="")


def test_no_hardcoded_model_names_in_step4_code():
    backend = Path(__file__).parent
    pattern = re.compile(
        r"gpt-\d|claude-[a-z0-9]|o[134]-(mini|preview)|gemini-\d",
        re.IGNORECASE,
    )
    for name in (
        "vision.py",
        "analysis.py",
        "ai_usage.py",
        "main.py",
        "vision_mock.py",
        "test_multimodel.py",
        ".env.example",
    ):
        text = (backend / name).read_text(encoding="utf-8")
        assert not pattern.search(text), f"model-name literal in {name}"


# ----------------------------------------------------------------------
# Anthropic adapter shape (fake HTTP, no live call)
# ----------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


class _FakeClient:
    instances = []
    next_response = None

    def __init__(self, timeout=None):
        self.last_url = None
        self.last_headers = None
        self.last_json = None
        _FakeClient.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, *, headers=None, json=None):
        self.last_url = url
        self.last_headers = headers
        self.last_json = json
        return self.next_response


@pytest.fixture()
def fake_http(monkeypatch):
    _FakeClient.instances.clear()
    _FakeClient.next_response = None
    monkeypatch.setattr(vision_module.httpx, "Client", _FakeClient)
    yield _FakeClient
    _FakeClient.next_response = None


def test_anthropic_native_messages_forced_tool(fake_http):
    from analysis import STRUCTURED_ANALYSIS_TOOL

    fake_http.next_response = _FakeResponse(
        payload={
            "content": [
                {
                    "type": "tool_use",
                    "name": "trading_analysis",
                    "input": {"status": "WAIT"},
                }
            ],
            "usage": {"input_tokens": 321, "output_tokens": 45},
        }
    )
    provider = AnthropicProvider(api_key="test-key", model="test-model")
    result = provider.analyse(
        b"fake-png", "image/png", "prompt",
        tools=[STRUCTURED_ANALYSIS_TOOL],
    )
    assert result == {"status": "WAIT"}
    sent = fake_http.instances[0]
    assert sent.last_url.endswith("/v1/messages")
    assert sent.last_headers["x-api-key"] == "test-key"
    assert "anthropic-version" in sent.last_headers
    assert sent.last_json["model"] == "test-model"
    assert sent.last_json["tool_choice"] == {
        "type": "tool",
        "name": "trading_analysis",
    }
    tool = sent.last_json["tools"][0]
    assert tool["name"] == "trading_analysis"
    assert "input_schema" in tool
    content = sent.last_json["messages"][0]["content"]
    image_block = [b for b in content if b["type"] == "image"][0]
    assert image_block["source"]["media_type"] == "image/png"
    assert image_block["source"]["data"] == base64.b64encode(
        b"fake-png"
    ).decode("ascii")
    assert provider.last_call["input_tokens"] == 321
    assert provider.last_call["output_tokens"] == 45
    assert provider.last_call["provider"] == "anthropic"


def test_openai_adapter_records_usage(fake_http):
    fake_http.next_response = _FakeResponse(
        payload={
            "choices": [
                {"message": {"content": '{"status": "WAIT"}'}}
            ],
            "usage": {"prompt_tokens": 111, "completion_tokens": 22},
        }
    )
    provider = OpenAIProvider(api_key="test-key", model="test-model")
    assert provider.analyse(b"fake-png", "image/png", "prompt") == {
        "status": "WAIT"
    }
    assert fake_http.instances[0].last_json["model"] == "test-model"
    assert provider.last_call["input_tokens"] == 111
    assert provider.last_call["output_tokens"] == 22


# ----------------------------------------------------------------------
# ATR tolerance basis
# ----------------------------------------------------------------------


def test_atr_measured_from_candles_and_used_as_tolerance():
    candles = [
        Candle(
            time=f"2026-12-11T{i:02d}:00:00Z",
            open=1.0800,
            high=1.0820,
            low=1.0780,
            close=1.0800,
        )
        for i in range(20)
    ]
    atr = compute_atr(candles, 14)
    assert atr == pytest.approx(0.004)
    assert compute_atr([], 14) is None

    primary = parse_structured_analysis(copy.deepcopy(BUY))
    # Entry differs by 0.0009: beyond the risk-distance fallback
    # (0.0005) but within 0.25 x ATR (0.001).
    second = parse_structured_analysis(buy_with_trade(entry=1.0859))
    with_atr = compare_second_opinion(primary, second, atr=atr)
    assert with_atr["agreed"] is True
    assert with_atr["tolerance_basis"] == "atr"
    without_atr = compare_second_opinion(primary, second, atr=None)
    assert without_atr["agreed"] is False

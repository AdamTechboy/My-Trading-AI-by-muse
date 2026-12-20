"""Tests for Step 7: provider self-test (synthetic chart, real pipeline).

Mock providers only — no live calls, no keys, no real model names
(fixtures use the fake value "test-model"; model names come from
the environment only).
"""

import hashlib
import importlib.util
import struct
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
from ai_usage import AiCostCapError
from auth import require_auth
from repositories import MemoryRepository
from selftest import (
    CHART_HEIGHT,
    CHART_WIDTH,
    SYNTHETIC_WARNING,
    fixture_candles,
    render_sample_chart_png,
    run_self_test,
)
from store import AiUsageStore
from test_structured_analysis import buy
from vision_mock import MockVisionProvider


def wait_reading():
    return buy(
        status="WAIT",
        direction="NONE",
        symbol="SYNTHETIC",
        trade=None,
        waiting_for=["nothing — synthetic self-test chart"],
        spoken_instruction="Self-test on a synthetic chart — wait.",
    )


@pytest.fixture()
def client():
    return TestClient(main.app)


def set_provider(provider, error=None):
    main.app.dependency_overrides[
        main.get_vision_provider_or_error_dep
    ] = lambda: (provider, error)


@pytest.fixture(autouse=True)
def _clear_provider_override():
    yield
    main.app.dependency_overrides.pop(
        main.get_vision_provider_or_error_dep, None
    )


# --- synthetic chart -------------------------------------------------


def test_sample_chart_is_deterministic_png():
    first = render_sample_chart_png()
    second = render_sample_chart_png()
    assert first == second
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(
        second
    ).hexdigest()
    assert first[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", first[16:24])
    assert (width, height) == (CHART_WIDTH, CHART_HEIGHT)


def test_fixture_candles_are_synthetic_and_consistent():
    candles = fixture_candles()
    assert len(candles) == 40
    for candle in candles:
        assert candle["low"] <= min(candle["open"], candle["close"])
        assert candle["high"] >= max(candle["open"], candle["close"])
    # Abstract units, not a real instrument quote.
    assert all(90 < c["close"] < 110 for c in candles)


# --- run_self_test core ----------------------------------------------


def test_run_self_test_success_records_spend_labelled():
    provider = MockVisionProvider(wait_reading())
    store = AiUsageStore(repo=MemoryRepository())
    result = run_self_test(provider, store)
    assert result["ok"] is True
    assert result["synthetic"] is True
    assert result["warning"] == SYNTHETIC_WARNING
    assert result["verdict"] == "WAIT"
    assert result["provider"] == "mock"
    assert result["latency_ms"] == 1
    assert result["input_tokens"] == 100
    assert result["output_tokens"] == 50
    assert result["estimated_cost_usd"] > 0
    assert "not the" in result["estimate_note"]
    assert "primary provider only" in result["second_provider"]
    # The synthetic chart + self-test prompt + forced tool were sent.
    assert provider.last_images[0][1] == "image/png"
    assert provider.last_images[0][0] == len(render_sample_chart_png())
    assert "SYNTHETIC" in provider.last_prompt
    assert provider.last_tools
    # Recorded like a real call, labelled self-test.
    summary = store.today_summary()
    assert summary["calls"] == 1
    assert summary["estimated_cost_usd"] == result["estimated_cost_usd"]
    day = next(iter(store._days.values()))
    assert day["call_log"][0]["role"] == "self-test"


def test_run_self_test_cost_cap_refuses_before_call(monkeypatch):
    monkeypatch.setenv("AI_DAILY_COST_CAP", "0.0001")
    provider = MockVisionProvider(wait_reading())
    store = AiUsageStore(repo=MemoryRepository())
    with pytest.raises(AiCostCapError):
        run_self_test(provider, store)
    assert provider.calls == 0  # refused BEFORE the call
    assert store.today_summary()["calls"] == 0


def test_run_self_test_provider_error_still_recorded():
    provider = MockVisionProvider(
        wait_reading(), raise_provider_error=True
    )
    store = AiUsageStore(repo=MemoryRepository())
    with pytest.raises(Exception, match="provider is down"):
        run_self_test(provider, store)
    assert store.today_summary()["calls"] == 1


# --- endpoint ----------------------------------------------------------


def test_endpoint_success_shows_verdict_latency_cost(client):
    set_provider(MockVisionProvider(wait_reading()))
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verdict"] == "WAIT"
    assert body["synthetic"] is True
    assert "NOT a live" in body["warning"]
    assert body["latency_ms"] == 1
    assert body["estimated_cost_usd"] > 0
    assert body["ai_usage_today"]["calls"] == 1
    assert body["kill_switch"]["kill_switch"] is False


def test_endpoint_unconfigured_names_missing_var(client):
    set_provider(
        None,
        "OpenAI provider is configured but OPENAI_VISION_MODEL is "
        "not set on the backend.",
    )
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 503
    assert "OPENAI_VISION_MODEL" in resp.json()["detail"]
    assert "No AI call was made" in resp.json()["detail"]


def test_endpoint_cost_cap_blocked_429_no_call(client, monkeypatch):
    monkeypatch.setenv("AI_DAILY_COST_CAP", "0.0001")
    provider = MockVisionProvider(wait_reading())
    set_provider(provider)
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 429
    assert "AI_DAILY_COST_CAP" in resp.json()["detail"]
    assert provider.calls == 0


def test_endpoint_provider_error_502_distinct(client):
    set_provider(
        MockVisionProvider(wait_reading(), raise_provider_error=True)
    )
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 502
    assert "provider call failed" in resp.json()["detail"]


def test_endpoint_unreadable_verdict_502_distinct(client):
    set_provider(
        MockVisionProvider(wait_reading(), raise_parse_error=True)
    )
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 502
    assert "unreadable" in resp.json()["detail"]


def test_endpoint_requires_auth(client):
    # Remove the conftest bypass: the real gate must 401.
    main.app.dependency_overrides.pop(require_auth, None)
    set_provider(MockVisionProvider(wait_reading()))
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 401


def test_endpoint_rate_limit_429(client):
    set_provider(MockVisionProvider(wait_reading()))
    # Default self-test limit is 3/minute (stricter than analysis).
    for _ in range(3):
        assert client.post("/analysis/self-test").status_code == 200
    resp = client.post("/analysis/self-test")
    assert resp.status_code == 429
    assert "self-test" in resp.json()["detail"]
    assert resp.headers.get("Retry-After")


def test_endpoint_kill_switch_reported_not_blocking(client, monkeypatch):
    monkeypatch.setenv("TRADING_KILL_SWITCH", "true")
    set_provider(MockVisionProvider(wait_reading()))
    resp = client.post("/analysis/self-test")
    # Diagnostic still runs (verdict never becomes an instruction),
    # but the kill-switch state is reported, never hidden.
    assert resp.status_code == 200, resp.text
    assert resp.json()["kill_switch"]["kill_switch"] is True


# --- CLI script --------------------------------------------------------


def _load_cli():
    path = Path(__file__).parent / "scripts" / "selftest.py"
    spec = importlib.util.spec_from_file_location(
        "self_test_cli", path
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["self_test_cli"] = module
    spec.loader.exec_module(module)
    return module


def test_cli_unconfigured_exit_2_names_var(monkeypatch, capsys):
    cli = _load_cli()
    for name in (
        "OPENAI_API_KEY", "OPENAI_VISION_MODEL",
        "ANALYSIS_PRIMARY_PROVIDER", "RENDER", "ENVIRONMENT",
    ):
        monkeypatch.delenv(name, raising=False)
    assert cli.main([]) == cli.EXIT_UNCONFIGURED == 2
    out = capsys.readouterr().out
    assert "OPENAI_API_KEY" in out
    assert "No call was made" in out


def test_cli_success_exit_0_mocked(monkeypatch, capsys):
    cli = _load_cli()
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setattr(
        cli, "get_vision_provider",
        lambda: MockVisionProvider(wait_reading()),
    )
    monkeypatch.setattr(
        cli, "AiUsageStore",
        lambda: AiUsageStore(repo=MemoryRepository()),
    )
    assert cli.main([]) == cli.EXIT_OK == 0
    out = capsys.readouterr().out
    assert "Verdict (synthetic chart): WAIT" in out
    assert "Latency:" in out
    assert "Estimated cost:" in out
    assert "NOT a live signal" in out


def test_cli_cost_cap_exit_3_mocked(monkeypatch, capsys):
    cli = _load_cli()
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("AI_DAILY_COST_CAP", "0.0001")
    provider = MockVisionProvider(wait_reading())
    monkeypatch.setattr(cli, "get_vision_provider", lambda: provider)
    monkeypatch.setattr(
        cli, "AiUsageStore",
        lambda: AiUsageStore(repo=MemoryRepository()),
    )
    assert cli.main([]) == cli.EXIT_COST_CAP == 3
    assert provider.calls == 0
    assert "BLOCKED" in capsys.readouterr().out


def test_cli_provider_error_exit_4_mocked(monkeypatch, capsys):
    cli = _load_cli()
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setattr(
        cli, "get_vision_provider",
        lambda: MockVisionProvider(
            wait_reading(), raise_provider_error=True
        ),
    )
    monkeypatch.setattr(
        cli, "AiUsageStore",
        lambda: AiUsageStore(repo=MemoryRepository()),
    )
    assert cli.main([]) == cli.EXIT_PROVIDER_ERROR == 4
    assert "PROVIDER ERROR" in capsys.readouterr().out

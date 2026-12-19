"""Tests for Step 5: Scorecard — measured ENTER-call accuracy.

Recorded fixtures only: hand-built closed candles with known
outcomes, mock vision providers, and an httpx MockTransport for
the OANDA ``candles_from`` shape. No live calls, no API keys, no
real model names (fixtures use "test-model").

Resolution fixtures use round prices so R is checkable by hand:
BUY entry 100, stop 98 (risk distance 2), TP1 102 (+1R),
TP2 104 (+2R). Management mirrors the app: 50% partial at TP1,
breakeven stop from the next bar, remainder to TP2.
"""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import main
import scorecard
from feed import Candle, OandaFeed
from repositories import MemoryRepository
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    ScorecardStore,
    StrategyStore,
    TradePlanStore,
)
from test_structured_analysis import BUY, PNG_1X1, buy, buy_with_trade
from vision_mock import MockVisionProvider

CALL_AT = "2026-12-14T10:07:00+00:00"  # Monday, London session
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def make_call(**overrides):
    fields = {
        "analysis_id": "analysis-1",
        "called_at": CALL_AT,
        "status": "ENTER_BUY",
        "direction": "BUY",
        "instrument": "EUR/USD",
        "timeframe": "15M",
        "entry": 100.0,
        "stop_loss": 98.0,
        "take_profits": [102.0, 104.0],
        "strategy_keys": ["ict"],
        "strategy_name": "Default plan",
        "plan_id": "default",
        "primary_provider": "mock",
        "primary_model": "test-model",
        "second_provider": None,
        "second_model": None,
        "second_agreed": None,
        "htf_bias": "bullish",
        "ltf_bias": "bullish",
        "structure_source": "oanda",
    }
    fields.update(overrides)
    return scorecard.build_call(**fields)


def bar(index, open_, high, low, close, *, complete=True):
    """M15 bar opening 10:15 + index*15m on the call day."""
    opened = datetime(2026, 12, 14, 10, 15, tzinfo=timezone.utc)
    opened += timedelta(minutes=15 * index)
    return Candle(
        time=opened.isoformat(),
        open=open_, high=high, low=low, close=close,
        complete=complete,
    )


def resolve(call, candles, **kwargs):
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("source", "oanda")
    kwargs.setdefault("history_complete_from_call", True)
    return scorecard.resolve_call(call, candles, **kwargs)


# ----------------------------------------------------------------------
# Capture
# ----------------------------------------------------------------------


def test_build_call_captures_slice_fields():
    call = make_call(
        strategy_keys=["ict", "smc"],
        second_provider="mock2",
        second_model="test-model-2",
        second_agreed=True,
    )
    assert call["session"] == "London"
    assert call["strategies"] == ["ict", "smc"]
    assert call["tp1"] == 102.0 and call["tp2"] == 104.0
    assert call["htf_ltf_aligned"] is True
    assert call["second_agreed"] is True
    assert call["resolution_timeframe"] == "15M"
    assert call["resolution_status"] == "unresolved"
    assert call["expiry_bars"] == scorecard.DEFAULT_EXPIRY_BARS


def test_build_call_drops_malformed_tp2_and_unknown_alignment():
    call = make_call(
        take_profits=[102.0, 101.0],  # TP2 not beyond TP1
        htf_bias="neutral",
        ltf_bias=None,
    )
    assert call["tp2"] is None
    assert call["htf_ltf_aligned"] is None
    against = make_call(ltf_bias="bearish")
    assert against["htf_ltf_aligned"] is False


def test_expiry_bars_env(monkeypatch):
    monkeypatch.setenv("SCORECARD_EXPIRY_BARS", "40")
    assert scorecard.expiry_bars_from_env() == 40
    assert make_call()["expiry_bars"] == 40
    monkeypatch.setenv("SCORECARD_EXPIRY_BARS", "nonsense")
    assert scorecard.expiry_bars_from_env() == 100
    monkeypatch.setenv("SCORECARD_EXPIRY_BARS", "0")
    assert scorecard.expiry_bars_from_env() == 100


def test_store_dedupes_by_analysis_and_persists():
    repo = MemoryRepository()
    store = ScorecardStore(repo=repo)
    first = store.record(make_call())
    again = store.record(make_call())
    assert again["id"] == first["id"]
    assert len(store.list()) == 1
    assert store.unresolved()[0]["id"] == first["id"]
    updated = resolve(first, [bar(0, 100, 100.5, 97.5, 98.5)])
    store.update(updated)
    reloaded = ScorecardStore(repo=repo)
    assert reloaded.get(first["id"])["outcome"] == "sl"
    assert reloaded.unresolved() == []


# ----------------------------------------------------------------------
# Resolution paths
# ----------------------------------------------------------------------


def test_tp2_path_records_r_and_time():
    out = resolve(make_call(), [
        bar(0, 100, 101, 99.5, 100.8),   # quiet
        bar(1, 100.8, 102.4, 100.5, 102.1),  # TP1 partial
        bar(2, 102.1, 104.3, 101.5, 104.1),  # TP2
    ])
    assert out["resolution_status"] == "resolved"
    assert out["outcome"] == "tp2"
    assert out["first_hit"] == "tp1"
    assert out["hit_tp1"] is True
    # 0.5 * 1R (TP1) + 0.5 * 2R (TP2)
    assert out["outcome_r"] == 1.5
    assert out["bars_to_resolution"] == 3
    assert out["resolved_at"] == "2026-12-14T11:00:00+00:00"
    assert out["resolution_seconds"] == 53 * 60
    assert out["resolution_source"] == "oanda"


def test_tp1_then_breakeven_stop_path():
    out = resolve(make_call(), [
        bar(0, 100, 102.4, 99.5, 102.1),  # TP1 partial
        bar(1, 102.1, 102.8, 99.8, 100.4),  # dips to breakeven
    ])
    assert out["outcome"] == "tp1_then_stop"
    assert out["first_hit"] == "tp1"
    assert out["hit_tp1"] is True
    # 0.5 * 1R banked, remainder out at entry for 0R.
    assert out["outcome_r"] == 0.5
    assert out["exit_price"] == 100.0


def test_sl_first_is_minus_1r():
    out = resolve(make_call(), [bar(0, 100, 100.6, 97.9, 98.4)])
    assert out["outcome"] == "sl"
    assert out["first_hit"] == "sl"
    assert out["hit_tp1"] is False
    assert out["outcome_r"] == -1.0


def test_same_bar_tp_and_sl_resolves_pessimistically():
    # One bar touches TP2 (104) and the stop (98): stop first.
    out = resolve(make_call(), [bar(0, 100, 105, 97, 103)])
    assert out["outcome"] == "sl"
    assert out["first_hit"] == "sl"
    assert out["outcome_r"] == -1.0


def test_same_bar_tp2_and_breakeven_after_partial_is_pessimistic():
    out = resolve(make_call(), [
        bar(0, 100, 102.4, 99.5, 102.1),   # TP1 partial
        bar(1, 102.1, 104.5, 99.9, 103.0),  # TP2 and breakeven
    ])
    assert out["outcome"] == "tp1_then_stop"
    assert out["outcome_r"] == 0.5


def test_single_target_tp1_is_full_exit():
    out = resolve(
        make_call(take_profits=[102.0]),
        [bar(0, 100, 102.4, 99.5, 102.1)],
    )
    assert out["outcome"] == "tp1"
    assert out["outcome_r"] == 1.0


def test_sell_symmetry():
    sell = make_call(
        status="ENTER_SELL", direction="SELL",
        entry=100.0, stop_loss=102.0, take_profits=[98.0, 96.0],
        htf_bias="bearish", ltf_bias="bearish",
    )
    out = resolve(sell, [
        bar(0, 100, 100.5, 97.6, 97.9),   # TP1 partial
        bar(1, 97.9, 98.5, 95.7, 95.9),   # TP2
    ])
    assert out["outcome"] == "tp2"
    assert out["outcome_r"] == 1.5
    stopped = resolve(sell, [bar(0, 100, 102.4, 99.4, 101.8)])
    assert stopped["outcome"] == "sl"
    assert stopped["outcome_r"] == -1.0
    same_bar = resolve(sell, [bar(0, 100, 103, 95, 97)])
    assert same_bar["outcome"] == "sl"  # pessimistic


# ----------------------------------------------------------------------
# Gaps
# ----------------------------------------------------------------------


def test_gap_through_stop_exits_at_open_worse_than_1r():
    # Opens at 96, through entry (100) and stop (98): exit at open.
    out = resolve(make_call(), [bar(0, 96, 97, 95.5, 96.5)])
    assert out["outcome"] == "sl"
    assert out["exit_price"] == 96.0
    assert out["outcome_r"] == -2.0


def test_gap_through_targets_fills_at_open():
    # Opens at 105, beyond TP1 and TP2: whole position out at 105.
    out = resolve(make_call(), [bar(0, 105, 105.5, 104.5, 105.2)])
    assert out["outcome"] == "tp2"
    assert out["outcome_r"] == 2.5


def test_gap_through_tp1_only_banks_partial_at_open():
    out = resolve(make_call(), [
        bar(0, 103, 103.4, 102.5, 103.1),  # partial fills at 103
        bar(1, 103.1, 104.3, 102.6, 104.1),  # TP2 at 104
    ])
    assert out["outcome"] == "tp2"
    # 0.5 * 1.5R + 0.5 * 2R
    assert out["outcome_r"] == 1.75


def test_gap_through_breakeven_after_partial():
    out = resolve(make_call(), [
        bar(0, 100, 102.4, 99.5, 102.1),  # TP1 partial
        bar(1, 99, 99.5, 98.6, 99.2),      # gaps below breakeven
    ])
    assert out["outcome"] == "tp1_then_stop"
    assert out["exit_price"] == 99.0
    # 0.5R banked + 0.5 * -0.5R remainder
    assert out["outcome_r"] == 0.25


# ----------------------------------------------------------------------
# Expiry / unresolved honesty
# ----------------------------------------------------------------------


def test_expiry_after_n_bars():
    call = make_call(expiry_bars=3)
    quiet = [bar(i, 100, 101, 99, 100.5) for i in range(3)]
    out = resolve(call, quiet)
    assert out["resolution_status"] == "expired"
    assert out["outcome"] == "expired_open"
    assert out["outcome_r"] is None
    assert out["bars_scanned"] == 3
    # Two bars is not expiry yet.
    waiting = resolve(call, quiet[:2])
    assert waiting["resolution_status"] == "unresolved"
    assert "2/3 bars" in waiting["unresolved_reason"]


def test_expiry_after_partial_records_realised_but_unresolved_r():
    call = make_call(expiry_bars=2)
    out = resolve(call, [
        bar(0, 100, 102.4, 100.5, 102.1),  # TP1 partial
        bar(1, 102.1, 103, 101, 102.5),     # neither TP2 nor BE
    ])
    assert out["resolution_status"] == "expired"
    assert out["hit_tp1"] is True
    assert out["realised_partial_r"] == 0.5
    assert out["outcome_r"] is None


def test_unresolved_when_candles_missing():
    out = resolve(make_call(), [])
    assert out["resolution_status"] == "unresolved"
    assert "no closed" in out["unresolved_reason"]
    assert out["outcome"] is None and out["outcome_r"] is None


def test_incomplete_and_forming_and_precall_bars_excluded():
    # Bar opening before the call touches TP2 — must not count.
    precall = Candle(
        time="2026-12-14T10:00:00+00:00",
        open=100, high=105, low=99, close=104, complete=True,
    )
    incomplete = bar(0, 100, 105, 99, 104, complete=False)
    out = resolve(make_call(), [precall, incomplete])
    assert out["resolution_status"] == "unresolved"
    # A bar that has not closed by `now` does not count either.
    forming_now = datetime(2026, 12, 14, 10, 20, tzinfo=timezone.utc)
    out = resolve(
        make_call(), [bar(0, 100, 105, 99, 104)], now=forming_now
    )
    assert out["resolution_status"] == "unresolved"


def test_missing_history_stays_unresolved_unless_complete():
    late = [bar(8, 100, 100.5, 97.5, 98.5)]  # opens 12:15
    out = resolve(
        make_call(), late, history_complete_from_call=False
    )
    assert out["resolution_status"] == "unresolved"
    assert "does not reach back" in out["unresolved_reason"]
    # The same series from a from-the-call fetch is complete
    # (e.g. weekend gap): it resolves.
    out = resolve(make_call(), late, history_complete_from_call=True)
    assert out["outcome"] == "sl"


def test_unsupported_timeframe_unresolved_with_reason():
    out = resolve(make_call(timeframe="2H"), [bar(0, 100, 105, 99, 104)])
    assert out["resolution_status"] == "unresolved"
    assert "unsupported resolution timeframe" in out["unresolved_reason"]


def test_already_resolved_call_unchanged():
    out = resolve(make_call(), [bar(0, 100, 100.5, 97.5, 98.5)])
    again = resolve(out, [bar(1, 98, 110, 97, 109)])
    assert again["outcome"] == "sl"
    assert again["outcome_r"] == -1.0


# ----------------------------------------------------------------------
# Slicing maths
# ----------------------------------------------------------------------


def _fixture_call(outcome, outcome_r, **overrides):
    call = make_call(**overrides)
    if outcome in scorecard.RESOLVED_OUTCOMES:
        call["resolution_status"] = "resolved"
        call["outcome"] = outcome
        call["outcome_r"] = outcome_r
        call["hit_tp1"] = outcome in scorecard.HIT_OUTCOMES
    elif outcome == "expired_open":
        call["resolution_status"] = "expired"
        call["outcome"] = outcome
    return call


def test_slicing_maths_and_denominator():
    calls = (
        [_fixture_call("tp2", 1.5) for _ in range(10)]
        + [_fixture_call("tp1_then_stop", 0.5) for _ in range(5)]
        + [_fixture_call("sl", -1.0) for _ in range(15)]
        + [_fixture_call("expired_open", None) for _ in range(4)]
        + [_fixture_call(None, None) for _ in range(6)]
    )
    summary = scorecard.summarize(calls)
    overall = summary["overall"]
    assert overall["calls"] == 40
    assert overall["resolved"] == 30
    assert overall["expired"] == 4
    assert overall["unresolved"] == 6
    # Denominator is resolved only: 15 hits / 30, not / 40.
    assert overall["hits"] == 15
    assert overall["hit_rate"] == 0.5
    # Expectancy: (10*1.5 + 5*0.5 - 15*1.0) / 30 = 2.5/30.
    assert overall["expectancy_r"] == pytest.approx(2.5 / 30, abs=1e-4)
    assert overall["sample_size"] == 30
    assert overall["too_few_to_judge"] is False
    interval = overall["hit_rate_wilson_95"]
    assert interval["low"] < 0.5 < interval["high"]
    assert summary["outcome_counts"]["sl"] == 15


def test_too_few_label_and_slice_keys():
    calls = [
        _fixture_call(
            "tp2", 1.5, strategy_keys=["ict", "smc"],
            second_agreed=True,
        ),
        _fixture_call("sl", -1.0, strategy_keys=["ict"],
                      htf_bias="bearish"),
        _fixture_call(None, None, instrument="GBP/USD",
                      strategy_keys=["wyckoff"],
                      primary_model=None, primary_provider=None),
    ]
    summary = scorecard.summarize(calls)
    assert summary["overall"]["too_few_to_judge"] is True
    assert summary["overall"]["sample_label"] == "too few to judge"
    # A call counts under every selected strategy.
    assert summary["by_strategy"]["ict"]["calls"] == 2
    assert summary["by_strategy"]["smc"]["calls"] == 1
    assert summary["by_strategy"]["smc"]["hit_rate"] == 1.0
    assert summary["by_second_model"]["second model agreed"]["calls"] == 1
    assert summary["by_second_model"][
        "single model (no second opinion)"]["calls"] == 2
    assert summary["by_htf_ltf_alignment"][
        "HTF and LTF aligned"]["calls"] == 2
    assert summary["by_htf_ltf_alignment"][
        "HTF/LTF not aligned"]["calls"] == 1
    assert summary["by_instrument"]["GBP/USD"]["unresolved"] == 1
    assert summary["by_model"]["unknown provider/unknown model"][
        "calls"] == 1
    assert summary["by_session"]["London"]["calls"] == 3
    # No resolved calls in a slice: no invented rate.
    assert summary["by_instrument"]["GBP/USD"]["hit_rate"] is None
    assert summary["by_instrument"]["GBP/USD"]["expectancy_r"] is None


def test_wilson_interval_widens_for_small_samples():
    small = scorecard.wilson_interval(1, 1)
    large = scorecard.wilson_interval(50, 100)
    assert small[1] - small[0] > large[1] - large[0]
    assert scorecard.wilson_interval(0, 0) is None


# ----------------------------------------------------------------------
# OANDA candles_from fixture
# ----------------------------------------------------------------------


def test_oanda_candles_from_shape():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"candles": [
            {"time": "2026-12-14T10:15:00.000000000Z", "volume": 10,
             "complete": True,
             "mid": {"o": "1.0850", "h": "1.0860",
                     "l": "1.0840", "c": "1.0855"}},
            {"time": "2026-12-14T10:30:00.000000000Z", "volume": 5,
             "complete": False,
             "mid": {"o": "1.0855", "h": "1.0865",
                     "l": "1.0850", "c": "1.0860"}},
        ]})

    feed = OandaFeed(
        api_key="fixture-token", account_id="101-001-0000000-001",
        transport=httpx.MockTransport(handler), sleep=lambda _: None,
    )
    candles = feed.candles_from(
        "EUR/USD", "15M", "2026-12-14T10:07:00+00:00", 100
    )
    assert len(candles) == 1  # incomplete bar dropped
    assert candles[0].close == 1.0855
    assert "from=2026-12-14" in seen["url"]
    assert "granularity=M15" in seen["url"]
    assert "count=100" in seen["url"]


def test_oanda_candles_from_empty_is_not_an_error():
    feed = OandaFeed(
        api_key="fixture-token", account_id="101-001-0000000-001",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"candles": []})
        ),
        sleep=lambda _: None,
    )
    assert feed.candles_from("EUR/USD", "15M", CALL_AT, 10) == []


# ----------------------------------------------------------------------
# API: capture + endpoints
# ----------------------------------------------------------------------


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
        "scorecard": ScorecardStore(repo=MemoryRepository()),
    }
    reading = buy_with_trade(take_profits=[1.089, 1.093])
    reading["timeframe_bias"] = [
        {"timeframe": "15M", "bias": "bullish", "reason": "HTF up"},
        {"timeframe": "5M", "bias": "bullish", "reason": "LTF up"},
    ]
    provider = MockVisionProvider(reading)
    overrides = {
        main.get_store: lambda: stores["strategies"],
        main.get_analysis_store: lambda: stores["analyses"],
        main.get_notification_store: lambda: stores["notifications"],
        main.get_journal_store: lambda: stores["journal"],
        main.get_trade_plan_store: lambda: stores["trade_plans"],
        main.get_monitoring_store: lambda: stores["sessions"],
        main.get_scorecard_store: lambda: stores["scorecard"],
        main.get_vision_provider_dep: lambda: provider,
        main.get_second_vision_provider_dep: lambda: (None, None),
        main.get_oanda_feed_dep: lambda: None,
    }
    main.app.dependency_overrides.update(overrides)
    with TestClient(main.app) as client:
        yield {"client": client, "provider": provider, **stores}
    for dep in overrides:
        main.app.dependency_overrides.pop(dep, None)


def post_chart(env):
    return env["client"].post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
    )


def test_enter_call_captured_and_scorecard_unresolved_without_feed(env):
    resp = post_chart(env)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ENTER_BUY"
    assert body["scorecard_call_id"]
    calls = env["scorecard"].list()
    assert len(calls) == 1
    call = calls[0]
    assert call["analysis_id"] == body["id"]
    assert call["instrument"] == "EUR/USD"
    assert call["entry"] == 1.085
    assert call["tp1"] == 1.089 and call["tp2"] == 1.093
    assert call["strategies"] == ["ict", "smc"]
    assert call["primary_model"] == "test-model"
    assert call["second_agreed"] is None
    assert call["htf_ltf_aligned"] is True
    assert call["resolution_status"] == "unresolved"

    resp = env["client"].get("/scorecard")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["overall"]["calls"] == 1
    assert payload["overall"]["unresolved"] == 1
    assert payload["overall"]["hit_rate"] is None
    assert payload["overall"]["sample_label"] == "too few to judge"
    # Honest reason: no OANDA configured, no bridge candles.
    assert "OANDA_API_KEY" in payload["calls"][0]["unresolved_reason"]
    assert payload["resolution_attempt"]["errors"]


def test_wait_call_not_captured(env):
    env["provider"]._reading = buy(
        status="WAIT", direction="NONE", trade=None,
        waiting_for=["sweep"], spoken_instruction="Wait.",
    )
    resp = post_chart(env)
    assert resp.status_code == 200
    assert resp.json()["scorecard_call_id"] is None
    assert env["scorecard"].list() == []


def backdate_call(env, days=2):
    """Move the captured call into the past so closed bars exist."""
    call = dict(env["scorecard"].list()[0])
    past = datetime.now(timezone.utc) - timedelta(days=days)
    call["called_at"] = past.isoformat()
    call["created_at"] = past.isoformat()
    env["scorecard"].update(call)
    return call


def test_bridge_candles_resolve_via_post(env):
    post_chart(env)
    call = backdate_call(env)
    called = scorecard.parse_time(call["called_at"])
    # Bridge payload starting before the call, then bars that hit
    # TP1 (1.089) and TP2 (1.093) on 15M.
    start = called - timedelta(hours=2)
    candles = []
    for i in range(8):
        opened = start + timedelta(minutes=15 * i)
        candles.append({
            "time": opened.isoformat(),
            "open": 1.085, "high": 1.086, "low": 1.084,
            "close": 1.0855,
        })
    for i, (high, close) in enumerate([(1.0895, 1.0892),
                                       (1.0935, 1.0932)]):
        opened = called + timedelta(minutes=15 * (i + 1))
        # Align to a bar opening after the call.
        opened = opened.replace(second=0, microsecond=0)
        candles.append({
            "time": opened.isoformat(),
            "open": 1.086, "high": high, "low": 1.0855,
            "close": close,
        })
    payload = json.dumps({
        "symbol": "EURUSD", "timeframe": "M15", "candles": candles,
    })
    resp = env["client"].post(
        "/scorecard/resolve", json={"candles_json": payload}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["resolution_attempt"]["source"] == "mt5_bridge"
    assert body["resolution_attempt"]["resolved"] == 1
    resolved = body["calls"][0]
    assert resolved["outcome"] == "tp2"
    assert resolved["resolution_source"] == "mt5_bridge"
    assert body["overall"]["hit_rate"] == 1.0
    assert body["overall"]["sample_label"] == "too few to judge"


def test_bridge_malformed_payload_422(env):
    resp = env["client"].post(
        "/scorecard/resolve", json={"candles_json": "{not json"}
    )
    assert resp.status_code == 422


class FixtureOandaFeed:
    """candles_from returns recorded bars after the call."""

    def __init__(self, call):
        self.call = call
        self.requests = []

    def candles_from(self, instrument, timeframe, from_time, count):
        self.requests.append((instrument, timeframe, from_time, count))
        called = scorecard.parse_time(self.call["called_at"])
        bars = []
        for i, low in enumerate([1.084, 1.0825]):
            opened = (called + timedelta(minutes=15 * (i + 1))).replace(
                second=0, microsecond=0
            )
            bars.append(Candle(
                time=opened.isoformat(), open=1.085, high=1.086,
                low=low, close=1.0835, complete=True,
            ))
        return bars


def test_oanda_resolution_on_scorecard_load(env):
    post_chart(env)
    call = backdate_call(env)
    feed = FixtureOandaFeed(call)
    main.app.dependency_overrides[main.get_oanda_feed_dep] = (
        lambda: feed
    )
    resp = env["client"].get("/scorecard")
    assert resp.status_code == 200
    body = resp.json()
    assert feed.requests[0][0] == "EUR/USD"
    assert body["resolution_attempt"]["resolved"] == 1
    resolved = body["calls"][0]
    assert resolved["outcome"] == "sl"  # low 1.0825 through 1.083
    assert resolved["outcome_r"] == -1.0
    assert resolved["resolution_source"] == "oanda"
    assert body["overall"]["hit_rate"] == 0.0

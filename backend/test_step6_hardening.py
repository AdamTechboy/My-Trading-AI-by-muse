"""Step 6 tests: trailing stop + hardening. Fixtures only."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
import monitoring
from analysis import apply_hard_guards, daily_loss_status, day_totals
from backtest import _OpenTrade, _manage_bar
from feed import Candle
from hardening import SlidingWindowLimiter, docs_enabled
from models import DEFAULT_PLAN, MonitoringSession, MonitoringState
from repositories import MemoryRepository
from scorecard import resolve_call
from store import SafetyStore
from trailing import format_price, trailed_stop

PIP = 0.0001


def candle(o, h, l, c, t="2026-12-19T10:00:00+00:00"):
    return Candle(time=t, open=o, high=h, low=l, close=c, complete=True)


# BUY series: TP1 (1.089) hit bar 2, pullback swing low 1.0875 at
# bar 5 confirmed at bar 7, trailed stop 1.0873, hit bar 7.
BUY_BARS = [
    (1.0850, 1.0860, 1.0845, 1.0855),
    (1.0855, 1.0870, 1.0850, 1.0865),
    (1.0865, 1.0895, 1.0860, 1.0890),
    (1.0890, 1.0892, 1.0884, 1.0888),
    (1.0888, 1.0890, 1.0880, 1.0884),
    (1.0884, 1.0886, 1.0875, 1.0882),
    (1.0882, 1.0894, 1.0882, 1.0892),
    (1.0892, 1.0902, 1.0886, 1.0900),
    (1.0900, 1.0901, 1.0872, 1.0874),
]


def buy_candles(upto=None):
    base = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    bars = BUY_BARS if upto is None else BUY_BARS[: upto + 1]
    return [
        candle(o, h, l, c, (base + timedelta(minutes=15 * i)).isoformat())
        for i, (o, h, l, c) in enumerate(bars)
    ]


def sell_candles(upto=None):
    # Mirror of BUY_BARS around 1.085: entry 1.085, TP1 1.081,
    # swing high 1.0825, trailed stop 1.0827.
    base = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    bars = BUY_BARS if upto is None else BUY_BARS[: upto + 1]
    return [
        candle(
            2 * 1.085 - o, 2 * 1.085 - l, 2 * 1.085 - h, 2 * 1.085 - c,
            (base + timedelta(minutes=15 * i)).isoformat(),
        )
        for i, (o, h, l, c) in enumerate(bars)
    ]


@pytest.fixture()
def client():
    with TestClient(main.app) as test_client:
        yield test_client


# ---------------------------------------------------------------- trailing

def test_trailed_stop_buy_behind_swing_low_with_buffer():
    proposal = trailed_stop(
        direction="BUY", current_stop=1.0850,
        candles=buy_candles(7), pip_size=PIP,
    )
    assert proposal is not None
    assert proposal.swing_price == 1.0875
    assert proposal.stop == pytest.approx(1.0873)  # swing - 2 pips


def test_trailed_stop_sell_symmetry():
    proposal = trailed_stop(
        direction="SELL", current_stop=1.0850,
        candles=sell_candles(7), pip_size=PIP,
    )
    assert proposal is not None
    assert proposal.swing_price == pytest.approx(1.0825)
    assert proposal.stop == pytest.approx(1.0827)  # swing + 2 pips


def test_trailed_stop_never_loosens_and_needs_candles():
    assert trailed_stop(
        direction="BUY", current_stop=1.0880,
        candles=buy_candles(7), pip_size=PIP,
    ) is None  # candidate 1.0873 would loosen
    assert trailed_stop(
        direction="BUY", current_stop=1.0850, candles=[], pip_size=PIP
    ) is None


def test_format_price_matches_frontend_precision():
    assert format_price(1.0873, "EUR/USD") == "1.08730"
    assert format_price(155.123, "USD/JPY") == "155.123"
    assert format_price(2650.5, "XAU/USD") == "2650.50"
    assert format_price(39000, "US30") == "39000.00"


def _managing_session(direction="BUY"):
    sign = 1 if direction == "BUY" else -1
    entry = 1.0850
    return MonitoringSession(
        id="s1", created_at="2026-12-19T10:00:00+00:00",
        updated_at="2026-12-19T10:00:00+00:00",
        strategy_id=DEFAULT_PLAN.id, strategy_name=DEFAULT_PLAN.name,
        instrument="EUR/USD", timeframe="15M",
        feed_mode="simulated", feed_label="simulated",
        state=MonitoringState.MANAGING,
        trade={
            "direction": direction, "entry": entry,
            "stop_loss": entry, "original_stop_loss": entry - sign * 0.002,
            "take_profit": entry + sign * 0.004,
            "take_profit_2": entry + sign * 0.006,
            "invalidation": entry - sign * 0.002,
            "breakeven_trigger": entry + sign * 0.002,
            "partial_target": entry + sign * 0.004,
            "partial_percent": 50.0, "risk_pips": 20.0,
            "risk_reward_ratio": 2.0, "partial_taken": True,
            "breakeven_moved": True,
        },
        last_price=1.0900 if direction == "BUY" else 1.0800,
    )


def test_monitor_move_sl_exact_price_after_tp1():
    session = _managing_session()
    updated = monitoring.advance(
        session, DEFAULT_PLAN,
        monitoring.TickObservation(
            price=1.0900, candles=buy_candles(7),
            candle_source="OANDA candles",
        ),
    )
    assert updated.trade["stop_loss"] == pytest.approx(1.0873)
    instruction = updated.instruction_log[-1].instruction
    assert "MOVE_SL" in instruction and "1.08730" in instruction
    assert "never moves it for you" in instruction


def test_monitor_no_candles_keeps_stop_and_says_so():
    session = _managing_session()
    updated = monitoring.advance(
        session, DEFAULT_PLAN,
        monitoring.TickObservation(price=1.0900),
    )
    assert updated.trade["stop_loss"] == 1.0850
    assert "trailing stop unavailable" in (
        updated.instruction_log[-1].instruction
    )


def test_monitor_trailed_stop_exit_outcome_vs_original_risk():
    session = _managing_session()
    session.trade["stop_loss"] = 1.0873
    updated = monitoring.advance(
        session, DEFAULT_PLAN,
        monitoring.TickObservation(price=1.0873, candles=buy_candles(8)),
    )
    assert updated.state is MonitoringState.EXITED
    # (1.0873-1.085)/0.002 = +1.15R remainder, not inflated.
    assert updated.outcome_r == pytest.approx(1.15)


def test_backtest_trailing_and_gap_and_parity_with_monitor():
    trade = _OpenTrade(
        direction="BUY", entry=1.0850, stop_loss=1.0830,
        take_profit=1.0890, invalidation=1.0830, risk_pips=20.0,
        risk_reward_ratio=2.0, risk_amount=100.0,
        position_size_lots=0.5, entry_bar=0, entry_time="t0",
        signal_bar=0, conditions=[], partial_taken=True,
        breakeven_moved=True, current_stop_loss=1.0850,
    )
    candles = buy_candles(7)
    reason, _ = _manage_bar(
        trade, candles[7], 7, PIP, history=candles
    )
    assert reason is None
    assert trade.current_stop_loss == pytest.approx(1.0873)
    assert trade.stop_path[-1]["stop"] == pytest.approx(1.0873)
    # Gap through the trailed stop exits at the open.
    gap = candle(1.0860, 1.0862, 1.0858, 1.0860)
    reason, exit_price = _manage_bar(trade, gap, 8, PIP, history=candles)
    assert reason == "stop_loss"
    assert exit_price == pytest.approx(1.0860)


def test_scorecard_trailing_resolution_r():
    call = {
        "direction": "BUY", "entry": 1.0850, "stop_loss": 1.0830,
        "tp1": 1.0890, "tp2": 1.0910, "instrument": "EUR/USD",
        "called_at": "2026-12-19T10:00:00+00:00",
        "resolution_timeframe": "15M", "expiry_bars": 100,
        "resolution_status": "unresolved",
    }
    now = datetime(2026, 12, 19, 13, 0, tzinfo=timezone.utc)
    resolved = resolve_call(
        call, buy_candles(), now=now, history_complete_from_call=True
    )
    assert resolved["outcome"] == "tp1_then_stop"
    assert resolved["exit_price"] == pytest.approx(1.0873)
    # 0.5*2R partial + 0.5*1.15R remainder.
    assert resolved["outcome_r"] == pytest.approx(1.575)
    assert [p["stop"] for p in resolved["stop_path"]] == [
        pytest.approx(1.0850), pytest.approx(1.0873)
    ]


def test_scorecard_same_bar_tp1_and_stop_pessimistic():
    bars = buy_candles(1) + [
        candle(1.0865, 1.0895, 1.0829, 1.0890,
               "2026-12-19T10:30:00+00:00")
    ]
    call = {
        "direction": "BUY", "entry": 1.0850, "stop_loss": 1.0830,
        "tp1": 1.0890, "tp2": 1.0910, "instrument": "EUR/USD",
        "called_at": "2026-12-19T10:00:00+00:00",
        "resolution_timeframe": "15M", "expiry_bars": 100,
        "resolution_status": "unresolved",
    }
    resolved = resolve_call(
        call, bars,
        now=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc),
        history_complete_from_call=True,
    )
    assert resolved["outcome"] == "sl"
    assert resolved["outcome_r"] == pytest.approx(-1.0)


# ---------------------------------------------------------------- kill switch

def test_kill_switch_env_overrides_ui(client, monkeypatch):
    monkeypatch.setenv("TRADING_KILL_SWITCH", "true")
    resp = client.post("/safety/kill-switch", json={"enabled": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["kill_switch"] is True
    assert body["kill_switch_source"] == "env"
    assert body["kill_switch_env_forced"] is True


def test_kill_switch_ui_toggle_persists_in_store():
    repo = MemoryRepository()
    SafetyStore(repo=repo).set_kill_switch_ui(True)
    # New store over same repo = restart: still on.
    assert SafetyStore(repo=repo).kill_switch_ui() is True


def test_kill_switch_blocks_enter_and_get_ready_not_management():
    for status in ("ENTER_BUY", "GET_READY"):
        final, reasons = apply_hard_guards(
            status=status, direction="BUY", engine_approved=True,
            highest_bias="bullish", trades_today=0, daily_net_r=0.0,
            plan=DEFAULT_PLAN, open_trade=None,
            kill_switch_reason="STOP TRADING — kill switch on",
        )
        assert final == "STOP_TRADING"
        assert any("kill switch" in r for r in reasons)
    final, _ = apply_hard_guards(
        status="MOVE_SL", direction="BUY", engine_approved=True,
        highest_bias="bullish", trades_today=0, daily_net_r=0.0,
        plan=DEFAULT_PLAN, open_trade={"direction": "BUY"},
        kill_switch_reason="STOP TRADING — kill switch on",
    )
    assert final == "MOVE_SL"


def test_kill_switch_monitor_blocks_setup_not_management():
    watching = _managing_session()
    watching.state = MonitoringState.WAITING
    updated = monitoring.advance(
        watching, DEFAULT_PLAN,
        monitoring.TickObservation(price=1.0850),
        kill_switch_reason="STOP TRADING — kill switch on",
    )
    assert updated.state is MonitoringState.WATCHING
    assert "STOP TRADING" in updated.instruction_log[-1].instruction
    # Management still emits MOVE_SL under the kill switch.
    managing = _managing_session()
    updated = monitoring.advance(
        managing, DEFAULT_PLAN,
        monitoring.TickObservation(price=1.0900, candles=buy_candles(7)),
        kill_switch_reason="STOP TRADING — kill switch on",
    )
    assert "MOVE_SL" in updated.instruction_log[-1].instruction


# ---------------------------------------------------------------- daily loss

def _journal_entry(closed_at, outcome_r, name=None):
    return {
        "strategy_name": name or DEFAULT_PLAN.name,
        "status": "closed", "closed_at": closed_at,
        "outcome_r": outcome_r,
    }


def test_daily_loss_lagos_day_boundary():
    # 23:30 UTC 19 Dec = 00:30 Lagos 20 Dec: counts on the 20th.
    entries = [_journal_entry("2026-12-19T23:30:00+00:00", -2.0)]
    trades, net = day_totals(
        entries, DEFAULT_PLAN.name, today=date(2026, 12, 19)
    )
    assert (trades, net) == (0, 0.0)
    trades, net = day_totals(
        entries, DEFAULT_PLAN.name, today=date(2026, 12, 20)
    )
    assert (trades, net) == (1, -2.0)


def test_daily_loss_at_limit_blocks_under_does_not():
    assert daily_loss_status(DEFAULT_PLAN, -1.99)["breached"] is False
    at = daily_loss_status(DEFAULT_PLAN, -2.0)
    assert at["breached"] is True
    assert "-2.0R limit" in at["reason"]
    final, reasons = apply_hard_guards(
        status="ENTER_BUY", direction="BUY", engine_approved=True,
        highest_bias="bullish", trades_today=1, daily_net_r=-2.0,
        plan=DEFAULT_PLAN, open_trade=None,
    )
    assert final == "WAIT"
    assert any("daily limit" in r for r in reasons)
    # GET_READY downgraded too (documented).
    final, _ = apply_hard_guards(
        status="GET_READY", direction="BUY", engine_approved=True,
        highest_bias="bullish", trades_today=1, daily_net_r=-2.5,
        plan=DEFAULT_PLAN, open_trade=None,
    )
    assert final == "WAIT"


# ---------------------------------------------------------------- rate limits

def test_sliding_window_limiter_and_expiry():
    limiter = SlidingWindowLimiter(window_seconds=60)
    assert limiter.check("k", 2, now=100.0) is None
    assert limiter.check("k", 2, now=101.0) is None
    retry = limiter.check("k", 2, now=102.0)
    assert retry is not None and retry > 0
    assert limiter.check("k", 2, now=161.0) is None  # window passed


def test_analysis_rate_limit_429_with_retry_after(client, monkeypatch):
    monkeypatch.setenv("ANALYSIS_RATE_LIMIT_PER_MINUTE", "2")
    codes = []
    for _ in range(3):
        resp = client.post(
            "/analysis/screenshot",
            files={"file": ("x.png", b"not-an-image", "image/png")},
        )
        codes.append(resp.status_code)
    assert codes[:2] != [429, 429]
    assert codes[2] == 429
    resp = client.post(
        "/analysis/screenshot",
        files={"file": ("x.png", b"not-an-image", "image/png")},
    )
    assert resp.headers.get("retry-after")


def test_voice_rate_limit_429(client, monkeypatch):
    monkeypatch.setenv("VOICE_RATE_LIMIT_PER_MINUTE", "1")
    client.post("/voice/speak", json={"text": "hold"})
    resp = client.post("/voice/speak", json={"text": "hold"})
    assert resp.status_code == 429


def test_login_lockout_after_5_failures(client):
    password = os.environ["APP_PASSWORD"]
    for _ in range(5):
        resp = client.post("/auth/login", json={"password": "wrong"})
        assert resp.status_code == 401
    # Even the correct password is locked out now.
    resp = client.post("/auth/login", json={"password": password})
    assert resp.status_code == 429
    assert resp.headers.get("retry-after")
    assert password not in resp.text


def test_login_lockout_persists_and_expires():
    repo = MemoryRepository()
    store = SafetyStore(repo=repo)
    for _ in range(5):
        lock = store.record_login_failure(
            max_failures=5, lockout_seconds=900, now_epoch=1000.0
        )
    assert lock["locked_until"] == 1900.0
    assert SafetyStore(repo=repo).login_lockout()["locked_until"] == 1900.0
    store.clear_login_failures()
    assert store.login_lockout() == {"failures": 0, "locked_until": None}


# ---------------------------------------------------------------- docs + health

def test_docs_blocked_in_production_allowed_in_dev(client, monkeypatch):
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert docs_enabled() is False
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("RENDER", raising=False)
    assert docs_enabled() is True
    assert client.get("/openapi.json").status_code == 200
    # Explicit env flag wins either way.
    monkeypatch.setenv("API_DOCS_ENABLED", "false")
    assert client.get("/docs").status_code == 404


def test_health_shape_no_secrets_degraded_not_down(client, monkeypatch):
    monkeypatch.setenv("OANDA_API_KEY", "test-secret-value-123")
    monkeypatch.setenv("OPENAI_VISION_MODEL", "test-model-name")
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] in ("ok", "degraded")
    checks = body["checks"]
    assert set(checks) == {
        "database", "auth", "feed", "calendar",
        "ai_primary", "ai_second", "kill_switch",
    }
    assert "test-secret-value-123" not in resp.text
    assert "test-model-name" not in resp.text
    assert os.environ["APP_PASSWORD"] not in resp.text

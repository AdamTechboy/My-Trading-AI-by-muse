"""Phase R3 tests: server-side session worker, events, frame, SSE.

Fixtures/mocks only — no live feed, no live AI provider. Candles are
hand-built series; the vision provider is the mock.
"""

import asyncio
import copy
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
from feed import Candle
from models import MonitoringSession, MonitoringState
from news_calendar import (
    EconomicEvent,
    FixtureCalendarProvider,
    NewsCalendarService,
)
from repositories import MemoryRepository
from routers.sessions import _sse_events, _sse_format
from session_events import active_killzones, detect_events
from session_worker import SessionLease, SessionWorker, WorkerDeps
from store import (
    AiUsageStore,
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    SafetyStore,
    ScorecardStore,
    StrategyStore,
    TradePlanStore,
)
from test_analysis import BUY_READING, PNG_1X1
from test_structure import S1, WAIT_READING
from vision import VisionProviderError
from vision_mock import MockVisionProvider

# 17:00 UTC = 12:00 New York: outside every killzone window.
NOW = datetime(2026, 12, 20, 17, 0, tzinfo=timezone.utc)


def make_deps(*, feed=None, provider=None, news_events=None, clock=None):
    repo = MemoryRepository()
    return WorkerDeps(
        store=StrategyStore(repo=repo),
        monitoring_store=MonitoringSessionStore(repo=repo),
        analysis_store=AnalysisStore(repo=repo),
        trade_plan_store=TradePlanStore(repo=repo),
        journal_store=JournalStore(repo=repo),
        notification_store=NotificationStore(repo=repo),
        scorecard_store=ScorecardStore(repo=repo),
        safety_store=SafetyStore(repo=repo),
        ai_usage_store=AiUsageStore(repo=repo),
        news_service=NewsCalendarService(
            FixtureCalendarProvider(news_events or [])
        ),
        feed=feed,
        oanda_feed=feed,
        vision_provider=provider,
        clock=clock or (lambda: NOW),
    )


def make_session(deps, **overrides):
    session = MonitoringSession(
        id=overrides.pop("id", "sess1"),
        created_at=NOW.isoformat(),
        updated_at=NOW.isoformat(),
        strategy_id="default",
        strategy_name="Default plan",
        instrument="EUR/USD",
        timeframe="15M",
        feed_mode=overrides.pop("feed_mode", "live"),
        feed_label="test",
        state=overrides.pop("state", MonitoringState.WATCHING),
        **overrides,
    )
    deps.monitoring_store.create(session.model_dump(mode="json"))
    return session


class FakeFeed:
    """Recorded-fixture feed: returns queued candle series in order."""

    def __init__(self, series_list):
        self.series_list = list(series_list)
        self.calls = 0

    def recent_candles(self, instrument, timeframe, limit=20):
        self.calls += 1
        index = min(self.calls - 1, len(self.series_list) - 1)
        return list(self.series_list[index])

    def latest_price(self, instrument):  # pragma: no cover - unused
        raise AssertionError("worker must use closed candles")


# ----------------------------------------------------------------------
# Event detectors
# ----------------------------------------------------------------------


def empty_structure(**overrides):
    base = {
        "sweeps": [], "bos_choch": [], "fair_value_gaps": [],
        "order_blocks": [],
    }
    base.update(overrides)
    return base


def detect(prev, now_structure, candles=None, **kwargs):
    return detect_events(
        previous_structure=prev,
        structure=now_structure,
        candles=candles or S1,
        instrument="EUR/USD",
        timeframe="15M",
        now=kwargs.pop("now", NOW),
        **kwargs,
    )[0]


def test_baseline_snapshot_emits_no_events():
    events = detect(None, empty_structure(
        bos_choch=[{"kind": "BOS", "direction": "BUY", "level": 1.09,
                    "bar": 6, "time": "t6", "close": 1.0902}]
    ))
    assert events == []


def test_sweep_bos_choch_fvg_formed_ob_tapped_detectors():
    prev = empty_structure(order_blocks=[{
        "direction": "bullish", "low": 1.0870, "high": 1.0885,
        "bar": 2, "time": "t2", "touches": 0, "status": "unmitigated",
    }])
    now_structure = empty_structure(
        sweeps=[{"bar": 5, "time": "t5", "level": 1.0870, "direction": "BUY"}],
        bos_choch=[
            {"kind": "BOS", "direction": "BUY", "level": 1.0900,
             "bar": 6, "time": "t6", "close": 1.0902},
            {"kind": "CHoCH", "direction": "SELL", "level": 1.0870,
             "bar": 9, "time": "t9", "close": 1.0865},
        ],
        fair_value_gaps=[{
            "direction": "bullish", "low": 1.0890, "high": 1.0898,
            "ce": 1.0894, "bar": 7, "time": "t7", "status": "open",
        }],
        order_blocks=[{
            "direction": "bullish", "low": 1.0870, "high": 1.0885,
            "bar": 2, "time": "t2", "touches": 1, "status": "mitigated",
        }],
    )
    events = detect(prev, now_structure)
    types = [e["type"] for e in events]
    assert types == [
        "liquidity_sweep", "bos", "choch", "fvg_formed",
        "order_block_tapped",
    ]
    assert all(e["qualifying"] for e in events)
    assert all(e["instrument"] == "EUR/USD" for e in events)
    assert all(e["timeframe"] == "15M" and e["reason"] for e in events)
    assert events[0]["price"] == 1.0870


def test_fvg_filled_requires_close_through_far_edge():
    fvg = {
        "direction": "bullish", "low": 1.0890, "high": 1.0898,
        "ce": 1.0894, "bar": 7, "time": "t7", "status": "open",
    }
    prev = empty_structure(fair_value_gaps=[fvg])
    # Window slide: FVG gone but close still above its low -> no fill.
    candles = [Candle("t", 1.0900, 1.0905, 1.0895, 1.0902)]
    assert detect(prev, empty_structure(), candles) == []
    # Close through the far edge -> filled, informational only.
    candles = [Candle("t", 1.0895, 1.0896, 1.0880, 1.0885)]
    events = detect(prev, empty_structure(), candles)
    assert [e["type"] for e in events] == ["fvg_filled"]
    assert events[0]["qualifying"] is False


def test_tick_volume_spike_z_score_and_label():
    candles = []
    for i in range(50):
        candles.append(Candle(
            f"t{i}", 1.0850, 1.0852, 1.0848, 1.0850,
            volume=100 + (i % 5), complete=True,
        ))
    candles.append(Candle(
        "t50", 1.0850, 1.0860, 1.0849, 1.0858, volume=400, complete=True
    ))
    events = detect(empty_structure(), empty_structure(), candles)
    spikes = [e for e in events if e["type"] == "tick_volume_spike"]
    assert len(spikes) == 1
    assert spikes[0]["details"]["label"] == "tick volume (broker)"
    assert spikes[0]["details"]["z_score"] > 2
    assert "Tick volume (broker)" in spikes[0]["reason"]
    # No volume on bars -> no event invented.
    bare = [Candle(c.time, c.open, c.high, c.low, c.close) for c in candles]
    events = detect(empty_structure(), empty_structure(), bare)
    assert not [e for e in events if e["type"] == "tick_volume_spike"]


def test_atr_expansion_detector():
    candles = []
    for i in range(28):
        spread = 0.0004 if i < 14 else 0.0020
        candles.append(Candle(
            f"t{i}", 1.0850, 1.0850 + spread / 2, 1.0850 - spread / 2,
            1.0850, complete=True,
        ))
    events = detect(empty_structure(), empty_structure(), candles)
    expansions = [e for e in events if e["type"] == "atr_expansion"]
    assert len(expansions) == 1
    assert expansions[0]["details"]["ratio"] >= 1.5


def test_killzone_start_detector():
    # 07:30 New York (EST, UTC-5 in December) = 12:30 UTC.
    now = datetime(2026, 12, 20, 12, 30, tzinfo=timezone.utc)
    assert "New York AM killzone" in active_killzones(now)
    events = detect(
        empty_structure(), empty_structure(), now=now,
        previous_killzones=[],
    )
    starts = [e for e in events if e["type"] == "killzone_start"]
    assert starts and starts[0]["qualifying"] is False
    # Already inside last poll -> no repeat.
    events = detect(
        empty_structure(), empty_structure(), now=now,
        previous_killzones=active_killzones(now),
    )
    assert not [e for e in events if e["type"] == "killzone_start"]


def test_news_approaching_detector():
    upcoming = [{
        "currency": "USD", "name": "CPI", "impact": "high",
        "starts_at_utc": (NOW + timedelta(minutes=20)).isoformat(),
    }]
    events = detect(
        empty_structure(), empty_structure(),
        news_upcoming=upcoming, previous_news_keys=[],
        news_approaching_minutes=30,
    )
    news = [e for e in events if e["type"] == "news_approaching"]
    assert len(news) == 1 and news[0]["qualifying"] is False
    assert "USD CPI" in news[0]["reason"]


# ----------------------------------------------------------------------
# Worker behaviour
# ----------------------------------------------------------------------


def test_worker_no_feed_waits_honestly():
    deps = make_deps(feed=None, provider=MockVisionProvider(WAIT_READING))
    make_session(deps)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    summary = worker.tick_once()[0]
    assert summary["status"] == "waiting_no_feed"
    stored = deps.monitoring_store.get("sess1")
    assert stored["worker"]["status"] == "waiting_no_feed"
    assert stored["events"] == []
    assert stored["last_price"] is None  # nothing fabricated


def test_worker_advances_from_fixture_candles_and_analyses_once():
    provider = MockVisionProvider(copy.deepcopy(WAIT_READING))
    feed = FakeFeed([S1[:6], S1])  # baseline, then BOS/FVG form
    deps = make_deps(feed=feed, provider=provider)
    make_session(deps)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    first = worker.tick_once()[0]
    assert first["status"] == "watching"
    assert provider.calls == 0  # baseline never spends
    second = worker.tick_once()[0]
    assert second["status"] == "analysed"
    assert provider.calls == 1
    types = [e["type"] for e in second["events"]]
    assert "bos" in types
    stored = deps.monitoring_store.get("sess1")
    assert stored["worker"]["last_analysis_id"] == second["analysis_id"]
    assert stored["events"], "events persisted for SSE/browser"
    # Same candles again: no new events, no second analysis.
    third = worker.tick_once()[0]
    assert third["status"] == "watching"
    assert provider.calls == 1


def test_worker_throttle_burst_is_one_analysis():
    provider = MockVisionProvider(copy.deepcopy(WAIT_READING))
    feed = FakeFeed([S1[:6], S1, S1])
    clock = {"now": NOW}
    deps = make_deps(feed=feed, provider=provider,
                     clock=lambda: clock["now"])
    make_session(deps)
    worker = SessionWorker(lambda: deps, throttle_seconds=120)
    worker.tick_once()  # baseline
    # Pretend an analysis just ran: burst must wait, then run once.
    stored = deps.monitoring_store.get("sess1")
    stored["worker"]["last_analysis_ts"] = NOW.timestamp()
    deps.monitoring_store.update(stored)
    throttled = worker.tick_once()[0]
    assert throttled["status"] == "throttled"
    assert provider.calls == 0
    clock["now"] = NOW + timedelta(seconds=121)
    analysed = worker.tick_once()[0]
    assert analysed["status"] == "analysed"
    assert provider.calls == 1  # whole burst -> exactly one call


class FailingProvider(MockVisionProvider):
    def analyse_multi(self, images, prompt, tools=None):
        self.calls += 1
        raise VisionProviderError(
            "provider HTTP 429: credit_balance_exhausted"
        )


def test_worker_provider_429_wait_and_backoff_no_retry_storm():
    provider = FailingProvider()
    feed = FakeFeed([S1[:6], S1, S1, S1])
    clock = {"now": NOW}
    deps = make_deps(feed=feed, provider=provider,
                     clock=lambda: clock["now"])
    make_session(deps)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    worker.tick_once()
    failed = worker.tick_once()[0]
    assert failed["status"] == "wait_provider_backoff"
    assert "429" in failed["reason"]
    assert provider.calls == 1
    stored = deps.monitoring_store.get("sess1")
    assert any(
        "WAIT" in entry["instruction"]
        for entry in stored["instruction_log"]
    )
    # Immediate next cycles: backoff holds, provider untouched.
    again = worker.tick_once()[0]
    assert again["status"] in ("wait_provider_backoff", "watching")
    assert provider.calls == 1


def test_worker_kill_switch_blocks_analysis():
    provider = MockVisionProvider(copy.deepcopy(WAIT_READING))
    feed = FakeFeed([S1[:6], S1])
    deps = make_deps(feed=feed, provider=provider)
    make_session(deps)
    deps.safety_store.set_kill_switch_ui(True)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    worker.tick_once()
    summary = worker.tick_once()[0]
    assert summary["status"] == "blocked"
    assert "kill switch" in summary["reason"]
    assert provider.calls == 0


def test_worker_news_blackout_blocks_analysis():
    provider = MockVisionProvider(copy.deepcopy(WAIT_READING))
    feed = FakeFeed([S1[:6], S1])
    event = EconomicEvent(
        name="CPI", currency="USD", impact="high",
        starts_at=NOW + timedelta(minutes=10),
    )
    deps = make_deps(feed=feed, provider=provider, news_events=[event])
    session = make_session(deps, state=MonitoringState.WAITING)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    worker.tick_once()
    summary = worker.tick_once()[0]
    assert summary["status"] == "blocked"
    assert "news" in summary["reason"].lower()
    assert provider.calls == 0


def test_lease_prevents_double_process():
    deps = make_deps(feed=FakeFeed([S1]), provider=None)
    make_session(deps)
    held = SessionLease("sess1", database_url_value="")
    assert held.acquire() is True
    try:
        worker = SessionWorker(
            lambda: deps,
            throttle_seconds=0,
            lease_factory=lambda sid: SessionLease(sid, database_url_value=""),
        )
        summary = worker.tick_once()[0]
        assert summary["status"] == "skipped_lease_held"
    finally:
        held.release()
    # After release the session processes normally.
    summary = worker.tick_once()[0]
    assert summary["status"] == "watching"


def test_worker_cost_cap_wait(monkeypatch):
    monkeypatch.setenv("AI_DAILY_COST_CAP", "0.000001")
    provider = MockVisionProvider(copy.deepcopy(WAIT_READING))
    feed = FakeFeed([S1[:6], S1])
    deps = make_deps(feed=feed, provider=provider)
    make_session(deps)
    worker = SessionWorker(lambda: deps, throttle_seconds=0)
    worker.tick_once()
    summary = worker.tick_once()[0]
    assert summary["status"] == "wait_cost_cap"
    assert provider.calls == 0


# ----------------------------------------------------------------------
# Frame endpoint + deprecated wrappers + SSE (HTTP)
# ----------------------------------------------------------------------


@pytest.fixture()
def http(tmp_path):
    repo = MemoryRepository()
    stores = {
        "get_store": StrategyStore(repo=repo),
        "get_analysis_store": AnalysisStore(repo=repo),
        "get_trade_plan_store": TradePlanStore(repo=repo),
        "get_monitoring_store": MonitoringSessionStore(repo=repo),
        "get_notification_store": NotificationStore(repo=repo),
        "get_journal_store": JournalStore(repo=repo),
    }
    provider = MockVisionProvider(copy.deepcopy(BUY_READING))
    def override_for(store):
        return lambda: store

    for name, store in stores.items():
        main.app.dependency_overrides[getattr(main, name)] = override_for(store)
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    with TestClient(main.app) as client:
        yield client, provider, stores
    main.app.dependency_overrides.clear()


def create_http_session(client):
    resp = client.post("/monitoring/sessions", json={})
    assert resp.status_code == 201, resp.text
    return resp.json()["session"]


def post_frame(client, session_id, key="frame-1"):
    return client.post(
        f"/monitoring/sessions/{session_id}/frame",
        files={"files": ("frame.png", PNG_1X1, "image/png")},
        data={
            "client_timestamp": "2026-12-20T12:00:00+00:00",
            "idempotency_key": key,
        },
    )


def test_frame_endpoint_atomic_and_idempotent(http):
    client, provider, stores = http
    session = create_http_session(client)
    resp = post_frame(client, session["id"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["duplicate"] is False
    assert body["analysis"]["verdict"] == "BUY"
    assert body["session"]["state"] == "CONFIRMATION"
    assert body["transition"] == {"from": "WATCHING", "to": "CONFIRMATION"}
    assert provider.calls == 1
    log_len = len(body["session"]["instruction_log"])

    duplicate = post_frame(client, session["id"])
    assert duplicate.status_code == 200, duplicate.text
    dup = duplicate.json()
    assert dup["duplicate"] is True
    assert dup["analysis"]["id"] == body["analysis"]["id"]
    assert dup["transition"] == body["transition"]
    assert provider.calls == 1  # no double spend
    assert len(dup["session"]["instruction_log"]) == log_len


def test_frame_equivalent_to_old_two_call_path(http):
    client, provider, stores = http
    first = create_http_session(client)
    frame = post_frame(client, first["id"], key="equiv-frame").json()

    second = create_http_session(client)
    analysis = client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={
            "strategy_id": second["strategy_id"],
            "monitoring_session_id": second["id"],
        },
    )
    assert analysis.status_code == 200, analysis.text
    assert analysis.headers.get("deprecation") == "true"
    tick = client.post(
        f"/monitoring/sessions/{second['id']}/tick",
        json={"screenshot_analysis_id": analysis.json()["id"]},
    )
    assert tick.status_code == 200, tick.text
    assert tick.headers.get("deprecation") == "true"
    assert tick.json()["state"] == frame["session"]["state"]
    assert analysis.json()["verdict"] == frame["analysis"]["verdict"]
    assert analysis.json()["status"] == frame["analysis"]["status"]


def test_sse_snapshot_and_heartbeat(http):
    client, provider, stores = http
    session = create_http_session(client)
    resp = client.get(
        f"/monitoring/sessions/{session['id']}/events?snapshot_only=true"
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "event: snapshot" in resp.text
    assert session["id"] in resp.text
    assert ": heartbeat" in resp.text


def test_sse_generator_resume_and_new_events():
    repo = MemoryRepository()
    store = MonitoringSessionStore(repo=repo)
    deps = make_deps()
    deps.monitoring_store = store
    session = make_session(deps)
    raw = store.get(session.id)
    raw["events"] = [{
        "seq": 1, "type": "bos", "reason": "BOS BUY",
        "session_id": session.id,
    }]
    store.update(raw)

    async def collect():
        frames = []
        async for frame in _sse_events(
            session.id, store, last_event_id=0,
            poll_seconds=0.01, heartbeat_seconds=0.01, max_polls=2,
        ):
            frames.append(frame)
            if len(frames) == 1:
                # Worker writes a new event mid-stream.
                current = store.get(session.id)
                current["events"] = current["events"] + [{
                    "seq": 2, "type": "liquidity_sweep",
                    "reason": "sweep", "session_id": session.id,
                }]
                current["updated_at"] = "2026-12-20T12:01:00+00:00"
                store.update(current)
        return frames

    frames = asyncio.run(collect())
    joined = "".join(frames)
    assert "event: snapshot" in joined
    assert "event: session_event" in joined
    assert "liquidity_sweep" in joined
    assert "id: 2" in joined
    assert _sse_format("x", {"a": 1}, 3).startswith("id: 3\nevent: x\n")


def test_duplicate_order_block_zones_do_not_refire_tap():
    ob = {
        "direction": "bullish", "low": 1.0814, "high": 1.0815,
        "bar": 53, "time": "t53", "touches": 16, "status": "mitigated",
    }
    structure = empty_structure(order_blocks=[dict(ob), dict(ob)])
    assert detect(structure, structure) == []

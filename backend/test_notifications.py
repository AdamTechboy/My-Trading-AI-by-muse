"""Tests for Phase 5 notifications.

Notifications are created inline where the events happen — chart
analysis verdicts and monitoring ticks (CONFIRMATION, management
instructions, EXITED outcomes) — never by a separate polling job.
Also: newest-first listing, unread filter, mark-read, and the
optional webhook (not called when unconfigured; a failed delivery
never breaks the main request).

Run with:  python3 -m pytest backend/ -v
"""

import httpx
import pytest
from fastapi.testclient import TestClient

import main
import notifications as notifications_module
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)
from test_analysis import BUY_READING, INCOMPLETE_READING, PNG_1X1, post_chart
from test_monitoring import create_session, drive_to_confirmation, tick
from vision_mock import MockVisionProvider


@pytest.fixture()
def env(tmp_path):
    """A TestClient with temp stores and a BUY vision mock."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    analysis_store = AnalysisStore(
        runtime_path=tmp_path / "runtime" / "analyses.json"
    )
    trade_plan_store = TradePlanStore(
        runtime_path=tmp_path / "runtime" / "trade_plans.json"
    )
    monitoring_store = MonitoringSessionStore(
        runtime_path=tmp_path / "runtime" / "monitoring_sessions.json"
    )
    voice_store = VoiceSessionStore(
        runtime_path=tmp_path / "runtime" / "voice_sessions.json",
        audio_dir=tmp_path / "runtime" / "voice",
    )
    notification_store = NotificationStore(
        runtime_path=tmp_path / "runtime" / "notifications.json"
    )
    journal_store = JournalStore(
        runtime_path=tmp_path / "runtime" / "journal.json"
    )
    provider = MockVisionProvider(BUY_READING)
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: analysis_store
    )
    main.app.dependency_overrides[main.get_trade_plan_store] = (
        lambda: trade_plan_store
    )
    main.app.dependency_overrides[main.get_monitoring_store] = (
        lambda: monitoring_store
    )
    main.app.dependency_overrides[main.get_voice_store] = (
        lambda: voice_store
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: notification_store
    )
    main.app.dependency_overrides[main.get_journal_store] = (
        lambda: journal_store
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()


def list_notifications(client, **params):
    resp = client.get("/notifications", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()["notifications"]


def set_vision_reading(reading):
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: MockVisionProvider(reading)
    )


# ----------------------------------------------------------------------
# Analysis verdicts
# ----------------------------------------------------------------------


def test_notification_on_analysis_buy(env):
    client = env
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200, resp.text
    assert resp.json()["verdict"] == "BUY"
    items = list_notifications(client)
    assert len(items) == 1
    note = items[0]
    assert note["type"] == "analysis"
    assert "BUY" in note["title"]
    assert "1.085" in note["body"] and "1.083" in note["body"]
    assert note["analysis_id"] == resp.json()["id"]
    assert note["read"] is False
    assert note["created_at"]


def test_notification_on_analysis_no_trade(env):
    client = env
    set_vision_reading(INCOMPLETE_READING)
    resp = post_chart(client, content=PNG_1X1)
    assert resp.status_code == 200, resp.text
    assert resp.json()["verdict"] == "NO TRADE"
    items = list_notifications(client)
    assert len(items) == 1
    assert items[0]["type"] == "analysis"
    # Feature 3: the title carries the co-pilot status (WAIT here),
    # not the old "NO TRADE" label; the spoken instruction leads.
    assert items[0]["title"].startswith("WAIT — ")
    assert "market_structure_shift" in items[0]["body"]


# ----------------------------------------------------------------------
# Monitoring events
# ----------------------------------------------------------------------


def test_notification_on_confirmation_tick(env):
    client = env
    session = create_session(client)
    drive_to_confirmation(client, session["id"])
    items = list_notifications(client)
    assert len(items) == 1
    note = items[0]
    assert note["type"] == "confirmation"
    assert note["monitoring_session_id"] == session["id"]
    assert "BUY" in note["body"]
    assert "1.085" in note["body"]  # entry
    assert "1.083" in note["body"]  # stop loss
    assert "1.089" in note["body"]  # take profit


def test_notification_on_management_instruction(env):
    client = env
    session = create_session(client)
    drive_to_confirmation(client, session["id"])
    resp = client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")
    assert resp.status_code == 200, resp.text
    # Price reaches +1R (breakeven trigger 1.08700): management.
    resp = tick(client, session["id"], price=1.08700)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "MANAGING", resp.text
    items = list_notifications(client)
    assert [n["type"] for n in items] == ["management", "confirmation"]
    note = items[0]
    assert "breakeven" in note["body"].lower()
    assert "breakeven at +1R" in note["body"]


def test_notification_on_exit(env):
    client = env
    session = create_session(client)
    drive_to_confirmation(client, session["id"])
    resp = client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")
    assert resp.status_code == 200, resp.text
    # Straight to the stop loss: exit at -1.00R.
    resp = tick(client, session["id"], price=1.08300)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "EXITED", resp.text
    assert resp.json()["outcome_r"] == -1.0
    items = list_notifications(client)
    assert [n["type"] for n in items] == ["exit", "confirmation"]
    note = items[0]
    assert note["monitoring_session_id"] == session["id"]
    assert "-1.00R" in note["body"]
    assert "stop loss hit" in note["body"].lower()


def test_no_notification_on_plain_hold_tick(env):
    client = env
    session = create_session(client)
    resp = tick(client, session["id"], price=1.08500)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "WATCHING"
    assert list_notifications(client) == []
    # A waiting tick (partial conditions) is also not a notification.
    resp = tick(
        client,
        session["id"],
        price=1.08500,
        conditions=[
            {"rule": "liquidity_sweep", "passed": True, "evidence": "swept"}
        ],
        direction="BUY",
    )
    assert resp.json()["state"] == "WAITING"
    assert list_notifications(client) == []


# ----------------------------------------------------------------------
# Listing + read state
# ----------------------------------------------------------------------


def test_unread_only_and_mark_read(env):
    client = env
    session = create_session(client)
    drive_to_confirmation(client, session["id"])
    resp = client.post(f"/monitoring/sessions/{session['id']}/confirm-entry")
    assert resp.status_code == 200, resp.text
    tick(client, session["id"], price=1.08700)  # management
    tick(client, session["id"], price=1.08300)  # exit (breakeven stop)
    assert len(list_notifications(client)) == 3
    assert len(list_notifications(client, unread_only=1)) == 3
    newest = list_notifications(client)[0]
    resp = client.post(f"/notifications/{newest['id']}/read")
    assert resp.status_code == 200, resp.text
    assert resp.json()["read"] is True
    assert len(list_notifications(client, unread_only=1)) == 2
    resp = client.post("/notifications/read-all")
    assert resp.status_code == 200, resp.text
    assert resp.json()["marked_read"] == 2
    assert list_notifications(client, unread_only=1) == []
    # Reading a missing notification is a 404.
    resp = client.post("/notifications/nope/read")
    assert resp.status_code == 404, resp.text


# ----------------------------------------------------------------------
# Webhook
# ----------------------------------------------------------------------


def test_webhook_not_called_when_unconfigured(env, monkeypatch):
    client = env
    fake = _FakeClient()
    monkeypatch.setattr(
        notifications_module.httpx, "Client", lambda *a, **k: fake
    )
    monkeypatch.delenv("NOTIFY_WEBHOOK_URL", raising=False)
    session = create_session(client)
    drive_to_confirmation(client, session["id"])
    assert fake.calls == []  # in-app only
    assert len(list_notifications(client)) == 1


def test_webhook_called_when_configured(env, monkeypatch):
    client = env
    fake = _FakeClient()
    monkeypatch.setattr(
        notifications_module.httpx, "Client", lambda *a, **k: fake
    )
    monkeypatch.setenv(
        "NOTIFY_WEBHOOK_URL", "https://hooks.example/notify"
    )
    session = create_session(client)
    drive_to_confirmation(client, session["id"])
    assert len(fake.calls) == 1
    url, payload = fake.calls[0]
    assert url == "https://hooks.example/notify"
    assert payload["type"] == "confirmation"
    assert payload["monitoring_session_id"] == session["id"]


def test_webhook_failure_never_breaks_the_request(env, monkeypatch):
    client = env
    monkeypatch.setattr(
        notifications_module.httpx,
        "Client",
        lambda *a, **k: _FailingClient(),
    )
    monkeypatch.setenv(
        "NOTIFY_WEBHOOK_URL", "https://hooks.example/notify"
    )
    session = create_session(client)
    resp = tick(
        client,
        session["id"],
        price=1.08500,
        conditions=[
            {"rule": "liquidity_sweep", "passed": True, "evidence": "swept"},
            {
                "rule": "market_structure_shift",
                "passed": True,
                "evidence": "shifted",
            },
        ],
        direction="BUY",
        entry=1.08500,
        stop_loss=1.08300,
        take_profit=1.08900,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "CONFIRMATION"
    # The notification still landed in-app.
    assert len(list_notifications(client)) == 1


def test_webhook_bad_url_never_raises():
    """A malformed webhook URL is a failed delivery, not an error."""
    assert (
        notifications_module.deliver_webhook(
            "http://[not-a-url", {"type": "confirmation"}
        )
        is False
    )


class _FakeResponse:
    """Minimal stand-in for httpx.Response in webhook tests."""

    status_code = 200


class _FakeClient:
    """Stand-in for httpx.Client that records POSTs."""

    def __init__(self, *args, **kwargs):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json, timeout=None):
        self.calls.append((url, json))
        return _FakeResponse()


class _FailingClient(_FakeClient):
    """Stand-in for httpx.Client whose POST always fails."""

    def post(self, url, json, timeout=None):
        raise httpx.ConnectError("connection refused", request=None)

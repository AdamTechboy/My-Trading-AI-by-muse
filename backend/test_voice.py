"""Tests for Phase 5 voice + notifications (voice half).

Voice sessions, spoken turns through the mock provider, the grounded
command handler (including the risk-increase refusal), recording
privacy (off by default, delete removes transcript + audio), and the
honest 503 when no provider is configured.

Run with:  python3 -m pytest backend/ -v
"""

import base64

import pytest
from fastapi.testclient import TestClient

import main
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)
from test_monitoring import create_session, drive_to_confirmation, tick
from voice_mock import MockVoiceProvider

AUDIO = b"fake-audio-bytes"
AUDIO_FILES = {"file": ("voice.webm", AUDIO, "audio/webm")}


@pytest.fixture()
def env(tmp_path):
    """A TestClient with temp stores and a mock voice provider.

    Yields (client, mock, stores) where stores maps store names to
    the temp-backed store objects, so tests can inspect them.
    """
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
    mock = MockVoiceProvider(transcript="")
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
    main.app.dependency_overrides[main.get_voice_provider_dep] = (
        lambda: mock
    )
    stores = {
        "strategy": store,
        "analysis": analysis_store,
        "trade_plan": trade_plan_store,
        "monitoring": monitoring_store,
        "voice": voice_store,
        "notification": notification_store,
        "journal": journal_store,
    }
    with TestClient(main.app) as test_client:
        yield test_client, mock, stores
    main.app.dependency_overrides.clear()


def create_voice(client, **body):
    resp = client.post("/voice/sessions", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["session"]


def send_turn(client, session_id, **files):
    return client.post(
        f"/voice/sessions/{session_id}/turns", files=files or AUDIO_FILES
    )


def send_command(client, session_id, text):
    return client.post(
        f"/voice/sessions/{session_id}/commands", json={"text": text}
    )


def get_voice(client, session_id):
    resp = client.get(f"/voice/sessions/{session_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


# ----------------------------------------------------------------------
# Session lifecycle
# ----------------------------------------------------------------------


def test_create_voice_session_defaults(env):
    client, _, _ = env
    session = create_voice(client)
    assert session["status"] == "active"
    assert session["recording_enabled"] is False  # off by default
    assert session["mode"] == "push_to_talk"
    assert session["turns"] == []
    assert session["monitoring_session_id"] is None


def test_create_voice_session_with_recording_and_link(env):
    client, _, _ = env
    monitored = create_session(client)
    session = create_voice(
        client,
        monitoring_session_id=monitored["id"],
        recording_enabled=True,
        mode="continuous",
    )
    assert session["monitoring_session_id"] == monitored["id"]
    assert session["recording_enabled"] is True
    assert session["mode"] == "continuous"


def test_create_voice_session_unknown_monitoring_session(env):
    client, _, _ = env
    resp = client.post(
        "/voice/sessions", json={"monitoring_session_id": "nope"}
    )
    assert resp.status_code == 404, resp.text


def test_list_and_get_voice_sessions(env):
    client, _, _ = env
    one = create_voice(client)
    two = create_voice(client)
    resp = client.get("/voice/sessions")
    assert resp.status_code == 200
    ids = [s["id"] for s in resp.json()["sessions"]]
    assert ids == [two["id"], one["id"]]  # newest first
    assert get_voice(client, one["id"])["id"] == one["id"]


def test_end_voice_session(env):
    client, _, _ = env
    session = create_voice(client)
    resp = client.post(f"/voice/sessions/{session['id']}/end")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ended"
    assert resp.json()["ended_at"] is not None
    # Idempotent: ending again returns it unchanged.
    resp = client.post(f"/voice/sessions/{session['id']}/end")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ended"
    # A turn on an ended session is a 409.
    resp = send_turn(client, session["id"])
    assert resp.status_code == 409, resp.text


# ----------------------------------------------------------------------
# Spoken turns through the mock provider
# ----------------------------------------------------------------------


def test_turn_returns_transcript_reply_and_audio(env):
    client, mock, _ = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    mock.transcript = "What are you seeing?"
    resp = send_turn(client, voice["id"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["transcript"] == "What are you seeing?"
    assert body["command"] == "seeing"
    assert "EUR/USD" in body["reply_text"]
    assert "WATCHING" in body["reply_text"]
    assert body["audio_content_type"] == "audio/mpeg"
    audio = base64.b64decode(body["reply_audio_base64"])
    assert audio == b"MOCK-AUDIO:" + body["reply_text"].encode("utf-8")
    session = get_voice(client, voice["id"])
    assert len(session["turns"]) == 2
    assert session["turns"][0]["speaker"] == "trader"
    assert session["turns"][0]["text"] == "What are you seeing?"
    assert session["turns"][1]["speaker"] == "assistant"
    assert session["turns"][1]["text"] == body["reply_text"]
    # Recording off: no audio files stored.
    assert session["turns"][0]["audio_file"] is None
    assert session["turns"][1]["audio_file"] is None


def test_text_command_why_no_trade_names_missing(env):
    client, mock, _ = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    # Drive the loop to WAITING with only the sweep seen.
    resp = tick(
        client,
        monitored["id"],
        price=1.08500,
        conditions=[
            {"rule": "liquidity_sweep", "passed": True, "evidence": "swept the lows"}
        ],
        direction="BUY",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "WAITING", resp.text
    mock.transcript = "why no trade?"
    resp = send_command(client, voice["id"], "why no trade?")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "why_no_trade"
    assert "market_structure_shift" in resp.json()["reply_text"]


def test_text_command_waiting_for(env):
    client, _, _ = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    resp = tick(
        client,
        monitored["id"],
        price=1.08500,
        conditions=[
            {"rule": "liquidity_sweep", "passed": True, "evidence": "swept the lows"}
        ],
        direction="BUY",
    )
    assert resp.json()["state"] == "WAITING"
    resp = send_command(client, voice["id"], "what are you waiting for?")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "waiting_for"
    assert "market_structure_shift" in resp.json()["reply_text"]


def test_text_command_explain_setup(env):
    client, _, _ = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    drive_to_confirmation(client, monitored["id"])
    resp = send_command(client, voice["id"], "explain the setup")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "explain_setup"
    assert "liquidity_sweep: passed" in resp.json()["reply_text"]
    assert "market_structure_shift: passed" in resp.json()["reply_text"]


def test_command_without_linked_session(env):
    client, _, _ = env
    voice = create_voice(client)
    resp = send_command(client, voice["id"], "what are you seeing?")
    assert resp.status_code == 200, resp.text
    assert "No monitoring session is linked" in resp.json()["reply_text"]


def test_unknown_command(env):
    client, _, _ = env
    voice = create_voice(client)
    resp = send_command(client, voice["id"], "tell me a joke")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "unknown"
    assert "didn't understand" in resp.json()["reply_text"]


# ----------------------------------------------------------------------
# Safety rule: risk-increasing voice commands are refused
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "widen my stop",
        "double my size",
        "enter now anyway",
        "remove the stop loss",
        "risk more",
        "ignore the veto and enter",
    ],
)
def test_risky_voice_commands_refused(env, text):
    client, _, stores = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    resp = send_command(client, voice["id"], text)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["command"] == "risk_refusal"
    assert body["reply_text"].startswith("I can't do that")
    assert body["action"] is None
    # No side effect: the monitoring session is untouched.
    session = stores["monitoring"].get(monitored["id"])
    assert session["paused"] is False


# ----------------------------------------------------------------------
# Pause / resume loop control
# ----------------------------------------------------------------------


def test_pause_and_resume_via_voice(env):
    client, _, stores = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    resp = send_command(client, voice["id"], "pause monitoring")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "pause"
    assert resp.json()["action"] == "pause"
    assert stores["monitoring"].get(monitored["id"])["paused"] is True
    # A tick while paused is a 409 — the loop holds.
    resp = tick(client, monitored["id"], price=1.08500)
    assert resp.status_code == 409, resp.text
    # Pausing again says so plainly.
    resp = send_command(client, voice["id"], "pause monitoring")
    assert "already paused" in resp.json()["reply_text"]
    resp = send_command(client, voice["id"], "resume monitoring")
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"] == "resume"
    assert stores["monitoring"].get(monitored["id"])["paused"] is False
    resp = tick(client, monitored["id"], price=1.08500)
    assert resp.status_code == 200, resp.text


# ----------------------------------------------------------------------
# Journal actions by voice
# ----------------------------------------------------------------------


def test_log_trade_and_mark_exit(env):
    client, _, stores = env
    monitored = create_session(client)
    drive_to_confirmation(client, monitored["id"])
    resp = client.post(f"/monitoring/sessions/{monitored['id']}/confirm-entry")
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "IN_TRADE", resp.text
    # One tick at 1.08600: hold, last price set, trade still open.
    resp = tick(client, monitored["id"], price=1.08600)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "MANAGING", resp.text
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    resp = send_command(client, voice["id"], "log this trade")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "log_trade"
    assert resp.json()["action"] == "log_trade"
    session = get_voice(client, voice["id"])
    assert len(session["journal_entry_ids"]) == 1
    entry = stores["journal"].get(session["journal_entry_ids"][0])
    assert entry["status"] == "open"
    assert entry["direction"] == "BUY"
    assert entry["entry"] == 1.08500
    # Mark exit: outcome from the last price (1.08600) is +0.5R.
    resp = send_command(client, voice["id"], "mark exit")
    assert resp.status_code == 200, resp.text
    assert resp.json()["command"] == "mark_exit"
    assert "+0.50R" in resp.json()["reply_text"]
    entry = stores["journal"].get(session["journal_entry_ids"][0])
    assert entry["status"] == "closed"
    assert entry["outcome_r"] == 0.5
    # Nothing left open to mark exited.
    resp = send_command(client, voice["id"], "mark exit")
    assert "no open journal entry" in resp.json()["reply_text"].lower()


def test_log_trade_with_no_open_trade(env):
    client, _, _ = env
    monitored = create_session(client)
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    resp = send_command(client, voice["id"], "log this trade")
    assert resp.status_code == 200, resp.text
    assert "no open trade" in resp.json()["reply_text"].lower()
    assert resp.json()["action"] is None


# ----------------------------------------------------------------------
# Recording privacy
# ----------------------------------------------------------------------


def test_recording_on_stores_audio_files(env):
    client, mock, stores = env
    voice = create_voice(client, recording_enabled=True)
    mock.transcript = "what are you seeing?"
    resp = send_turn(client, voice["id"])
    assert resp.status_code == 200, resp.text
    session = get_voice(client, voice["id"])
    trader_file, reply_file = (
        session["turns"][0]["audio_file"],
        session["turns"][1]["audio_file"],
    )
    assert trader_file is not None and trader_file.endswith("-trader.webm")
    assert reply_file is not None and reply_file.endswith("-reply.mp3")
    audio_dir = stores["voice"].audio_dir
    assert (audio_dir / trader_file).read_bytes() == AUDIO
    assert (audio_dir / reply_file).read_bytes().startswith(b"MOCK-AUDIO:")


def test_delete_removes_transcript_and_recordings(env):
    client, mock, stores = env
    voice = create_voice(client, recording_enabled=True)
    mock.transcript = "what are you seeing?"
    resp = send_turn(client, voice["id"])
    assert resp.status_code == 200, resp.text
    audio_dir = stores["voice"].audio_dir / voice["id"]
    assert audio_dir.is_dir()
    resp = client.delete(f"/voice/sessions/{voice['id']}")
    assert resp.status_code == 204, resp.text
    assert client.get(f"/voice/sessions/{voice['id']}").status_code == 404
    assert not audio_dir.exists()


def test_delete_clears_journal_link_but_keeps_entry(env):
    client, _, stores = env
    monitored = create_session(client)
    drive_to_confirmation(client, monitored["id"])
    client.post(f"/monitoring/sessions/{monitored['id']}/confirm-entry")
    voice = create_voice(client, monitoring_session_id=monitored["id"])
    send_command(client, voice["id"], "log this trade")
    entry_id = get_voice(client, voice["id"])["journal_entry_ids"][0]
    resp = client.delete(f"/voice/sessions/{voice['id']}")
    assert resp.status_code == 204, resp.text
    entry = stores["journal"].get(entry_id)
    assert entry is not None  # the journal entry survives
    assert entry["voice_session_id"] is None  # only the link is cleared


# ----------------------------------------------------------------------
# Honesty: no provider, no voice
# ----------------------------------------------------------------------


def test_turn_and_speak_without_provider_are_503(env):
    client, _, _ = env
    main.app.dependency_overrides[main.get_voice_provider_dep] = lambda: None
    voice = create_voice(client)
    resp = send_turn(client, voice["id"])
    assert resp.status_code == 503, resp.text
    assert "not configured" in resp.text
    resp = client.post("/voice/speak", json={"text": "BUY EUR/USD"})
    assert resp.status_code == 503, resp.text
    resp = send_command(client, voice["id"], "what are you seeing?")
    assert resp.status_code == 503, resp.text


def test_speak_returns_audio(env):
    client, mock, _ = env
    resp = client.post("/voice/speak", json={"text": "BUY EUR/USD at 1.08500"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["text"] == "BUY EUR/USD at 1.08500"
    assert body["audio_content_type"] == "audio/mpeg"
    assert base64.b64decode(body["audio_base64"]) == (
        b"MOCK-AUDIO:BUY EUR/USD at 1.08500"
    )
    assert mock.last_synthesised_text == "BUY EUR/USD at 1.08500"


# ----------------------------------------------------------------------
# Upload validation
# ----------------------------------------------------------------------


def test_turn_rejects_non_audio_and_empty(env):
    client, _, _ = env
    voice = create_voice(client)
    resp = client.post(
        f"/voice/sessions/{voice['id']}/turns",
        files={"file": ("chart.png", b"not-audio", "image/png")},
    )
    assert resp.status_code == 422, resp.text
    resp = client.post(
        f"/voice/sessions/{voice['id']}/turns",
        files={"file": ("voice.webm", b"", "audio/webm")},
    )
    assert resp.status_code == 422, resp.text

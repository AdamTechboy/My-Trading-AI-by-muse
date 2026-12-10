import json
from urllib.parse import parse_qs

import httpx
import pytest


@pytest.fixture
def supabase_client(monkeypatch):
    records = {}

    def handler(request):
        assert request.headers.get("apikey") == "sb_secret_test_key"
        assert "authorization" not in request.headers
        table = request.url.path.rsplit("/", 1)[-1]
        params = dict(request.url.params)
        if "/storage/v1/object/list/" in request.url.path:
            return httpx.Response(200, json=[])
        if request.method == "DELETE" and "/storage/v1/object/" in request.url.path:
            return httpx.Response(200, json={})
        if request.method == "GET":
            if "id" in params:
                record = records.get(params["id"].removeprefix("eq."))
                data = [record] if record else []
            else:
                data = list(records.values())
        elif request.method == "POST":
            payload = json.loads(request.content)
            if isinstance(payload, list):
                payload = payload[0]
            records[payload["id"]] = payload
            data = [payload]
        elif request.method == "DELETE":
            record_id = params.get("id", "").removeprefix("eq.")
            deleted = records.pop(record_id, None)
            data = [{"id": record_id}] if deleted else []
        else:
            return httpx.Response(405)
        return httpx.Response(200, json=data)

    transport = httpx.MockTransport(handler)
    original_client = httpx.Client

    def client_factory(**kwargs):
        return original_client(transport=transport, **kwargs)

    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test_key")
    monkeypatch.setattr("supabase_store.httpx.Client", client_factory)
    return records


def test_generic_store_upsert_round_trip(supabase_client):
    from supabase_store import _TableStore

    store = _TableStore("strategies")
    saved = store.save({"id": "plan-1", "name": "Test plan"})
    assert saved["id"] == "plan-1"
    assert store.get("plan-1")["name"] == "Test plan"
    assert store.remove("plan-1") is True
    assert store.get("plan-1") is None


def test_strategy_store_seeds_default_plan_once(supabase_client):
    from supabase_store import SupabaseStrategyStore
    from models import DEFAULT_PLAN_ID

    store = SupabaseStrategyStore()
    assert store.active_id() == DEFAULT_PLAN_ID
    assert store.get_active() is not None
    assert len(store.list()) == 1


def test_journal_store_preserves_open_and_closed_filters(supabase_client):
    from supabase_store import SupabaseJournalStore

    store = SupabaseJournalStore()
    opened = store.create({
        "instrument": "EUR/USD",
        "direction": "BUY",
        "entry": 1.1,
        "stop_loss": 1.09,
        "take_profit": 1.12,
        "trade_plan_id": "plan-1",
    })
    assert store.find_open_for_trade_plan("plan-1")["id"] == opened["id"]
    opened["status"] = "closed"
    opened["outcome_r"] = 2.0
    store.update(opened)
    assert store.find_open_for_trade_plan("plan-1") is None
    assert store.find_closed_for_trade_plan("plan-1")["outcome_r"] == 2.0



def test_voice_recording_delete_uses_supabase_secret_key(supabase_client, monkeypatch):
    from supabase_store import SupabaseVoiceSessionStore

    monkeypatch.setenv("SUPABASE_VOICE_BUCKET", "voice-recordings")
    store = SupabaseVoiceSessionStore()
    store.delete_recordings("session-1")

"""Tests for the JSON-file stores' corrupt-file handling (Step 0).

A store file that exists but cannot be read must be quarantined
(renamed to ``<name>.corrupt-<timestamp>``) and the store must fail
loudly — never start empty and let the next save overwrite the
trader's data. A missing file still means "fresh start", and a
valid file still loads.

Run with:  python3 -m pytest backend/test_store.py -v
"""

import json

import pytest

from store import (
    AnalysisStore,
    BacktestStore,
    BrokerStore,
    CorruptStoreError,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)

CORRUPT_BYTES = b"{not valid json!!!"


def write_bytes(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def quarantine_files(path):
    return [
        p
        for p in path.parent.iterdir()
        if p.name.startswith(path.name + ".corrupt-")
    ]


# (store class, extra constructor kwargs) for the single-file stores.
SINGLE_FILE_STORES = [
    pytest.param(AnalysisStore, {}, id="analyses"),
    pytest.param(TradePlanStore, {}, id="trade_plans"),
    pytest.param(MonitoringSessionStore, {}, id="monitoring"),
    pytest.param(VoiceSessionStore, {}, id="voice"),
    pytest.param(NotificationStore, {}, id="notifications"),
    pytest.param(JournalStore, {}, id="journal"),
    pytest.param(BacktestStore, {}, id="backtests"),
    pytest.param(BrokerStore, {}, id="broker"),
]


def make_store(cls, tmp_path, name, **kwargs):
    if cls is VoiceSessionStore:
        kwargs.setdefault("audio_dir", tmp_path / "voice")
    return cls(runtime_path=tmp_path / name, **kwargs)


@pytest.mark.parametrize("cls,kwargs", SINGLE_FILE_STORES)
def test_corrupt_file_quarantined_and_raises(tmp_path, cls, kwargs):
    # Regression: a corrupt file was silently swallowed (empty
    # in-memory store) and the next save overwrote it — data loss
    # with no error anywhere.
    path = write_bytes(tmp_path / "store.json", CORRUPT_BYTES)
    with pytest.raises(CorruptStoreError):
        make_store(cls, tmp_path, "store.json", **kwargs)
    # The original path is gone, so no later save can overwrite it.
    assert not path.exists()
    found = quarantine_files(path)
    assert len(found) == 1
    # The trader's bytes are preserved, not destroyed.
    assert found[0].read_bytes() == CORRUPT_BYTES


@pytest.mark.parametrize("cls,kwargs", SINGLE_FILE_STORES)
def test_missing_file_starts_empty(tmp_path, cls, kwargs):
    # A file that was never written is a fresh start, not corruption.
    store = make_store(cls, tmp_path, "store.json", **kwargs)
    assert store is not None


def test_valid_file_still_loads(tmp_path):
    # The fix must not change the happy path: write, reload, read.
    store = JournalStore(runtime_path=tmp_path / "journal.json")
    created = store.create(
        {"instrument": "EUR/USD", "direction": "BUY", "source": "voice_log"}
    )
    reloaded = JournalStore(runtime_path=tmp_path / "journal.json")
    assert reloaded.get(created["id"]) is not None


def test_wrong_shape_file_quarantined_and_raises(tmp_path):
    # Valid JSON but not a store document: same silent-loss path —
    # the old code ignored it and the next save overwrote it.
    path = write_bytes(
        tmp_path / "analyses.json", json.dumps({"not": "a store"}).encode()
    )
    with pytest.raises(CorruptStoreError):
        AnalysisStore(runtime_path=path)
    assert not path.exists()
    found = quarantine_files(path)
    assert len(found) == 1
    assert found[0].read_bytes() == json.dumps({"not": "a store"}).encode()


def test_json_array_file_quarantined_and_raises(tmp_path):
    path = write_bytes(tmp_path / "journal.json", b"[1, 2, 3]")
    with pytest.raises(CorruptStoreError):
        JournalStore(runtime_path=path)
    assert quarantine_files(path)


def test_strategy_store_corrupt_runtime_quarantined_and_raises(tmp_path):
    # A corrupt runtime file must not fall through to the seed and
    # then be overwritten with the seed's plans on the next save.
    runtime = write_bytes(tmp_path / "runtime.json", CORRUPT_BYTES)
    with pytest.raises(CorruptStoreError):
        StrategyStore(
            seed_path=tmp_path / "seed.json", runtime_path=runtime
        )
    assert not runtime.exists()
    assert quarantine_files(runtime)
    # The seed was never touched.
    assert not (tmp_path / "seed.json").exists()


def test_strategy_store_corrupt_seed_quarantined_and_raises(tmp_path):
    seed = write_bytes(tmp_path / "seed.json", CORRUPT_BYTES)
    with pytest.raises(CorruptStoreError):
        StrategyStore(seed_path=seed, runtime_path=tmp_path / "runtime.json")
    assert not seed.exists()
    assert quarantine_files(seed)


def test_strategy_store_missing_files_fall_back_to_default(tmp_path):
    # Neither file exists: the built-in default plan, as before.
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime.json",
    )
    assert store.get_active() is not None
    assert store.get_active().id == "default"


def test_broker_store_non_numeric_balance_quarantined_and_raises(tmp_path):
    # Fix 4: float() on a non-numeric balance used to raise
    # ValueError/TypeError uncaught at construction (startup crash).
    # It is corruption of the stored account, so it is quarantined
    # and raised as CorruptStoreError instead.
    doc = {
        "account": {"balance": "not-a-number", "currency": "USD"},
        "orders": [],
        "positions": [],
    }
    path = write_bytes(tmp_path / "broker.json", json.dumps(doc).encode())
    with pytest.raises(CorruptStoreError):
        BrokerStore(runtime_path=path)
    assert not path.exists()
    found = quarantine_files(path)
    assert len(found) == 1
    assert json.loads(found[0].read_bytes()) == doc


def test_broker_store_null_balance_quarantined_and_raises(tmp_path):
    doc = {
        "account": {"balance": None, "currency": "USD"},
        "orders": [],
        "positions": [],
    }
    path = write_bytes(tmp_path / "broker.json", json.dumps(doc).encode())
    with pytest.raises(CorruptStoreError):
        BrokerStore(runtime_path=path)
    assert quarantine_files(path)


def test_broker_store_non_numeric_env_balance_raises(tmp_path, monkeypatch):
    # Same class of bug in __init__: a non-numeric
    # PAPER_ACCOUNT_BALANCE crashed construction. It must fail
    # loudly and name the variable.
    monkeypatch.setenv("PAPER_ACCOUNT_BALANCE", "not-a-number")
    with pytest.raises(RuntimeError, match="PAPER_ACCOUNT_BALANCE"):
        BrokerStore(runtime_path=tmp_path / "broker.json")

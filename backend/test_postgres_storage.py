"""Tests for the Postgres persistence step.

Coverage:

* The in-memory fake repository: round-trips for every
  collection + meta (always runs — this is what dev and the
  rest of the suite use when DATABASE_URL is unset).
* The Postgres repository + migrations: run only when
  ``TEST_DATABASE_URL`` is set in the environment, e.g.::

      TEST_DATABASE_URL=postgres://postgres:postgres@127.0.0.1:5432/trading_ai_test \
          python3 -m pytest backend/test_postgres_storage.py -v

  The tests truncate the data tables first, so the database is
  left clean. Without ``TEST_DATABASE_URL`` the Postgres tests
  skip (honestly — a skip, not a silent pass).
* Production refusal: no DATABASE_URL in production mode
  (``ENVIRONMENT=production`` or ``RENDER`` set) refuses to
  start — at the config check, at the repository factory, and
  at app startup (lifespan).
* The JSON import script: fixtures on disk imported into a
  repository (fake always, Postgres when TEST_DATABASE_URL is
  set), corrupt files fail loudly, re-runs skip existing rows,
  and no JSON file is deleted.
* Repo-backed stores: the same method names, the same shapes —
  strategies seed + activate, journal lookups, broker account,
  notifications, analyses, trade plans, monitoring, voice,
  backtests — through ``repo=``.
* The app's default path in dev writes no JSON files.

Run with:  python3 -m pytest backend/test_postgres_storage.py -v
"""

import json
import os

import pytest
from fastapi.testclient import TestClient

import db
import main
from repositories import MemoryRepository, PostgresRepository
from store import (
    AnalysisStore,
    BacktestStore,
    BrokerStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)
from models import TradingPlanCreate

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

ALL_COLLECTIONS = [
    "strategies",
    "analyses",
    "trade_plans",
    "monitoring_sessions",
    "voice_sessions",
    "notifications",
    "journal_entries",
    "backtest_runs",
    "broker_positions",
    "scorecard_calls",
]


def _sample_records(collection: str) -> list[dict]:
    """Two small records for any collection (ids sort by created_at)."""
    return [
        {
            "id": f"{collection}-1",
            "created_at": "2026-12-10T10:00:00+00:00",
            "value": 1,
        },
        {
            "id": f"{collection}-2",
            "created_at": "2026-12-10T11:00:00+00:00",
            "value": 2,
        },
    ]


def _fresh_repos():
    """Repository instances under test: fake always, Postgres when set."""
    repos = [MemoryRepository()]
    if TEST_DATABASE_URL:
        repos.append(PostgresRepository(TEST_DATABASE_URL))
    return repos


@pytest.fixture()
def pg_clean():
    """Truncate every data table before a Postgres test."""
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set — no live Postgres")
    db.run_migrations(TEST_DATABASE_URL)
    import psycopg

    tables = list(ALL_COLLECTIONS) + ["app_meta"]
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            for table in tables:
                cur.execute(f"TRUNCATE TABLE {table}")
    yield TEST_DATABASE_URL


# ----------------------------------------------------------------------
# Fake repository round-trips (always run)
# ----------------------------------------------------------------------


@pytest.mark.parametrize("collection", ALL_COLLECTIONS)
def test_memory_repository_round_trip(collection):
    repo = MemoryRepository()
    assert repo.load_collection(collection) == []
    records = _sample_records(collection)
    repo.save_collection(collection, records)
    assert repo.load_collection(collection) == records
    # Overwrite replaces the whole collection, never appends.
    repo.save_collection(collection, records[:1])
    assert repo.load_collection(collection) == records[:1]
    # Returned records are copies: mutating one cannot corrupt the store.
    loaded = repo.load_collection(collection)
    loaded[0]["value"] = 999
    assert repo.load_collection(collection)[0]["value"] == 1


def test_memory_repository_meta():
    repo = MemoryRepository()
    assert repo.get_meta("active_strategy_id") is None
    repo.set_meta("active_strategy_id", "default")
    assert repo.get_meta("active_strategy_id") == "default"
    repo.set_meta("broker_account", {"balance": 1234.5, "currency": "USD"})
    assert repo.get_meta("broker_account") == {
        "balance": 1234.5,
        "currency": "USD",
    }
    # Meta survives collection saves (a save never wipes singletons).
    repo.save_collection("strategies", [])
    assert repo.get_meta("active_strategy_id") == "default"


def test_memory_repository_rejects_unknown_collection():
    repo = MemoryRepository()
    with pytest.raises(ValueError, match="unknown collection"):
        repo.load_collection("nope")
    with pytest.raises(ValueError, match="unknown collection"):
        repo.save_collection("nope", [])


# ----------------------------------------------------------------------
# Postgres repository round-trips + migrations (live DB only)
# ----------------------------------------------------------------------


@pytest.mark.parametrize("collection", ALL_COLLECTIONS)
def test_postgres_repository_round_trip(pg_clean, collection):
    repo = PostgresRepository(pg_clean)
    assert repo.load_collection(collection) == []
    records = _sample_records(collection)
    repo.save_collection(collection, records)
    assert repo.load_collection(collection) == records
    repo.save_collection(collection, records[:1])
    assert repo.load_collection(collection) == records[:1]


def test_postgres_repository_meta(pg_clean):
    repo = PostgresRepository(pg_clean)
    assert repo.get_meta("active_strategy_id") is None
    repo.set_meta("active_strategy_id", "default")
    assert repo.get_meta("active_strategy_id") == "default"
    repo.set_meta("broker_account", {"balance": 1234.5, "currency": "USD"})
    assert repo.get_meta("broker_account") == {
        "balance": 1234.5,
        "currency": "USD",
    }
    repo.save_collection("strategies", [])
    assert repo.get_meta("active_strategy_id") == "default"


def test_postgres_repository_rejects_record_without_id(pg_clean):
    repo = PostgresRepository(pg_clean)
    with pytest.raises(ValueError, match="without a string id"):
        repo.save_collection("analyses", [{"created_at": "2026-12-10"}])


def test_migrations_apply_and_are_idempotent(pg_clean):
    # Applied once by the fixture; a second run applies nothing.
    assert db.run_migrations(pg_clean) == []
    import psycopg

    with psycopg.connect(pg_clean) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' ORDER BY table_name"
            )
            tables = {row[0] for row in cur.fetchall()}
            cur.execute("SELECT version FROM schema_migrations")
            versions = {row[0] for row in cur.fetchall()}
    for collection in ALL_COLLECTIONS:
        assert collection in tables
    assert "app_meta" in tables
    assert "001_initial" in versions
    assert "002_scorecard" in versions


def test_migrate_cli_lists_applied_then_up_to_date(pg_clean, capsys):
    import migrate

    # Fresh database: the CLI applies the migration.
    import psycopg

    with psycopg.connect(pg_clean, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")
            for table in ALL_COLLECTIONS + ["app_meta"]:
                cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    # Call main() with DATABASE_URL pointed at the test DB.
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = pg_clean
    try:
        assert migrate.main() == 0
        out = capsys.readouterr().out
        assert "001_initial" in out
        assert migrate.main() == 0
        assert "up to date" in capsys.readouterr().out
    finally:
        if old is None:
            del os.environ["DATABASE_URL"]
        else:
            os.environ["DATABASE_URL"] = old


# ----------------------------------------------------------------------
# Production refusal (no live DB needed)
# ----------------------------------------------------------------------


def test_production_mode_detection(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    assert db.is_production() is False
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert db.is_production() is True
    monkeypatch.setenv("ENVIRONMENT", "Production")
    assert db.is_production() is True
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("RENDER", "true")
    assert db.is_production() is True


def test_missing_database_url_in_production_refuses(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        db.ensure_storage_configured()
    db.reset_default_repository()
    try:
        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            db.default_repository()
    finally:
        db.reset_default_repository()


def test_missing_database_url_with_render_refuses(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        db.ensure_storage_configured()


def test_dev_without_database_url_does_not_refuse(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.ensure_storage_configured()  # must not raise
    db.reset_default_repository()
    try:
        assert isinstance(db.default_repository(), MemoryRepository)
    finally:
        db.reset_default_repository()


def test_app_refuses_to_start_in_production_without_database_url(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    db.reset_default_repository()
    try:
        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            with TestClient(main.app):
                pass
    finally:
        db.reset_default_repository()


def test_app_starts_in_dev_without_database_url():
    # conftest leaves ENVIRONMENT unset: the lifespan is a no-op
    # and /health answers without touching storage.
    with TestClient(main.app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    # Step 6 health: degraded (optional providers unconfigured)
    # is still a successful start, always HTTP 200.
    assert resp.json()["status"] in ("ok", "degraded")


# ----------------------------------------------------------------------
# Repo-backed stores: same method names, same shapes
# ----------------------------------------------------------------------


def test_strategy_store_repo_seeds_default_and_activates(tmp_path):
    repo = MemoryRepository()
    store = StrategyStore(seed_path=tmp_path / "no-seed.json", repo=repo)
    assert store.get_active() is not None
    assert store.get_active().id == "default"
    # Seeding persisted: a second store on the same repo sees it.
    again = StrategyStore(repo=repo)
    assert again.get_active().id == "default"
    created = store.create(TradingPlanCreate(name="Repo plan"))
    assert store.get_active().id == "default"  # new plans start inactive
    store.activate(created.id)
    assert StrategyStore(repo=repo).get_active().id == created.id
    assert store.delete(created.id) is True
    assert StrategyStore(repo=repo).get_active() is None


def test_strategy_store_repo_seeds_from_seed_file(tmp_path):
    import shutil
    from pathlib import Path

    seed = tmp_path / "seed.json"
    shutil.copy(Path(__file__).resolve().parent / "data" / "strategies.json", seed)
    repo = MemoryRepository()
    store = StrategyStore(seed_path=seed, repo=repo)
    assert store.get("default") is not None
    assert store.get("default").name == "Default plan"
    assert store.get_active().id == "default"


def test_strategy_store_repo_round_trip_via_postgres(pg_clean):
    repo = PostgresRepository(pg_clean)
    store = StrategyStore(repo=repo)
    assert store.get_active().id == "default"
    created = store.create(TradingPlanCreate(name="PG plan"))
    store.activate(created.id)
    reloaded = StrategyStore(repo=repo)
    assert reloaded.get_active().name == "PG plan"
    assert len(reloaded.list()) == 2


def test_journal_store_repo_lookups():
    repo = MemoryRepository()
    store = JournalStore(repo=repo)
    entry = store.create(
        {
            "instrument": "EUR/USD",
            "direction": "BUY",
            "source": "user_took_trade",
            "trade_plan_id": "plan-1",
            "monitoring_session_id": "sess-1",
        }
    )
    assert store.find_open_for_trade_plan("plan-1")["id"] == entry["id"]
    assert store.find_open_for_monitoring_session("sess-1")["id"] == entry["id"]
    assert store.find_closed_for_trade_plan("plan-1") is None
    entry["status"] = "closed"
    entry["outcome_r"] = 1.5
    store.update(entry)
    assert store.find_closed_for_trade_plan("plan-1")["id"] == entry["id"]
    assert store.find_open_for_trade_plan("plan-1") is None
    # Reload from the same repo: the closed entry is still there.
    assert JournalStore(repo=repo).get(entry["id"])["outcome_r"] == 1.5


def test_broker_store_repo_account_persists():
    repo = MemoryRepository()
    store = BrokerStore(repo=repo)
    assert store.get_account() == {"balance": 10000.0, "currency": "USD"}
    store.adjust_balance(250.5)
    assert BrokerStore(repo=repo).get_account()["balance"] == 10250.5
    position = {"id": "pos-1", "status": "open", "instrument": "EUR/USD"}
    store.create_position(position)
    assert BrokerStore(repo=repo).get_position("pos-1") == position


def test_notification_store_repo_marks_read():
    repo = MemoryRepository()
    store = NotificationStore(repo=repo)
    note = store.create({"type": "analysis", "title": "t", "body": "b"})
    assert note["read"] is False
    assert store.list(unread_only=True)[0]["id"] == note["id"]
    store.mark_read(note["id"])
    assert store.list(unread_only=True) == []
    assert NotificationStore(repo=repo).get(note["id"])["read"] is True


def test_analysis_trade_plan_monitoring_voice_backtest_repo_round_trips(tmp_path):
    repo = MemoryRepository()
    analysis = AnalysisStore(repo=repo)
    record = analysis.record({"filename": "x.png", "verdict": "BUY"})
    assert AnalysisStore(repo=repo).get(record["id"])["verdict"] == "BUY"

    plans = TradePlanStore(repo=repo)
    plan = {
        "id": "tp-1",
        "created_at": "2026-12-10T10:00:00+00:00",
        "status": "planned",
    }
    plans.create(plan)
    assert TradePlanStore(repo=repo).get("tp-1")["status"] == "planned"

    sessions = MonitoringSessionStore(repo=repo)
    session = {
        "id": "ms-1",
        "created_at": "2026-12-10T10:00:00+00:00",
        "state": "WATCHING",
    }
    sessions.create(session)
    assert MonitoringSessionStore(repo=repo).get("ms-1")["state"] == "WATCHING"

    voice = VoiceSessionStore(
        repo=repo, audio_dir=tmp_path / "voice", runtime_path=None
    )
    vsession = {
        "id": "vs-1",
        "created_at": "2026-12-10T10:00:00+00:00",
        "turns": [],
    }
    voice.create(vsession)
    assert VoiceSessionStore(repo=repo, audio_dir=tmp_path / "voice").get(
        "vs-1"
    ) is not None

    backtests = BacktestStore(repo=repo)
    run = backtests.create({"strategy": "ict", "trades": []})
    assert BacktestStore(repo=repo).get(run["id"])["strategy"] == "ict"


def test_default_store_construction_in_dev_writes_no_files(tmp_path, monkeypatch):
    # No DATABASE_URL, not production: the default path is the
    # in-memory fake — nothing lands in backend/data/runtime/.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    db.reset_default_repository()
    try:
        store = StrategyStore()
        assert store.get_active().id == "default"
        from pathlib import Path

        runtime_dir = Path(__file__).resolve().parent / "data" / "runtime"
        assert not (runtime_dir / "strategies.json").exists()
    finally:
        db.reset_default_repository()


# ----------------------------------------------------------------------
# Import script (fake always; Postgres when TEST_DATABASE_URL is set)
# ----------------------------------------------------------------------


def _write_runtime_fixture(runtime_dir):
    """A small backend/data/runtime/ tree, as the JSON stores wrote it."""
    runtime_dir.mkdir(parents=True, exist_ok=True)
    (runtime_dir / "strategies.json").write_text(
        json.dumps(
            {
                "active_id": "plan-a",
                "plans": [
                    {
                        "id": "plan-a",
                        "name": "Imported plan",
                        "trading_style": "Scalping",
                        "market": "Forex",
                        "timeframes": ["15M"],
                        "strategy": "SMC",
                        "entry_conditions": ["liquidity_sweep"],
                        "excluded_conditions": [],
                        "stop_loss_rule": "beyond_invalidation_point",
                        "minimum_rr": 2.0,
                        "max_account_risk_percent": 1.0,
                        "max_trades_per_day": 3,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "analyses.json").write_text(
        json.dumps(
            {
                "analyses": [
                    {
                        "id": "an-1",
                        "created_at": "2026-12-10T10:00:00+00:00",
                        "verdict": "BUY",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "journal.json").write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "id": "j-1",
                        "created_at": "2026-12-10T10:00:00+00:00",
                        "instrument": "EUR/USD",
                        "direction": "BUY",
                        "source": "voice_log",
                        "status": "open",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "broker.json").write_text(
        json.dumps(
            {
                "account": {"balance": 9876.5, "currency": "USD"},
                "positions": [
                    {"id": "pos-9", "status": "open", "instrument": "GBP/USD"}
                ],
            }
        ),
        encoding="utf-8",
    )
    return runtime_dir


def _assert_imported(repo):
    strategies = StrategyStore(repo=repo)
    assert strategies.get("plan-a") is not None
    assert strategies.get("plan-a").name == "Imported plan"
    assert strategies.active_id() == "plan-a"
    assert AnalysisStore(repo=repo).get("an-1")["verdict"] == "BUY"
    assert JournalStore(repo=repo).get("j-1")["instrument"] == "EUR/USD"
    broker = BrokerStore(repo=repo)
    assert broker.get_account()["balance"] == 9876.5
    assert broker.get_position("pos-9")["instrument"] == "GBP/USD"


def test_import_json_runtime_into_fake(tmp_path):
    from scripts.import_json_runtime import import_runtime

    runtime_dir = _write_runtime_fixture(tmp_path / "runtime")
    repo = MemoryRepository()
    summary = import_runtime(repo, runtime_dir)
    assert summary["strategies"] == (1, 0)
    assert summary["analyses"] == (1, 0)
    assert summary["journal_entries"] == (1, 0)
    assert summary["broker_positions"] == (1, 0)
    _assert_imported(repo)
    # Re-run: everything already there is skipped, nothing duplicated.
    summary2 = import_runtime(repo, runtime_dir)
    assert summary2["strategies"] == (0, 1)
    assert summary2["analyses"] == (0, 1)
    assert len(AnalysisStore(repo=repo).list(limit=100)) == 1
    # The JSON files are still on disk — the import never deletes them.
    assert (runtime_dir / "journal.json").exists()
    assert (runtime_dir / "broker.json").exists()


def test_import_json_runtime_into_postgres(pg_clean, tmp_path):
    from scripts.import_json_runtime import import_runtime

    runtime_dir = _write_runtime_fixture(tmp_path / "runtime")
    repo = PostgresRepository(pg_clean)
    summary = import_runtime(repo, runtime_dir)
    assert summary["strategies"] == (1, 0)
    assert summary["analyses"] == (1, 0)
    _assert_imported(repo)
    summary2 = import_runtime(repo, runtime_dir)
    assert summary2["analyses"] == (0, 1)


def test_import_json_runtime_corrupt_file_fails_loudly(tmp_path):
    from scripts.import_json_runtime import import_runtime

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    (runtime_dir / "journal.json").write_bytes(b"{not valid json!!!")
    repo = MemoryRepository()
    with pytest.raises(Exception, match="corrupt"):
        import_runtime(repo, runtime_dir)
    # Nothing was half-imported into the strategies collection.
    assert repo.load_collection("strategies") == []

"""One-off import of the old JSON runtime files into Postgres.

Reads every ``backend/data/runtime/*.json`` file the JSON stores
used to write (plus the committed seed for strategies) and imports
the records into the Postgres repository behind ``DATABASE_URL``.
Run once, after the migrations exist:

    cd backend
    DATABASE_URL=postgres://... python -m scripts.import_json_runtime

Or from the repo root:

    cd backend && DATABASE_URL=postgres://... python scripts/import_json_runtime.py

Behaviour:

* Records keep their ids (``INSERT ... ON CONFLICT (id) DO
  NOTHING``) — re-running the import skips rows that are already
  there, so it is safe to run twice. A summary at the end names
  the imported / skipped counts per collection.
* The strategies ``active_id`` and the broker ``account`` are
  imported as ``app_meta`` values.
* A corrupt file is reported and skipped, never silently dropped:
  the run exits non-zero when any file failed, and the JSON files
  are left exactly where they are. **This script never deletes
  local JSON files** — delete ``backend/data/runtime/`` by hand
  only after verifying the import in the database.
* The seed file (``backend/data/strategies.json``) is imported
  only when no runtime strategies file exists — the same read
  order the JSON store had.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Allow running as ``python scripts/import_json_runtime.py`` from
# the backend directory as well as ``python -m``.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import database_url, run_migrations  # noqa: E402
from repositories import (  # noqa: E402
    PostgresRepository,
    Repository,
    _read_json_document,
)

_BACKEND_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = _BACKEND_DIR / "data" / "runtime"
SEED_PATH = _BACKEND_DIR / "data" / "strategies.json"

# JSON filename -> (collection, top-level list key).
COLLECTION_FILES = {
    "analyses.json": ("analyses", "analyses"),
    "trade_plans.json": ("trade_plans", "trade_plans"),
    "monitoring_sessions.json": ("monitoring_sessions", "sessions"),
    "voice_sessions.json": ("voice_sessions", "sessions"),
    "notifications.json": ("notifications", "notifications"),
    "journal.json": ("journal_entries", "entries"),
    "backtests.json": ("backtest_runs", "runs"),
}


def _read_list(path: Path, key: str) -> list[dict]:
    """The record list under ``key`` in one JSON file (``[]`` if absent)."""
    doc = _read_json_document(path)
    if doc is None:
        return []
    records = doc.get(key)
    if not isinstance(records, list):
        raise ValueError(f"expected a list under {key!r} in {path}")
    return [r for r in records if isinstance(r, dict) and r.get("id")]


def import_collection(
    repo: Repository, name: str, records: list[dict]
) -> tuple[int, int]:
    """Import one collection; return (imported, skipped).

    Existing rows (same id) are skipped, never overwritten, so
    re-running the import is safe. Works against any repository
    (the in-memory fake in tests, Postgres in production).
    """
    existing = repo.load_collection(name)
    seen = {r["id"] for r in existing if isinstance(r, dict)}
    new = [r for r in records if r["id"] not in seen]
    if new:
        repo.save_collection(name, existing + new)
    return len(new), len(records) - len(new)


def import_runtime(
    repo: Repository, runtime_dir: Path = RUNTIME_DIR
) -> dict[str, tuple[int, int]]:
    """Import every JSON runtime file under ``runtime_dir``.

    Returns ``{collection: (imported, skipped)}``. Two passes:
    every file is read and validated first, and only then is
    anything imported — a corrupt file raises before a partial
    set is written. Raises ``ValueError`` / ``CorruptStoreError``
    naming the bad file; fix it and re-run.
    """
    # Pass 1 — read and validate everything.
    plans: list[dict] | None = None
    active_id: str | None = None
    by_collection: dict[str, list[dict]] = {}
    broker_positions: list[dict] | None = None
    broker_account: dict | None = None

    # Strategies: runtime file wins; seed only when there is no
    # runtime file (the JSON store's read order).
    strategies_path = runtime_dir / "strategies.json"
    if not strategies_path.exists():
        strategies_path = SEED_PATH
    doc = _read_json_document(strategies_path)
    if doc is not None:
        raw_plans = doc.get("plans")
        if not isinstance(raw_plans, list):
            raise ValueError(
                f"expected a list under 'plans' in {strategies_path}"
            )
        plans = [r for r in raw_plans if isinstance(r, dict) and r.get("id")]
        active_id = doc.get("active_id")

    for filename, (collection, key) in sorted(COLLECTION_FILES.items()):
        path = runtime_dir / filename
        by_collection[collection] = (
            _read_list(path, key) if path.exists() else []
        )

    broker_path = runtime_dir / "broker.json"
    if broker_path.exists():
        doc = _read_json_document(broker_path)
        if doc is not None:
            positions = doc.get("positions")
            if positions is not None:
                if not isinstance(positions, list):
                    raise ValueError(
                        f"expected a list under 'positions' in {broker_path}"
                    )
                broker_positions = [
                    r for r in positions if isinstance(r, dict) and r.get("id")
                ]
            account = doc.get("account")
            if isinstance(account, dict):
                broker_account = account

    # Pass 2 — import (existing ids are skipped, never overwritten).
    summary: dict[str, tuple[int, int]] = {}
    if plans is not None:
        summary["strategies"] = import_collection(repo, "strategies", plans)
        if active_id is not None and repo.get_meta("active_strategy_id") is None:
            repo.set_meta("active_strategy_id", active_id)
    for collection, records in sorted(by_collection.items()):
        summary[collection] = import_collection(repo, collection, records)
    if broker_positions is not None:
        summary["broker_positions"] = import_collection(
            repo, "broker_positions", broker_positions
        )
    if broker_account is not None and repo.get_meta("broker_account") is None:
        repo.set_meta("broker_account", broker_account)
    return summary


def main() -> int:
    url = database_url()
    if url is None:
        print(
            "DATABASE_URL is not set — nothing to import into. "
            "Set it to the Postgres connection string and re-run.",
            file=sys.stderr,
        )
        return 2
    repo = PostgresRepository(url)
    run_migrations(url)
    try:
        summary = import_runtime(repo)
    except (ValueError, Exception) as exc:
        print(f"import failed: {exc}", file=sys.stderr)
        print("No JSON files were deleted; fix the file and re-run.", file=sys.stderr)
        return 1
    total_imported = 0
    total_skipped = 0
    for collection, (imported, skipped) in sorted(summary.items()):
        print(f"{collection}: imported {imported}, skipped {skipped}")
        total_imported += imported
        total_skipped += skipped
    print(f"total: imported {total_imported}, skipped {total_skipped}")
    print(
        "JSON files left in place under backend/data/runtime/ — "
        "verify the import in the database, then delete them by hand."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Repository layer for Trading AI persistence (Postgres step).

Every store in :mod:`store` keeps its in-memory documents and its
public method names; only the persistence behind ``_load`` / ``_save``
changes. A repository is the persistence backend, with one tiny
interface:

* ``load_collection(name)`` — all documents of one collection, as
  plain ``dict`` s (``[]`` when the collection is empty).
* ``save_collection(name, records)`` — replace the whole collection
  with ``records`` (one transaction for the SQL backend).
* ``get_meta(key)`` / ``set_meta(key, value)`` — singletons that
  used to live inside a JSON document: the strategies
  ``active_id`` and the paper broker ``account``.

Three implementations:

* :class:`MemoryRepository` — in-memory fake. The default in dev
  and the only backend tests use (unless a test ``DATABASE_URL``
  is supplied — see ``test_postgres_storage.py``). Nothing is
  written to disk; restarting the process loses the data. That is
  deliberate: dev data is throwaway, production data lives in
  Postgres.
* :class:`PostgresRepository` — one JSONB table per collection
  (``backend/migrations/001_initial.sql``) plus an ``app_meta``
  table. Connects with a ``DATABASE_URL`` only — no service-role
  key, no Supabase client. One fresh connection per operation, so
  no connection is ever shared across FastAPI's worker threads.

The old JSON-file persistence is NOT a repository: the helpers
at the bottom of this module (``_read_json_document``,
``_read_store_list``, ``_atomic_write_json``) are what the
stores' explicit-path (test) mode still uses. That mode is
reachable only when a store is constructed with an explicit file
path — the existing test suite. It is not reachable from the
app's default path: ``store`` constructors with no arguments
resolve through :func:`db.default_repository`, which never
returns a JSON backend.

Records are plain JSON-able dicts throughout; the SQL backend
stores each record's ``id`` as the row key and the whole record as
``data`` JSONB, so the API shapes (and the store method names)
stay exactly the same.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, NoReturn, Protocol

# Collection name -> table name. One table per store collection.
COLLECTIONS = {
    "strategies": "strategies",
    "analyses": "analyses",
    "trade_plans": "trade_plans",
    "monitoring_sessions": "monitoring_sessions",
    "voice_sessions": "voice_sessions",
    "notifications": "notifications",
    "journal_entries": "journal_entries",
    "backtest_runs": "backtest_runs",
    "broker_positions": "broker_positions",
    "scorecard_calls": "scorecard_calls",
}


class Repository(Protocol):
    """Persistence backend behind the stores in :mod:`store`."""

    def load_collection(self, name: str) -> list[dict]:
        """All documents of ``name`` (``[]`` when empty)."""
        ...

    def save_collection(self, name: str, records: list[dict]) -> None:
        """Replace the whole ``name`` collection with ``records``."""
        ...

    def get_meta(self, key: str) -> Any | None:
        """One singleton value (``None`` when unset)."""
        ...

    def set_meta(self, key: str, value: Any) -> None:
        """Persist one singleton value."""
        ...


def _check_collection(name: str) -> str:
    if name not in COLLECTIONS:
        raise ValueError(f"unknown collection: {name!r}")
    return COLLECTIONS[name]


# ----------------------------------------------------------------------
# In-memory fake (dev default + tests)
# ----------------------------------------------------------------------


class MemoryRepository:
    """In-memory fake repository: nothing touches disk or a database.

    Records are deep-copied on the way in and out, so a caller
    mutating a returned document cannot corrupt the stored copy —
    the same boundary a real persistence layer gives.
    """

    def __init__(self) -> None:
        self._collections: dict[str, list[dict]] = {}
        self._meta: dict[str, Any] = {}

    def load_collection(self, name: str) -> list[dict]:
        _check_collection(name)
        return copy.deepcopy(self._collections.get(name, []))

    def save_collection(self, name: str, records: list[dict]) -> None:
        _check_collection(name)
        self._collections[name] = copy.deepcopy(list(records))

    def get_meta(self, key: str) -> Any | None:
        return copy.deepcopy(self._meta.get(key))

    def set_meta(self, key: str, value: Any) -> None:
        self._meta[key] = copy.deepcopy(value)


# ----------------------------------------------------------------------
# Postgres (production, via DATABASE_URL only)
# ----------------------------------------------------------------------


class PostgresRepository:
    """Postgres-backed repository over one JSONB table per collection.

    ``database_url`` is a plain Postgres connection string
    (``DATABASE_URL``). No service-role key, no Supabase client,
    no other credential: the database URL is the only connection
    input. ``psycopg`` is imported lazily, so the module (and the
    in-memory fake) works without the driver installed; a missing
    driver raises a clear error only when a Postgres repository is
    actually constructed.

    Migrations are NOT run here — they run once at startup via
    :func:`db.run_migrations` (called by
    :func:`db.default_repository` and by ``python -m migrate``).
    Every operation opens its own connection, so no connection is
    shared across threads.
    """

    def __init__(self, database_url: str) -> None:
        if not database_url or not database_url.strip():
            raise ValueError(
                "PostgresRepository needs a DATABASE_URL; got an empty value"
            )
        self.database_url = database_url

    def _connect(self):
        import psycopg

        return psycopg.connect(self.database_url)

    def load_collection(self, name: str) -> list[dict]:
        table = _check_collection(name)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT data FROM {table} "
                    "ORDER BY data->>'created_at' ASC"
                )
                return [row[0] for row in cur.fetchall()]

    def save_collection(self, name: str, records: list[dict]) -> None:
        table = _check_collection(name)
        with self._connect() as conn:
            with conn.cursor() as cur:
                # Whole-collection replace in one transaction — the
                # same semantics the JSON stores had (every mutation
                # rewrote the whole file), and the collection is
                # never left half-written.
                cur.execute(f"DELETE FROM {table}")
                for record in records:
                    record_id = record.get("id")
                    if not isinstance(record_id, str) or not record_id:
                        raise ValueError(
                            f"cannot store a {name} record without a "
                            f"string id: {record!r}"
                        )
                    cur.execute(
                        f"INSERT INTO {table} (id, data) VALUES (%s, %s)",
                        (record_id, json.dumps(record)),
                    )
            conn.commit()

    def get_meta(self, key: str) -> Any | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT value FROM app_meta WHERE key = %s", (key,)
                )
                row = cur.fetchone()
                return row[0] if row is not None else None

    def set_meta(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO app_meta (key, value) VALUES (%s, %s) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    (key, json.dumps(value)),
                )
            conn.commit()


# ----------------------------------------------------------------------
# JSON files (legacy: explicit-path construction only, i.e. tests)
# ----------------------------------------------------------------------
#
# The JSON-file persistence the stores used before the Postgres
# step. It is kept so the existing test suite — which constructs
# stores against temp files — keeps passing unchanged, and so the
# one-off import script can read the old files with the same
# helpers. It is NOT used by the app's default path: a store built
# with no arguments resolves through ``db.default_repository()``,
# which returns Postgres (DATABASE_URL set) or the in-memory fake
# (dev), and refuses to start in production without DATABASE_URL.
# New code must not construct this class outside tests.


class CorruptStoreError(RuntimeError):
    """A store file exists but cannot be read.

    The file was quarantined instead of silently discarded: its
    bytes are preserved under ``<name>.corrupt-<timestamp>`` and
    nothing was overwritten. The store refuses to start empty —
    the operator must inspect (and, if possible, repair) the
    quarantined file before the store can load again.
    """


def _quarantine_corrupt_file(path: Path) -> Path:
    """Rename a corrupt store file out of the way, preserving it.

    The quarantine name carries a UTC timestamp (microseconds), so
    a later corrupt file never overwrites an earlier one. Returns
    the quarantine path.
    """
    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    os.replace(path, target)
    return target


def _fail_corrupt(path: Path, reason: str) -> "NoReturn":
    """Quarantine a corrupt store file and fail loudly.

    Always raises :class:`CorruptStoreError`. If the quarantine
    rename itself fails, the file is left in place and the error
    says so — either way the file is never silently overwritten.
    """
    try:
        quarantined = _quarantine_corrupt_file(path)
        detail = f"quarantined as {quarantined}"
    except OSError as exc:
        detail = f"quarantine failed ({exc}); file left in place"
    raise CorruptStoreError(
        f"store file {path} is corrupt ({reason}); {detail} — "
        "no data was overwritten"
    )


def _read_json_document(path: Path) -> dict | None:
    """Read one store file as a JSON object, or None if absent.

    A file that exists but is not valid JSON, or not a JSON object,
    is quarantined and raises :class:`CorruptStoreError`. A missing
    file is a fresh start and returns None. Any other read error
    (e.g. permissions) propagates unchanged — it is already loud.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except json.JSONDecodeError as exc:
        _fail_corrupt(path, f"invalid JSON: {exc}")
    if not isinstance(data, dict):
        _fail_corrupt(path, "expected a JSON object")
    return data


def _read_store_list(path: Path, key: str) -> list | None:
    """Read one store file's record list, or None if absent.

    Returns the list stored under ``key``. A corrupt file (invalid
    JSON, not an object, or the key missing/not a list) is
    quarantined and raises :class:`CorruptStoreError`.
    """
    data = _read_json_document(path)
    if data is None:
        return None
    records = data.get(key)
    if not isinstance(records, list):
        _fail_corrupt(path, f"expected a list under {key!r}")
    return records


def _atomic_write_json(path: Path, doc: dict, prefix: str) -> None:
    """Write one JSON document atomically (temp file + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=prefix, suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

"""Database configuration for Trading AI (Postgres step).

One rule governs storage:

* **Production needs ``DATABASE_URL``.** Production mode is
  ``ENVIRONMENT=production`` (case-insensitive) or running on
  Render (Render sets ``RENDER=true`` on every service — the
  deployed backend runs there, so ``RENDER`` on its own also
  means production). In production without ``DATABASE_URL`` the
  app refuses to start: :func:`ensure_storage_configured` raises
  a ``RuntimeError`` naming the missing variable, and it is called
  from the app's startup lifespan in ``main.py`` and from
  :func:`default_repository`. There is no silent fallback to
  ephemeral storage in production — a production deploy that
  loses its database must fail loudly, never start empty and
  silently drop the trader's journal.
* **Dev / test use the in-memory fake** when ``DATABASE_URL`` is
  unset. Nothing is written to disk; restarting the process loses
  the data. That is deliberate — dev data is throwaway.
* **``DATABASE_URL`` set means Postgres**, in any mode: the
  repository is :class:`repositories.PostgresRepository` and
  migrations run first (see :func:`run_migrations`).

Connection is by database URL only — Postgres via
``DATABASE_URL`` is the only persistence (see
``backend/.env.example`` and ``docs/PRODUCTION_SETUP.md``).
Voice recordings are still local files (see
``store.VoiceSessionStore``); production object storage for audio
is an open item, not part of this step.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from repositories import (
    MemoryRepository,
    PostgresRepository,
    Repository,
)

_BACKEND_DIR = Path(__file__).resolve().parent
MIGRATIONS_DIR = _BACKEND_DIR / "migrations"

MISSING_DATABASE_URL_MESSAGE = (
    "FATAL: DATABASE_URL is not set — production backend cannot "
    "start. Set DATABASE_URL in Render env vars "
    "(see docs/PRODUCTION_SETUP.md)."
)


def is_production() -> bool:
    """True in production mode.

    Production is ``ENVIRONMENT=production`` (case-insensitive)
    or any ``RENDER`` value being set — Render sets
    ``RENDER=true`` on every service automatically, so the
    deployed backend is production without extra configuration.
    Everything else (unset, ``development``, ``test``) is dev/test.
    """
    if os.environ.get("ENVIRONMENT", "").strip().lower() == "production":
        return True
    return bool(os.environ.get("RENDER", "").strip())


def database_url() -> str | None:
    """The configured Postgres URL, or None when unset/blank."""
    value = os.environ.get("DATABASE_URL", "").strip()
    return value or None


def ensure_storage_configured() -> None:
    """Fail loudly when production has no database.

    Prints one FATAL log line naming ``DATABASE_URL`` (never a
    value), then raises ``RuntimeError``. Called at app startup
    (``main.py`` lifespan) so a misconfigured deploy never serves
    a request.
    """
    if is_production() and database_url() is None:
        print(MISSING_DATABASE_URL_MESSAGE, file=sys.stderr, flush=True)
        raise RuntimeError(MISSING_DATABASE_URL_MESSAGE)


# -+
# Migrations
# ----------------------------------------------------------------------


def list_migration_files() -> list[Path]:
    """Versioned migration files, in apply order (filename order)."""
    if not MIGRATIONS_DIR.is_dir():
        return []
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def run_migrations(database_url_value: str) -> list[str]:
    """Apply every pending migration; return versions applied.

    Idempotent: applied versions in ``schema_migrations`` are
    skipped and migration files use ``IF NOT EXISTS``. A Postgres
    advisory lock serialises concurrent startups so two instances
    never apply the same migration at once. Runs automatically at
    startup via :func:`default_repository`; manual alternative is
    ``python -m migrate`` (same code path). A failed migration
    raises unchanged — never silently partial.
    """
    import psycopg

    applied: list[str] = []
    files = list_migration_files()
    with psycopg.connect(database_url_value, autocommit=True) as conn:
        with conn.cursor() as lock_cur:
            lock_cur.execute("SELECT pg_advisory_lock(%s)", (727272,))
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "CREATE TABLE IF NOT EXISTS schema_migrations ("
                        "  version TEXT PRIMARY KEY,"
                        "  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()"
                        ")"
                    )
                    cur.execute("SELECT version FROM schema_migrations")
                    done = {row[0] for row in cur.fetchall()}
                for path in files:
                    version = path.stem
                    if version in done:
                        continue
                    sql = path.read_text(encoding="utf-8")
                    with conn.cursor() as cur:
                        cur.execute(sql)
                        cur.execute(
                            "INSERT INTO schema_migrations (version) VALUES (%s)",
                            (version,),
                        )
                    applied.append(version)
            finally:
                lock_cur.execute(
                    "SELECT pg_advisory_unlock(%s)", (727272,)
                )
    return applied


# ----------------------------------------------------------------------
# Default repository (what the app's stores use)
# ----------------------------------------------------------------------

_default_repository: Repository | None = None


def default_repository() -> Repository:
    """The process-wide repository for stores built with no args.

    ``DATABASE_URL`` set → Postgres (migrations run first).
    Production without it → ``RuntimeError`` (see
    :func:`ensure_storage_configured`). Otherwise the in-memory
    fake. The result is cached for the process lifetime.
    """
    global _default_repository
    if _default_repository is not None:
        return _default_repository
    ensure_storage_configured()
    url = database_url()
    if url is not None:
        run_migrations(url)
        _default_repository = PostgresRepository(url)
    else:
        _default_repository = MemoryRepository()
    return _default_repository


def reset_default_repository() -> None:
    """Forget the cached default repository (tests only)."""
    global _default_repository
    _default_repository = None

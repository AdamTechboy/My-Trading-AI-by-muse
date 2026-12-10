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

Connection is by database URL only. There is no Supabase client,
no service-role key, no anon key anywhere in the backend — the
old Supabase variables are gone (see ``backend/.env.example``).
Voice recordings are still local files (see
``store.VoiceSessionStore``); production object storage for audio
is an open item, not part of this step.
"""

from __future__ import annotations

import os
from pathlib import Path

from repositories import (
    MemoryRepository,
    PostgresRepository,
    Repository,
)

_BACKEND_DIR = Path(__file__).resolve().parent
MIGRATIONS_DIR = _BACKEND_DIR / "migrations"

MISSING_DATABASE_URL_MESSAGE = (
    "DATABASE_URL is not set, but this backend is running in "
    "production mode (ENVIRONMENT=production or RENDER is set). "
    "Postgres persistence is required in production — set "
    "DATABASE_URL to the Postgres connection string (Render "
    "dashboard -> Environment -> DATABASE_URL) and restart. "
    "The backend refuses to start without a database rather "
    "than silently losing the trader's data."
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

    Raises ``RuntimeError`` (naming ``DATABASE_URL``) when
    :func:`is_production` and no ``DATABASE_URL`` is set. Does
    nothing in dev/test or when a URL is configured. Called at
    app startup (``main.py`` lifespan) so a misconfigured deploy
    never serves a request.
    """
    if is_production() and database_url() is None:
        raise RuntimeError(MISSING_DATABASE_URL_MESSAGE)


# ----------------------------------------------------------------------
# Migrations
# ----------------------------------------------------------------------


def list_migration_files() -> list[Path]:
    """Versioned migration files, in apply order (filename order)."""
    if not MIGRATIONS_DIR.is_dir():
        return []
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def run_migrations(database_url_value: str) -> list[str]:
    """Apply every pending migration; return the versions applied.

    Idempotent: already-applied versions (recorded in the
    ``schema_migrations`` table) are skipped, and every migration
    file is itself written with ``IF NOT EXISTS`` so a re-run is
    safe. Each migration runs in its own transaction. Raises the
    database error unchanged when a migration fails — a half-
    migrated database must be loud, never silently partial.
    """
    import psycopg

    applied: list[str] = []
    files = list_migration_files()
    with psycopg.connect(database_url_value, autocommit=True) as conn:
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

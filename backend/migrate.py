"""Run the pending Postgres migrations (``python -m migrate``).

Reads ``DATABASE_URL`` from the environment and applies every
migration in ``backend/migrations/`` that has not been applied
yet (see :func:`db.run_migrations`). Run it by hand before the
first deploy, or rely on the backend running it at startup —
``db.default_repository`` runs migrations before the first store
is built. Exits non-zero when ``DATABASE_URL`` is missing or a
migration fails; prints the versions applied (or "up to date").
"""

from __future__ import annotations

import sys

from db import database_url, run_migrations


def main() -> int:
    url = database_url()
    if url is None:
        print(
            "DATABASE_URL is not set — nothing to migrate. "
            "Set it to the Postgres connection string and re-run.",
            file=sys.stderr,
        )
        return 2
    try:
        applied = run_migrations(url)
    except Exception as exc:  # loud: a half-migrated DB must not pass
        print(f"migration failed: {exc}", file=sys.stderr)
        return 1
    if applied:
        print("applied migrations: " + ", ".join(applied))
    else:
        print("up to date — no pending migrations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

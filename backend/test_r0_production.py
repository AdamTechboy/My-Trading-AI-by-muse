"""Phase R0: production-green code proofs.

- Missing DATABASE_URL in production prints ONE clear FATAL log
  line naming the variable, then refuses to start.
- No code or env doc reads any SUPABASE_* / REQUIRE_SUPABASE var:
  Postgres via DATABASE_URL is the only persistence.
- render.yaml declares the service, /health check and every
  required env var name with sync: false (values never committed).
- Migrations are advisory-locked (concurrent startups serialise).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import db

BACKEND = Path(__file__).resolve().parent
REPO = BACKEND.parent


def test_missing_database_url_prints_one_fatal_line(monkeypatch, capsys):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        db.ensure_storage_configured()
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1
    assert err[0].startswith("FATAL: DATABASE_URL is not set")
    assert "docs/PRODUCTION_SETUP.md" in err[0]


def test_no_supabase_env_var_is_read_anywhere():
    pattern = re.compile(r"SUPABASE_|REQUIRE_SUPABASE")
    offenders = []
    for path in list(BACKEND.glob("*.py")) + list(
        (BACKEND / "scripts").glob("*.py")
    ):
        if path.name.startswith("test_"):
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(path.name)
    env_example = (BACKEND / ".env.example").read_text(encoding="utf-8")
    assert not pattern.search(env_example)
    assert offenders == []


def test_render_yaml_declares_service_health_and_env_names():
    text = (REPO / "render.yaml").read_text(encoding="utf-8")
    assert "healthCheckPath: /health" in text
    assert "rootDir: backend" in text
    assert "runtime: docker" in text
    assert "region: frankfurt" in text
    assert "plan: free" in text  # no silent upgrade
    for name in [
        "DATABASE_URL", "APP_PASSWORD_HASH", "APP_COOKIE_SECRET",
        "COOKIE_SECURE", "COOKIE_SAMESITE", "CORS_ORIGINS",
        "OPENAI_API_KEY", "OPENAI_VISION_MODEL", "OPENAI_BASE_URL",
        "ANALYSIS_PRIMARY_PROVIDER", "ANALYSIS_SECOND_PROVIDER",
        "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL",
        "OANDA_API_KEY", "OANDA_ACCOUNT_ID", "OANDA_BASE_URL",
        "CALENDAR_PROVIDER", "CALENDAR_API_KEY", "AI_DAILY_COST_CAP",
        "TRADING_KILL_SWITCH", "API_DOCS_ENABLED",
        "SELF_TEST_RATE_LIMIT_PER_MINUTE", "SCORECARD_EXPIRY_BARS",
    ]:
        assert re.search(rf"- key: {name}\n\s+sync: false", text), name
    # No database declared: Blueprint sync must not create/bill one
    # without Techboy's explicit free-vs-paid decision.
    assert "\ndatabases:" not in text


def test_migrations_are_advisory_locked():
    source = (BACKEND / "db.py").read_text(encoding="utf-8")
    assert "pg_advisory_lock" in source
    assert "pg_advisory_unlock" in source

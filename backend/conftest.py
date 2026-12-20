"""Shared pytest setup for the backend suite.

Two things happen here, both deliberate:

1. Auth credentials are generated per test run. ``APP_PASSWORD`` and
   ``APP_COOKIE_SECRET`` are set to random values in ``os.environ``
   (only when not already present in the environment), so the login
   flow works in tests. No password or secret value is ever written
   in the repo — the values exist only in memory for the duration of
   the run. Tests that need the password read it back from
   ``os.environ``. ``auth.py`` reads the environment at call time,
   so values set here take effect.

2. The auth gate is bypassed for the feature tests. The app's
   ``require_auth`` dependency is overridden to always allow, so
   the strategy / analysis / monitoring / broker / voice tests keep
   exercising business logic without logging in first. This is a
   test-only override: it lives in ``dependency_overrides``, never
   in production code.

   The bypass is safe only because ``backend/test_auth.py`` proves
   the real gate separately: it removes the override and asserts
   401 without a cookie on EVERY protected route (route-inventory
   test), 200 with a cookie, wrong-password rejection, logout
   clearing the cookie, and expired/tampered cookie rejection. If
   a route is ever added without ``Depends(require_auth)``, the
   inventory test fails.
"""

import os
import secrets

import pytest

import main
from auth import require_auth
from news_calendar import FixtureCalendarProvider, NewsCalendarService
from repositories import MemoryRepository
from hardening import reset_rate_limiters
from store import AiUsageStore, SafetyStore, ScorecardStore


@pytest.fixture(autouse=True)
def _test_auth_config():
    """Generate test credentials and bypass the auth gate."""
    os.environ.setdefault("APP_PASSWORD", secrets.token_urlsafe(24))
    os.environ.setdefault("APP_COOKIE_SECRET", secrets.token_urlsafe(32))
    main.app.dependency_overrides[require_auth] = lambda: True
    # News guard (Step 3): default test calendar is a recorded
    # fixture with no events (status ok, no blackout), so the
    # pre-Step-3 feature tests exercise their own logic. The
    # production default is fail-closed when unconfigured;
    # test_news_calendar.py overrides this dependency with
    # blackout / unconfigured / provider-down services to prove
    # the guard. No live calendar calls in tests.
    main.app.dependency_overrides[main.get_news_service_dep] = lambda: (
        NewsCalendarService(FixtureCalendarProvider([]))
    )
    # Multi-model ensemble (Step 4): each test starts single-model
    # with a fresh in-memory spend counter and no daily cap, so
    # env from the shell cannot leak a second provider or a cap
    # into unrelated tests. Step 4 tests override the second
    # provider dependency / set AI_DAILY_COST_CAP explicitly.
    os.environ.pop("ANALYSIS_SECOND_PROVIDER", None)
    os.environ.pop("AI_DAILY_COST_CAP", None)
    usage_store = AiUsageStore(repo=MemoryRepository())
    main.app.dependency_overrides[main.get_ai_usage_store] = lambda: (
        usage_store
    )
    # Scorecard (Step 5): each test starts with an empty captured-
    # call store, so ENTER calls in one test cannot leak into
    # another test's scorecard. Step 5 tests override the OANDA
    # feed dependency with recorded-fixture feeds.
    scorecard_store = ScorecardStore(repo=MemoryRepository())
    main.app.dependency_overrides[main.get_scorecard_store] = lambda: (
        scorecard_store
    )
    # Step 6 hardening: fresh safety state (kill switch off, no
    # login lockout) and clear rate windows per test, so env or a
    # previous test cannot leak a block into unrelated tests.
    # Step 6 tests set the env / toggle explicitly.
    os.environ.pop("TRADING_KILL_SWITCH", None)
    # R3 worker: off in tests unless a test enables it explicitly,
    # so the lifespan task never races feature tests.
    os.environ["SESSION_WORKER_ENABLED"] = "false"
    os.environ.pop("API_DOCS_ENABLED", None)
    safety_store = SafetyStore(repo=MemoryRepository())
    main.app.dependency_overrides[main.get_safety_store] = lambda: (
        safety_store
    )
    reset_rate_limiters()
    yield
    main.app.dependency_overrides.pop(require_auth, None)
    main.app.dependency_overrides.pop(main.get_news_service_dep, None)
    main.app.dependency_overrides.pop(main.get_ai_usage_store, None)
    main.app.dependency_overrides.pop(main.get_scorecard_store, None)
    main.app.dependency_overrides.pop(main.get_safety_store, None)
    reset_rate_limiters()

"""Step 6 hardening: kill switch, rate limits, docs gate, health.

Kill switch
-----------
Two sources, either one forces STOP_TRADING for NEW entries:
``TRADING_KILL_SWITCH`` env (``true``/``1``/``on``/``yes``) wins
regardless of the UI, and a UI toggle persisted through the store
layer (``store.SafetyStore``, Postgres ``app_meta``) so a restart
never silently re-enables trading. Management of an open trade
(HOLD / MOVE_SL / TAKE_PARTIAL / EXIT) is NEVER blocked — the
switch stops new entries, it does not abandon a live position.

Rate limiting
-------------
Sliding-window, in-memory, per client address. Analysis and
voice are the expensive/abusable endpoints. Defaults are set
against the monitor's real cadence: the screen monitor's AI-call
floor is 20s normally and 8s with a trade open or GET READY
(``frontend/lib/screen-monitor.ts``), i.e. at most ~7.5 analysis
calls/minute from one session. The analysis default of
30/minute is 4x that headroom (manual Analyse-tab calls included);
voice turns are human-paced, default 60/minute. Monitoring ticks
themselves are NOT rate limited — they are cheap, deterministic
and must never be throttled mid-trade. Login uses a separate
persisted lockout (``store.SafetyStore``): 5 failures -> 15
minutes, surviving restart.

Docs gate
---------
``/docs``, ``/redoc``, ``/openapi.json`` are blocked (404) in
production. ``API_DOCS_ENABLED=true|false`` overrides either way;
unset means enabled in dev, disabled in production
(``db.is_production``).

Health
------
Config-presence and one cached DB ping only — no live provider
calls, no keys, no connection strings, no model names (model
names are not secret, but health is public, so it reports
configured/unconfigured booleans only). Optional providers
unconfigured = ``degraded``, never a failed health check.
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from db import database_url, is_production

# --- env names (values never logged or returned) -------------------
KILL_SWITCH_ENV = "TRADING_KILL_SWITCH"
ANALYSIS_RATE_ENV = "ANALYSIS_RATE_LIMIT_PER_MINUTE"
VOICE_RATE_ENV = "VOICE_RATE_LIMIT_PER_MINUTE"
SELF_TEST_RATE_ENV = "SELF_TEST_RATE_LIMIT_PER_MINUTE"
DOCS_ENV = "API_DOCS_ENABLED"

DEFAULT_ANALYSIS_RATE_PER_MINUTE = 30
DEFAULT_VOICE_RATE_PER_MINUTE = 60
# Self-test (Step 7) spends real API credit on a synthetic chart and
# has no legitimate burst use: 3/minute is enough to retry a typo'd
# env fix, far below the analysis limit. The daily cost cap is the
# hard bound; this stops a stuck button / script loop burning the
# day's cap in seconds.
DEFAULT_SELF_TEST_RATE_PER_MINUTE = 3
RATE_WINDOW_SECONDS = 60.0

DOCS_PATHS = frozenset(
    {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
)


def _env_flag(name: str) -> bool | None:
    value = os.environ.get(name, "").strip().lower()
    if value in ("true", "1", "on", "yes"):
        return True
    if value in ("false", "0", "off", "no"):
        return False
    return None


def kill_switch_env_on() -> bool:
    """True when the env kill switch forces STOP_TRADING."""
    return _env_flag(KILL_SWITCH_ENV) is True


def kill_switch_status(ui_enabled: bool) -> dict:
    """Effective kill-switch state from env + persisted UI toggle."""
    env_on = kill_switch_env_on()
    enabled = env_on or bool(ui_enabled)
    source = "env" if env_on else "ui" if ui_enabled else None
    return {
        "kill_switch": enabled,
        "kill_switch_source": source,
        "kill_switch_env_forced": env_on,
        "kill_switch_ui": bool(ui_enabled),
    }


def kill_switch_reason(status: dict) -> str:
    source = status.get("kill_switch_source")
    where = (
        f"{KILL_SWITCH_ENV} is set on the server"
        if source == "env"
        else "the kill switch is on in the app"
    )
    return (
        f"STOP TRADING — kill switch on ({where}). No new entries; "
        "open-trade management still works."
    )


# --- rate limiting ---------------------------------------------------

def _rate_limit(env_name: str, default: int) -> int:
    raw = os.environ.get(env_name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        return default
    return value if value > 0 else default


class SlidingWindowLimiter:
    """Per-key sliding window; thread-safe, in-memory only.

    In-memory is deliberate for analysis/voice: a restart clearing
    the window is harmless (the AI spend cap and login lockout,
    which must survive, are persisted separately).
    """

    def __init__(self, window_seconds: float = RATE_WINDOW_SECONDS):
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(
        self, key: str, limit: int, *, now: float | None = None
    ) -> float | None:
        """Record a hit; return retry-after seconds if over limit."""
        moment = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= moment - self.window:
                hits.popleft()
            if len(hits) >= limit:
                return max(1.0, hits[0] + self.window - moment)
            hits.append(moment)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


analysis_limiter = SlidingWindowLimiter()
voice_limiter = SlidingWindowLimiter()
self_test_limiter = SlidingWindowLimiter()


def reset_rate_limiters() -> None:
    """Test hook: clear all windows."""
    analysis_limiter.reset()
    voice_limiter.reset()
    self_test_limiter.reset()


def _client_key(request: Request, bucket: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{bucket}:{host}"


def _enforce(
    request: Request, limiter: SlidingWindowLimiter, bucket: str,
    env_name: str, default: int, label: str,
) -> None:
    limit = _rate_limit(env_name, default)
    retry = limiter.check(_client_key(request, bucket), limit)
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Too many {label} requests — limit is {limit} per "
                f"minute. Retry in {int(retry) + 1} seconds."
            ),
            headers={"Retry-After": str(int(retry) + 1)},
        )


def analysis_rate_limit(request: Request) -> None:
    """FastAPI dependency for the analysis endpoints."""
    _enforce(
        request, analysis_limiter, "analysis", ANALYSIS_RATE_ENV,
        DEFAULT_ANALYSIS_RATE_PER_MINUTE, "analysis",
    )


def voice_rate_limit(request: Request) -> None:
    """FastAPI dependency for the voice endpoints."""
    _enforce(
        request, voice_limiter, "voice", VOICE_RATE_ENV,
        DEFAULT_VOICE_RATE_PER_MINUTE, "voice",
    )


def self_test_rate_limit(request: Request) -> None:
    """FastAPI dependency for the provider self-test (Step 7).

    Stricter than analysis (3/min default): every run spends real
    API credit on a synthetic chart, and there is no legitimate
    burst. ``SELF_TEST_RATE_LIMIT_PER_MINUTE`` overrides.
    """
    _enforce(
        request, self_test_limiter, "self-test", SELF_TEST_RATE_ENV,
        DEFAULT_SELF_TEST_RATE_PER_MINUTE, "self-test",
    )


# --- docs gate --------------------------------------------------------

def docs_enabled() -> bool:
    """API docs on/off: explicit env wins, else dev-on/prod-off."""
    flag = _env_flag(DOCS_ENV)
    if flag is not None:
        return flag
    return not is_production()


# --- health -----------------------------------------------------------

_db_ping_cache: dict = {"at": 0.0, "result": None}
_DB_PING_CACHE_SECONDS = 30.0


def _database_status() -> str:
    """ok | unconfigured | down — cached ping, URL never exposed."""
    url = database_url()
    if url is None:
        return "unconfigured"
    now = time.monotonic()
    if (
        _db_ping_cache["result"] is not None
        and now - _db_ping_cache["at"] < _DB_PING_CACHE_SECONDS
    ):
        return _db_ping_cache["result"]
    result = "down"
    try:
        import psycopg

        with psycopg.connect(url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        result = "ok"
    except Exception:
        result = "down"
    _db_ping_cache.update(at=now, result=result)
    return result


def _configured(*names: str) -> bool:
    return all(os.environ.get(name, "").strip() for name in names)


def health_report(*, auth_ok: bool, kill_switch_on: bool) -> dict:
    """Public health shape: statuses only, never secret values.

    ``status`` is ``ok`` when the database and auth are usable;
    ``degraded`` when something required is unconfigured/down or
    an optional provider is missing. Always HTTP 200 from the
    endpoint — a degraded optional provider must not fail the
    platform health check and restart-loop the service.
    """
    database = _database_status()
    feed = "configured" if _configured(
        "OANDA_API_KEY", "OANDA_ACCOUNT_ID"
    ) else "unconfigured"
    calendar = "configured" if _configured(
        "CALENDAR_API_KEY"
    ) else "unconfigured"
    primary = os.environ.get(
        "ANALYSIS_PRIMARY_PROVIDER", "openai"
    ).strip().lower()
    if primary == "anthropic":
        ai_primary = _configured("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")
    else:
        ai_primary = _configured("OPENAI_API_KEY", "OPENAI_VISION_MODEL")
    second = os.environ.get("ANALYSIS_SECOND_PROVIDER", "").strip().lower()
    if not second:
        ai_second = "disabled"
    elif second == "anthropic":
        ai_second = (
            "configured"
            if _configured("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")
            else "unconfigured"
        )
    else:
        ai_second = (
            "configured"
            if _configured("OPENAI_API_KEY", "OPENAI_VISION_MODEL")
            else "unconfigured"
        )
    checks = {
        "database": database,
        "auth": "configured" if auth_ok else "unconfigured",
        "feed": feed,
        "calendar": calendar,
        "ai_primary": "configured" if ai_primary else "unconfigured",
        "ai_second": ai_second,
        "kill_switch": "on" if kill_switch_on else "off",
    }
    degraded = (
        database == "down"
        or (database == "unconfigured" and is_production())
        or not auth_ok
        or feed == "unconfigured"
        or calendar == "unconfigured"
        or not ai_primary
        or ai_second == "unconfigured"
    )
    return {
        "status": "degraded" if degraded else "ok",
        "service": "trading-ai-backend",
        "version": "0.8.0",
        "checks": checks,
    }

"""Stores for Trading AI — repository-backed (Postgres step).

Two files, two roles, for saved trading plans only:

* **Seed** — ``backend/data/strategies.json``. Committed to git. Ships
  the brief's default plan so a fresh database always has a plan.
* **Runtime** — Postgres, via ``DATABASE_URL``. See ``db.py`` and
  ``backend/migrations/``.

Every store keeps its in-memory documents and its public method
names; only the persistence behind ``_load`` / ``_save`` changed.
A store is constructed in one of three ways:

* ``repo=<repository>`` — repository mode with that repository
  (tests pass a :class:`repositories.MemoryRepository`, or a
  Postgres one against a test database).
* an explicit file path (``runtime_path=...``) — legacy JSON-file
  mode, kept ONLY so the existing test suite (which constructs
  stores against temp files) keeps passing. The old helpers live
  in :mod:`repositories` now. This mode is not reachable from the
  app's default path.
* no arguments — repository mode with the process default
  (:func:`db.default_repository`): Postgres when ``DATABASE_URL``
  is set (migrations run first), the in-memory fake in dev, and a
  loud refusal to start in production without ``DATABASE_URL``.
  This is what ``main.py`` uses. No JSON file is ever read or
  written on this path.

Voice recordings are still local files under
``backend/data/runtime/voice/<session_id>/`` (see
``VoiceSessionStore``) — audio is not a JSON store, and
production object storage for it is an open item, not part of
this step.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from db import default_repository
from models import DEFAULT_PLAN, DEFAULT_PLAN_ID, TradingPlan, TradingPlanCreate
from repositories import (
    CorruptStoreError,
    Repository,
    _atomic_write_json,
    _fail_corrupt,
    _read_json_document,
    _read_store_list,
)

_BACKEND_DIR = Path(__file__).resolve().parent

DEFAULT_SEED_PATH = Path(
    os.environ.get(
        "TRADING_AI_STRATEGY_SEED",
        _BACKEND_DIR / "data" / "strategies.json",
    )
)
DEFAULT_RUNTIME_PATH = Path(
    os.environ.get(
        "TRADING_AI_STRATEGY_FILE",
        _BACKEND_DIR / "data" / "runtime" / "strategies.json",
    )
)


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _resolve_repo(
    repo: Repository | None, runtime_path: Path | str | None
) -> Repository | None:
    """Pick the persistence backend for one store.

    Returns a repository (repository mode) or ``None`` (legacy
    JSON-file mode, kept only for explicit-path construction in
    tests):

    * ``repo`` given → that repository.
    * ``runtime_path`` given → ``None``: the store reads/writes
      that JSON file with the helpers in :mod:`repositories`.
    * neither → :func:`db.default_repository` (Postgres when
      ``DATABASE_URL`` is set, the in-memory fake in dev, a loud
      refusal in production without ``DATABASE_URL``).
    """
    if repo is not None:
        return repo
    if runtime_path is not None:
        return None
    return default_repository()



# ----------------------------------------------------------------------
# Analyses (Phase 2)
# ----------------------------------------------------------------------

DEFAULT_ANALYSIS_FILE = Path(
    os.environ.get(
        "TRADING_AI_ANALYSIS_FILE",
        _BACKEND_DIR / "data" / "runtime" / "analyses.json",
    )
)


class AnalysisStore:
    """Append-only log of chart analyses (Phase 2).

    Each record is metadata only: filename, size, timestamp, the plan
    enforced, the verdict, the checklist and the engine numbers. The
    image bytes are never stored — the chart belongs to the trader and
    is processed in memory only.

    Persistence is the ``analyses`` collection of the store's
    repository (Postgres table ``analyses`` when ``DATABASE_URL``
    is set, in-memory fake in dev). An explicit ``runtime_path``
    keeps the legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_ANALYSIS_FILE
        )
        self._entries: list[dict] = []
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            self._entries = self._repo.load_collection("analyses")
            return
        records = _read_store_list(self.runtime_path, "analyses")
        if records is not None:
            self._entries = records

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection("analyses", self._entries)
            return
        _atomic_write_json(
            self.runtime_path,
            {"analyses": self._entries},
            prefix="analyses-",
        )

    def record(self, entry: dict) -> dict:
        """Persist one analysis record and return it with id + timestamp."""
        from datetime import datetime, timezone

        stored = {
            "id": _new_id(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            **entry,
        }
        self._entries.append(stored)
        self._save()
        return stored

    def list(self, limit: int = 20) -> list[dict]:
        """Most recent analyses first."""
        return list(reversed(self._entries))[:limit]

    def get(self, analysis_id: str) -> dict | None:
        """One analysis record by id, or None."""
        for entry in self._entries:
            if entry.get("id") == analysis_id:
                return entry
        return None


# ----------------------------------------------------------------------
# AI daily spend counter (Step 4)
# ----------------------------------------------------------------------


class AiUsageStore:
    """Today's tracked AI spend, persisted so restarts keep it.

    One document keyed by UTC date:
    ``{date: {calls, input_tokens, output_tokens,
    estimated_cost_usd, call_log: [...]}}``. In repository mode it
    lives in ``app_meta`` under ``ai_daily_usage`` (Postgres when
    ``DATABASE_URL`` is set — a restart does not reset the daily
    counter or the hard cap). An explicit ``runtime_path`` keeps
    the legacy JSON file (tests only), same as the other stores.
    Only the most recent 7 days are retained.
    """

    META_KEY = "ai_daily_usage"
    _KEEP_DAYS = 7

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else _BACKEND_DIR / "data" / "runtime" / "ai_usage.json"
        )
        self._days: dict = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            stored = self._repo.get_meta(self.META_KEY)
            if isinstance(stored, dict):
                self._days = stored
            return
        document = _read_json_document(self.runtime_path)
        if document is not None:
            days = document.get("ai_daily_usage")
            if isinstance(days, dict):
                self._days = days

    def _save(self) -> None:
        # Prune to the most recent days before persisting.
        for stale in sorted(self._days)[: -self._KEEP_DAYS]:
            del self._days[stale]
        if self._repo is not None:
            self._repo.set_meta(self.META_KEY, self._days)
            return
        _atomic_write_json(
            self.runtime_path,
            {"ai_daily_usage": self._days},
            prefix="ai-usage-",
        )

    @staticmethod
    def _today() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).date().isoformat()

    def _day(self, date: str) -> dict:
        day = self._days.get(date)
        if not isinstance(day, dict):
            day = {
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "estimated_cost_usd": 0.0,
                "call_log": [],
            }
            self._days[date] = day
        return day

    def record_call(self, call: dict) -> dict:
        """Persist one tracked AI call; return today's summary."""
        from datetime import datetime, timezone

        date = self._today()
        day = self._day(date)
        entry = {
            "at": datetime.now(timezone.utc).isoformat(),
            "provider": call.get("provider"),
            "model": call.get("model"),
            "role": call.get("role"),
            "input_tokens": call.get("input_tokens"),
            "output_tokens": call.get("output_tokens"),
            "latency_ms": call.get("latency_ms"),
            "estimated_cost_usd": call.get("estimated_cost_usd", 0.0),
            "ok": call.get("ok", True),
        }
        day["calls"] = int(day.get("calls") or 0) + 1
        day["input_tokens"] = int(day.get("input_tokens") or 0) + int(
            call.get("input_tokens") or 0
        )
        day["output_tokens"] = int(day.get("output_tokens") or 0) + int(
            call.get("output_tokens") or 0
        )
        day["estimated_cost_usd"] = round(
            float(day.get("estimated_cost_usd") or 0.0)
            + float(call.get("estimated_cost_usd") or 0.0),
            6,
        )
        log = day.get("call_log")
        if not isinstance(log, list):
            log = []
            day["call_log"] = log
        log.append(entry)
        self._save()
        return self.today_summary()

    def today_summary(self, cap_usd: float | None = None) -> dict:
        """Today's (UTC) spend counter for the cap check + UI."""
        from ai_usage import ESTIMATE_NOTE

        date = self._today()
        day = self._days.get(date)
        if not isinstance(day, dict):
            day = {}
        spent = round(float(day.get("estimated_cost_usd") or 0.0), 6)
        return {
            "date": date,
            "calls": int(day.get("calls") or 0),
            "input_tokens": int(day.get("input_tokens") or 0),
            "output_tokens": int(day.get("output_tokens") or 0),
            "estimated_cost_usd": spent,
            "daily_cap_usd": cap_usd,
            "remaining_usd": (
                round(cap_usd - spent, 6) if cap_usd is not None else None
            ),
            "estimate_note": ESTIMATE_NOTE,
        }


# ----------------------------------------------------------------------
# Safety state (Step 6): kill-switch UI toggle + login lockout
# ----------------------------------------------------------------------


class SafetyStore:
    """Persisted safety state, so restarts keep it.

    Two documents in ``app_meta`` (Postgres when ``DATABASE_URL``
    is set): ``kill_switch`` (the UI toggle — a restart must never
    silently re-enable trading) and ``login_lockout`` (failed-login
    count + lock expiry — a restart must not reset the lockout).
    Legacy JSON-file mode mirrors the other stores for tests.
    """

    KILL_META_KEY = "kill_switch"
    LOCKOUT_META_KEY = "login_lockout"

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else _BACKEND_DIR / "data" / "runtime" / "safety.json"
        )
        self._kill: dict = {}
        self._lockout: dict = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            kill = self._repo.get_meta(self.KILL_META_KEY)
            if isinstance(kill, dict):
                self._kill = kill
            lockout = self._repo.get_meta(self.LOCKOUT_META_KEY)
            if isinstance(lockout, dict):
                self._lockout = lockout
            return
        document = _read_json_document(self.runtime_path)
        if document is not None:
            if isinstance(document.get("kill_switch"), dict):
                self._kill = document["kill_switch"]
            if isinstance(document.get("login_lockout"), dict):
                self._lockout = document["login_lockout"]

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.set_meta(self.KILL_META_KEY, self._kill)
            self._repo.set_meta(self.LOCKOUT_META_KEY, self._lockout)
            return
        _atomic_write_json(
            self.runtime_path,
            {
                "kill_switch": self._kill,
                "login_lockout": self._lockout,
            },
            prefix="safety-",
        )

    # -- kill switch (UI toggle; env forcing lives in hardening) --
    def kill_switch_ui(self) -> bool:
        return bool(self._kill.get("enabled"))

    def set_kill_switch_ui(self, enabled: bool) -> dict:
        from datetime import datetime, timezone

        self._kill = {
            "enabled": bool(enabled),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save()
        return dict(self._kill)

    # -- login lockout ---------------------------------------------
    def login_lockout(self) -> dict:
        """{failures, locked_until (epoch seconds or None)}."""
        return {
            "failures": int(self._lockout.get("failures") or 0),
            "locked_until": self._lockout.get("locked_until"),
        }

    def record_login_failure(
        self, *, max_failures: int, lockout_seconds: float,
        now_epoch: float,
    ) -> dict:
        """Count a failure; lock when the limit is reached."""
        failures = int(self._lockout.get("failures") or 0) + 1
        locked_until = self._lockout.get("locked_until")
        if failures >= max_failures:
            locked_until = now_epoch + lockout_seconds
            failures = 0  # fresh count after the lock expires
        self._lockout = {
            "failures": failures,
            "locked_until": locked_until,
        }
        self._save()
        return self.login_lockout()

    def clear_login_failures(self) -> None:
        self._lockout = {"failures": 0, "locked_until": None}
        self._save()


# ----------------------------------------------------------------------
# Trade plans (Phase 3)
# ----------------------------------------------------------------------

DEFAULT_TRADE_PLAN_FILE = Path(
    os.environ.get(
        "TRADING_AI_TRADE_PLAN_FILE",
        _BACKEND_DIR / "data" / "runtime" / "trade_plans.json",
    )
)


class TradePlanStore:
    """Stored executable trade plans (Phase 3).

    Each record is a TradePlan document: levels, engine numbers,
    management rules and lifecycle status. No image bytes are ever
    stored — a plan only references an analysis by id.

    Persistence is the ``trade_plans`` collection of the store's
    repository. An explicit ``runtime_path`` keeps the legacy JSON
    file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_TRADE_PLAN_FILE
        )
        self._plans: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("trade_plans"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._plans[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "trade_plans")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._plans[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "trade_plans", list(self._plans.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"trade_plans": list(self._plans.values())},
            prefix="trade-plans-",
        )

    def create(self, plan: dict) -> dict:
        """Store a new trade plan document (already validated)."""
        self._plans[plan["id"]] = plan
        self._save()
        return plan

    def get(self, plan_id: str) -> dict | None:
        return self._plans.get(plan_id)

    def list(self, limit: int = 50) -> list[dict]:
        """Most recent trade plans first."""
        ordered = sorted(
            self._plans.values(),
            key=lambda p: p.get("created_at", ""),
            reverse=True,
        )
        return ordered[:limit]

    def update(self, plan: dict) -> dict:
        """Persist an updated trade plan document (e.g. status change)."""
        self._plans[plan["id"]] = plan
        self._save()
        return plan

    def delete(self, plan_id: str) -> bool:
        if plan_id not in self._plans:
            return False
        del self._plans[plan_id]
        self._save()
        return True


# ----------------------------------------------------------------------
# Monitoring sessions (Phase 4)
# ----------------------------------------------------------------------

DEFAULT_MONITORING_FILE = Path(
    os.environ.get(
        "TRADING_AI_MONITORING_FILE",
        _BACKEND_DIR / "data" / "runtime" / "monitoring_sessions.json",
    )
)


class MonitoringSessionStore:
    """Stored monitoring sessions (Phase 4).

    Each record is a MonitoringSession document: state,
    per-rule condition statuses, what is missing while WAITING, the
    engine-validated levels once confirmed, the open trade's
    management triggers, and the append-only instruction log.

    Persistence is the ``monitoring_sessions`` collection of the
    store's repository. An explicit ``runtime_path`` keeps the
    legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_MONITORING_FILE
        )
        self._sessions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("monitoring_sessions"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._sessions[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "sessions")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._sessions[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "monitoring_sessions", list(self._sessions.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"sessions": list(self._sessions.values())},
            prefix="monitoring-",
        )

    def create(self, session: dict) -> dict:
        """Store a new monitoring session document."""
        self._sessions[session["id"]] = session
        self._save()
        return session

    def get(self, session_id: str) -> dict | None:
        return self._sessions.get(session_id)

    def list(self, limit: int = 50) -> list[dict]:
        """Most recent sessions first."""
        ordered = sorted(
            self._sessions.values(),
            key=lambda s: s.get("created_at", ""),
            reverse=True,
        )
        return ordered[:limit]

    def update(self, session: dict) -> dict:
        """Persist an updated session document (state, log, ...)."""
        self._sessions[session["id"]] = session
        self._save()
        return session

    def delete(self, session_id: str) -> bool:
        if session_id not in self._sessions:
            return False
        del self._sessions[session_id]
        self._save()
        return True


# ----------------------------------------------------------------------
# Voice sessions (Phase 5)
# ----------------------------------------------------------------------

DEFAULT_VOICE_SESSION_FILE = Path(
    os.environ.get(
        "TRADING_AI_VOICE_FILE",
        _BACKEND_DIR / "data" / "runtime" / "voice_sessions.json",
    )
)

DEFAULT_VOICE_AUDIO_DIR = Path(
    os.environ.get(
        "TRADING_AI_VOICE_DIR",
        _BACKEND_DIR / "data" / "runtime" / "voice",
    )
)


class VoiceSessionStore:
    """Stored voice sessions (Phase 5).

    Each record is a VoiceSession document: linked
    monitoring session, recording flag, mode, and the transcript
    (trader + assistant turns). The transcript is always kept — it
    is the record of what was said. Audio files live only when
    recording is enabled, under
    ``backend/data/runtime/voice/<session_id>/`` (gitignored);
    that is local disk in every mode — production object storage
    for audio is an open item, not part of the Postgres step.

    Persistence is the ``voice_sessions`` collection of the
    store's repository. An explicit ``runtime_path`` keeps the
    legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        audio_dir: Path | str = DEFAULT_VOICE_AUDIO_DIR,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_VOICE_SESSION_FILE
        )
        self.audio_dir = Path(audio_dir)
        self._sessions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("voice_sessions"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._sessions[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "sessions")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._sessions[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "voice_sessions", list(self._sessions.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"sessions": list(self._sessions.values())},
            prefix="voice-",
        )

    def create(self, session: dict) -> dict:
        """Store a new voice session document (already validated)."""
        self._sessions[session["id"]] = session
        self._save()
        return session

    def get(self, session_id: str) -> dict | None:
        return self._sessions.get(session_id)

    def list(self, limit: int = 50) -> list[dict]:
        """Most recent voice sessions first."""
        ordered = sorted(
            self._sessions.values(),
            key=lambda s: s.get("created_at", ""),
            reverse=True,
        )
        return ordered[:limit]

    def update(self, session: dict) -> dict:
        """Persist an updated voice session document."""
        self._sessions[session["id"]] = session
        self._save()
        return session

    def delete(self, session_id: str) -> bool:
        """Delete a voice session and its recorded audio files."""
        if session_id not in self._sessions:
            return False
        del self._sessions[session_id]
        self._save()
        self.delete_recordings(session_id)
        return True

    def save_recording(
        self, session_id: str, filename: str, audio_bytes: bytes
    ) -> str:
        """Store one recorded audio file for a session.

        Returns the relative path recorded on the turn
        (``<session_id>/<filename>``), relative to the voice audio
        directory. Only called when recording is enabled.
        """
        session_dir = self.audio_dir / session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        path = session_dir / filename
        with open(path, "wb") as fh:
            fh.write(audio_bytes)
        return f"{session_id}/{filename}"

    def delete_recordings(self, session_id: str) -> None:
        """Remove every recorded audio file for a session."""
        import shutil

        session_dir = self.audio_dir / session_id
        if session_dir.is_dir():
            shutil.rmtree(session_dir, ignore_errors=True)


# ----------------------------------------------------------------------
# Notifications (Phase 5)
# ----------------------------------------------------------------------

DEFAULT_NOTIFICATION_FILE = Path(
    os.environ.get(
        "TRADING_AI_NOTIFICATION_FILE",
        _BACKEND_DIR / "data" / "runtime" / "notifications.json",
    )
)


class NotificationStore:
    """Stored notifications (Phase 5).

    Each record is a Notification document: type,
    title, body, linked ids, and the read flag. Newest first.

    Persistence is the ``notifications`` collection of the
    store's repository. An explicit ``runtime_path`` keeps the
    legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_NOTIFICATION_FILE
        )
        self._notifications: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("notifications"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._notifications[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "notifications")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._notifications[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "notifications", list(self._notifications.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"notifications": list(self._notifications.values())},
            prefix="notifications-",
        )

    def create(self, payload: dict) -> dict:
        """Store a new notification; adds id, created_at, read=False."""
        from datetime import datetime, timezone

        stored = {
            "id": _new_id(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "read": False,
            **payload,
        }
        self._notifications[stored["id"]] = stored
        self._save()
        return stored

    def get(self, notification_id: str) -> dict | None:
        return self._notifications.get(notification_id)

    def list(self, limit: int = 50, unread_only: bool = False) -> list[dict]:
        """Most recent notifications first."""
        ordered = sorted(
            self._notifications.values(),
            key=lambda n: n.get("created_at", ""),
            reverse=True,
        )
        if unread_only:
            ordered = [n for n in ordered if not n.get("read")]
        return ordered[:limit]

    def mark_read(self, notification_id: str) -> dict | None:
        """Mark one notification read; None when it does not exist."""
        raw = self._notifications.get(notification_id)
        if raw is None:
            return None
        raw["read"] = True
        self._save()
        return raw

    def mark_all_read(self) -> int:
        """Mark every notification read; returns how many changed."""
        changed = 0
        for raw in self._notifications.values():
            if not raw.get("read"):
                raw["read"] = True
                changed += 1
        if changed:
            self._save()
        return changed


# ----------------------------------------------------------------------
# Journal entries (Phase 5, minimal)
# ----------------------------------------------------------------------

DEFAULT_JOURNAL_FILE = Path(
    os.environ.get(
        "TRADING_AI_JOURNAL_FILE",
        _BACKEND_DIR / "data" / "runtime" / "journal.json",
    )
)


class JournalStore:
    """Stored journal entries (Phase 6: first-class store).

    This is the ONE journal every writer lands in:

    * ``trade_plan_close`` — a trade plan closed with an outcome in R
      (``POST /trade-plans/{id}/status`` to ``closed``).
    * ``monitoring_exit`` — a monitoring session reached EXITED with
      an outcome in R (``POST /monitoring/sessions/{id}/tick``).
    * ``voice_log`` — "log this trade" / "mark exit" from a voice
      session (Phase 5). The voice-session link is cleared, not the
      entry, when the voice session is deleted.
    * ``user_took_trade`` — the trader took an AI-called entry in
      their broker (Feature 11). The entry is open until the
      trader closes it; closing writes the outcome in R.
    * ``user_closed_trade`` — the trader closed a trade with no
      open "took trade" entry (Feature 11); a closed entry is
      written once.
    * ``backtest`` — reserved: backtest trades are stored separately
      in ``BacktestStore`` and NEVER land in the journal, so live
      performance can never be polluted by a backtest. The
      performance module refuses any ``backtest`` entry anyway.

    Entry shape (see the ``journal_entries`` table in
    ``backend/migrations/001_initial.sql``): id, created_at, instrument, timeframe,
    direction, entry, stop_loss, take_profit, strategy_name,
    outcome_r, status (``open`` | ``closed``), closed_at, source,
    and links (trade_plan_id, monitoring_session_id,
    voice_session_id, analysis_id) when one exists. Open entries
    have ``outcome_r`` None and are never counted in performance.
    Feature 12 adds two fields: ``ai_notes`` — the AI's own words
    for the trade (its latest instruction, or the linked
    analysis's spoken instruction; empty when the AI never spoke
    about the trade, never invented) — and ``session`` — the
    trading session in effect when the trade was logged
    (``performance.session_for_time``). Older entries predate
    both fields; performance derives the session from the entry's
    timestamp and treats missing notes as empty.

    Persistence is the ``journal_entries`` collection of the
    store's repository. An explicit ``runtime_path`` keeps the
    legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_JOURNAL_FILE
        )
        self._entries: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("journal_entries"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._entries[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "entries")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._entries[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "journal_entries", list(self._entries.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"entries": list(self._entries.values())},
            prefix="journal-",
        )

    def create(self, entry: dict) -> dict:
        """Store a new journal entry; adds id and created_at."""
        from datetime import datetime, timezone

        stored = {
            "id": _new_id(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "open",
            "outcome_r": None,
            "closed_at": None,
            **entry,
        }
        self._entries[stored["id"]] = stored
        self._save()
        return stored

    def get(self, entry_id: str) -> dict | None:
        return self._entries.get(entry_id)

    def list(
        self,
        limit: int = 50,
        *,
        strategy: str | None = None,
        instrument: str | None = None,
    ) -> list[dict]:
        """Most recent journal entries first, optionally filtered.

        ``strategy`` matches ``strategy_name`` exactly; ``instrument``
        matches ``instrument`` exactly. Backtest trades are never
        stored here, so the list is live trades only.
        """
        ordered = sorted(
            self._entries.values(),
            key=lambda e: e.get("created_at", ""),
            reverse=True,
        )
        if strategy is not None:
            ordered = [e for e in ordered if e.get("strategy_name") == strategy]
        if instrument is not None:
            ordered = [e for e in ordered if e.get("instrument") == instrument]
        return ordered[:limit]

    def find_closed_for_trade_plan(self, trade_plan_id: str) -> dict | None:
        """The closed journal entry for one trade plan, if any.

        A plan closes once — this is the idempotency guard so a
        close recorded by the monitoring loop is not recorded again
        by the status endpoint (or vice versa).
        """
        for entry in self._entries.values():
            if (
                entry.get("trade_plan_id") == trade_plan_id
                and entry.get("status") == "closed"
            ):
                return entry
        return None

    def find_open_for_trade_plan(self, trade_plan_id: str) -> dict | None:
        """The still-open journal entry for one trade plan, if any.

        Feature 11: the trader logged the trade as taken ("I took
        this trade", source ``user_took_trade``) and it has not
        closed yet. A later close — loop exit, status endpoint, or
        "I closed it" — closes this entry in place instead of
        writing a second row for the same trade.
        """
        for entry in self._entries.values():
            if (
                entry.get("trade_plan_id") == trade_plan_id
                and entry.get("status") == "open"
            ):
                return entry
        return None

    def find_open_for_monitoring_session(
        self, monitoring_session_id: str
    ) -> dict | None:
        """The still-open journal entry for one monitoring session.

        Same purpose as :meth:`find_open_for_trade_plan`, for
        trades the loop manages without a linked trade plan.
        """
        for entry in self._entries.values():
            if (
                entry.get("monitoring_session_id") == monitoring_session_id
                and entry.get("status") == "open"
            ):
                return entry
        return None

    def delete(self, entry_id: str) -> bool:
        if entry_id not in self._entries:
            return False
        del self._entries[entry_id]
        self._save()
        return True

    def update(self, entry: dict) -> dict:
        """Persist an updated journal entry (e.g. closed with outcome)."""
        self._entries[entry["id"]] = entry
        self._save()
        return entry

    def open_entries(
        self, voice_session_id: str | None = None
    ) -> list[dict]:
        """Open entries, optionally for one voice session, oldest first."""
        entries = [
            e
            for e in self._entries.values()
            if e.get("status") == "open"
        ]
        if voice_session_id is not None:
            entries = [
                e
                for e in entries
                if e.get("voice_session_id") == voice_session_id
            ]
        return sorted(entries, key=lambda e: e.get("created_at", ""))

    def clear_voice_link(self, voice_session_id: str) -> None:
        """Detach journal entries from a deleted voice session.

        The entries survive (they are the trader's journal); only
        the voice-session link is cleared.
        """
        changed = False
        for entry in self._entries.values():
            if entry.get("voice_session_id") == voice_session_id:
                entry["voice_session_id"] = None
                changed = True
        if changed:
            self._save()


# ----------------------------------------------------------------------
# Backtest runs (Phase 6)
# ----------------------------------------------------------------------

DEFAULT_BACKTEST_FILE = Path(
    os.environ.get(
        "TRADING_AI_BACKTEST_FILE",
        _BACKEND_DIR / "data" / "runtime" / "backtests.json",
    )
)


class BacktestStore:
    """Stored backtest runs (Phase 6).

    Each record is one ``run_backtest`` result (strategy, instrument,
    timeframe, candle source + origin, trade list with entry/exit
    bars and exit reasons, signals, metrics for that run only, and
    the labelling note) plus id and created_at.

    Backtest trades live ONLY here — never in the journal, and never
    counted in GET /performance. A backtest result is a description
    of the tested history, never a promise about live trading.

    Persistence is the ``backtest_runs`` collection of the
    store's repository. An explicit ``runtime_path`` keeps the
    legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_BACKTEST_FILE
        )
        self._runs: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("backtest_runs"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._runs[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "runs")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._runs[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "backtest_runs", list(self._runs.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"runs": list(self._runs.values())},
            prefix="backtests-",
        )

    def create(self, run: dict) -> dict:
        """Store a backtest run; adds id and created_at."""
        from datetime import datetime, timezone

        stored = {
            "id": _new_id(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            **run,
        }
        self._runs[stored["id"]] = stored
        self._save()
        return stored

    def get(self, run_id: str) -> dict | None:
        return self._runs.get(run_id)

    def list(self, limit: int = 50) -> list[dict]:
        """Most recent backtest runs first."""
        ordered = sorted(
            self._runs.values(),
            key=lambda r: r.get("created_at", ""),
            reverse=True,
        )
        return ordered[:limit]


# ----------------------------------------------------------------------
# Scorecard calls (audit fix Step 5)
# ----------------------------------------------------------------------

DEFAULT_SCORECARD_FILE = Path(
    os.environ.get(
        "TRADING_AI_SCORECARD_FILE",
        _BACKEND_DIR / "data" / "runtime" / "scorecard_calls.json",
    )
)


class ScorecardStore:
    """Captured ENTER calls and their measured outcomes (Step 5).

    Each record is one ``scorecard.build_call`` document: the call
    as presented (strategy, session, instrument, models, second-
    model agreement, HTF/LTF alignment, levels, timestamp) plus
    its deterministic resolution against subsequent closed candles
    once that runs. Calls are captured whether or not the trader
    took them; resolution never invents candles or outcomes.

    Persistence is the ``scorecard_calls`` collection of the
    store's repository (Postgres table ``scorecard_calls``,
    migration 002, when ``DATABASE_URL`` is set; in-memory fake in
    dev). An explicit ``runtime_path`` keeps the legacy JSON file
    (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_SCORECARD_FILE
        )
        self._calls: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("scorecard_calls"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._calls[raw["id"]] = raw
            return
        records = _read_store_list(self.runtime_path, "calls")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._calls[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "scorecard_calls", list(self._calls.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {"calls": list(self._calls.values())},
            prefix="scorecard-",
        )

    def record(self, call: dict) -> dict:
        """Capture one ENTER call; adds an id. One per analysis.

        A second capture for the same ``analysis_id`` returns the
        existing record instead of double-counting the call.
        """
        analysis_id = call.get("analysis_id")
        if analysis_id:
            for existing in self._calls.values():
                if existing.get("analysis_id") == analysis_id:
                    return existing
        stored = {"id": _new_id(), **call}
        self._calls[stored["id"]] = stored
        self._save()
        return stored

    def get(self, call_id: str) -> dict | None:
        return self._calls.get(call_id)

    def list(self, limit: int = 1000) -> list[dict]:
        """Most recent calls first."""
        ordered = sorted(
            self._calls.values(),
            key=lambda c: c.get("called_at", ""),
            reverse=True,
        )
        return ordered[:limit]

    def unresolved(self) -> list[dict]:
        """Calls still waiting for a resolution, oldest first."""
        return [
            call
            for call in sorted(
                self._calls.values(),
                key=lambda c: c.get("called_at", ""),
            )
            if call.get("resolution_status") == "unresolved"
        ]

    def update(self, call: dict) -> dict:
        """Persist a resolved/expired/attempted call document."""
        self._calls[call["id"]] = call
        self._save()
        return call


# ----------------------------------------------------------------------
# Broker orders + positions (Phase 7)
# ----------------------------------------------------------------------

DEFAULT_BROKER_FILE = Path(
    os.environ.get(
        "TRADING_AI_BROKER_FILE",
        _BACKEND_DIR / "data" / "runtime" / "broker.json",
    )
)


class BrokerStore:
    """Stored broker positions and the paper account (Phase 7).

    Document shape (JSON mode) / repository shape (repo mode)::

        {"account": {"balance": 10000.0, "currency": "USD"},
         "positions": [...]}

    Only PAPER positions live here. A live (OANDA) position is
    never stored as if it were paper: live positions are fetched
    from the broker when listed, and the paper account is never
    mixed with a live balance. The paper account starts at
    ``PAPER_ACCOUNT_BALANCE`` (default 10000).

    Decision D2 (10 Dec 2026): the app never places, modifies or
    cancels orders, so no orders are stored here at all — the
    ``orders`` key is gone, and positions can only ever be the ones
    already stored before D2 (no new position can be created,
    because positions were created by filled orders).

    Persistence: in repository mode the account is the
    ``broker_account`` meta value and the positions are the
    ``broker_positions`` collection. An explicit ``runtime_path``
    keeps the legacy JSON file (tests only).
    """

    def __init__(
        self,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_BROKER_FILE
        )
        try:
            starting_balance = float(
                os.environ.get("PAPER_ACCOUNT_BALANCE", "10000") or 10000
            )
        except (ValueError, TypeError) as exc:
            # Same class of bug as the stored-balance crash: a
            # non-numeric env value must fail loudly and name the
            # variable, not crash construction with a bare float().
            raise RuntimeError(
                "PAPER_ACCOUNT_BALANCE is not a number: "
                f"{os.environ.get('PAPER_ACCOUNT_BALANCE')!r} ({exc})"
            ) from exc
        self._account: dict = {
            "balance": starting_balance,
            "currency": "USD",
        }
        self._positions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._repo is not None:
            stored_account = self._repo.get_meta("broker_account")
            if isinstance(stored_account, dict):
                try:
                    self._account = {
                        "balance": float(
                            stored_account.get("balance", 10000.0)
                        ),
                        "currency": str(
                            stored_account.get("currency", "USD")
                        ),
                    }
                except (ValueError, TypeError) as exc:
                    raise CorruptStoreError(
                        "broker account in the database is corrupt "
                        f"(balance is not a number: {exc}); no data "
                        "was overwritten"
                    ) from exc
            for raw in self._repo.load_collection("broker_positions"):
                if isinstance(raw, dict) and raw.get("id"):
                    self._positions[raw["id"]] = raw
            return
        data = _read_json_document(self.runtime_path)
        if data is None:
            return
        if isinstance(data.get("account"), dict):
            try:
                self._account = {
                    "balance": float(data["account"].get("balance", 10000.0)),
                    "currency": str(data["account"].get("currency", "USD")),
                }
            except (ValueError, TypeError) as exc:
                # A stored balance that is not a number is
                # corruption of the account: quarantine the file
                # and fail loudly instead of crashing at startup.
                _fail_corrupt(
                    self.runtime_path,
                    f"account balance is not a number: {exc}",
                )
        if isinstance(data.get("positions"), list):
            for raw in data["positions"]:
                if isinstance(raw, dict) and raw.get("id"):
                    self._positions[raw["id"]] = raw

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.set_meta("broker_account", self._account)
            self._repo.save_collection(
                "broker_positions", list(self._positions.values())
            )
            return
        _atomic_write_json(
            self.runtime_path,
            {
                "account": self._account,
                "positions": list(self._positions.values()),
            },
            prefix="broker-",
        )

    # ------------------------------------------------------------ account

    def get_account(self) -> dict:
        """The paper account (balance + currency). A copy."""
        return dict(self._account)

    def adjust_balance(self, amount: float) -> dict:
        """Adjust the paper balance by a realised amount (can be
        negative) and persist it. Returns the updated account.

        Kept for the store API; nothing in the app calls it any
        more (Decision D2 — no orders, so no realised closes).
        """
        self._account["balance"] = round(
            self._account["balance"] + amount, 2
        )
        self._save()
        return dict(self._account)

    # ------------------------------------------------------------ positions

    def create_position(self, position: dict) -> dict:
        self._positions[position["id"]] = position
        self._save()
        return position

    def get_position(self, position_id: str) -> dict | None:
        return self._positions.get(position_id)

    def list_positions(
        self, limit: int = 50, *, open_only: bool = False
    ) -> list[dict]:
        ordered = sorted(
            self._positions.values(),
            key=lambda p: p.get("created_at", ""),
            reverse=True,
        )
        if open_only:
            ordered = [p for p in ordered if p.get("status") == "open"]
        return ordered[:limit]

    def update_position(self, position: dict) -> dict:
        self._positions[position["id"]] = position
        self._save()
        return position

    def find_open_position_for_trade_plan(
        self, trade_plan_id: str
    ) -> dict | None:
        for position in self._positions.values():
            if (
                position.get("trade_plan_id") == trade_plan_id
                and position.get("status") == "open"
            ):
                return position
        return None


class StrategyStore:
    """Load/save trading plans.

    Document shape (JSON mode)::

        {"active_id": "default", "plans": [{...TradingPlan fields...}]}

    ``active_id`` is the id of the plan the engine enforces, or ``None``
    when no plan is active. In repository mode the plans are the
    ``strategies`` collection and ``active_id`` is the
    ``active_strategy_id`` meta value. A fresh repository is seeded
    from the seed file (``backend/data/strategies.json``) when it
    exists, otherwise from the built-in default plan in
    ``models.DEFAULT_PLAN`` — the same read order the JSON store
    had (runtime, seed, built-in default).
    """

    def __init__(
        self,
        seed_path: Path | str | None = None,
        runtime_path: Path | str | None = None,
        *,
        repo: Repository | None = None,
    ) -> None:
        self._repo = _resolve_repo(repo, runtime_path)
        self.seed_path = (
            Path(seed_path) if seed_path is not None else DEFAULT_SEED_PATH
        )
        self.runtime_path = (
            Path(runtime_path)
            if runtime_path is not None
            else DEFAULT_RUNTIME_PATH
        )
        self._plans: dict[str, TradingPlan] = {}
        self._active_id: str | None = None
        self._load()

    # ------------------------------------------------------------ load

    def _read_document(self, path: Path) -> dict | None:
        # A missing file is a fresh start (None). A corrupt file is
        # quarantined and raises CorruptStoreError — it must never
        # fall through to the seed and then be overwritten with the
        # seed's plans on the next save.
        data = _read_json_document(path)
        if data is None:
            return None
        if not isinstance(data.get("plans"), list):
            _fail_corrupt(path, "expected a list under 'plans'")
        return data

    def _seed_plans(self) -> tuple[dict[str, TradingPlan], str | None]:
        """Plans for a fresh repository: seed file, else default.

        A corrupt seed file raises CorruptStoreError (it must never
        be silently skipped and then overwritten by a save).
        """
        doc = self._read_document(self.seed_path)
        if doc is not None:
            plans: dict[str, TradingPlan] = {}
            for raw in doc["plans"]:
                try:
                    plan = TradingPlan(**raw)
                except Exception:
                    # A corrupt entry must not take the whole store down.
                    continue
                plans[plan.id] = plan
            if plans:
                return plans, doc.get("active_id")
        return {DEFAULT_PLAN.id: DEFAULT_PLAN}, DEFAULT_PLAN_ID

    def _load(self) -> None:
        if self._repo is not None:
            for raw in self._repo.load_collection("strategies"):
                if not isinstance(raw, dict):
                    continue
                try:
                    plan = TradingPlan(**raw)
                except Exception:
                    # A corrupt entry must not take the whole store down.
                    continue
                self._plans[plan.id] = plan
            self._active_id = self._repo.get_meta("active_strategy_id")
            if not self._plans:
                self._plans, self._active_id = self._seed_plans()
                self._save()
            return
        for path in (self.runtime_path, self.seed_path):
            doc = self._read_document(path)
            if doc is None:
                continue
            for raw in doc["plans"]:
                try:
                    plan = TradingPlan(**raw)
                except Exception:
                    # A corrupt entry must not take the whole store down.
                    continue
                self._plans[plan.id] = plan
            self._active_id = doc.get("active_id")
            if self._plans:
                return
        # No usable file at all: fall back to the built-in default plan.
        self._plans = {DEFAULT_PLAN.id: DEFAULT_PLAN}
        self._active_id = DEFAULT_PLAN_ID

    # ------------------------------------------------------------ save

    def _save(self) -> None:
        if self._repo is not None:
            self._repo.save_collection(
                "strategies",
                [p.model_dump(mode="json") for p in self._plans.values()],
            )
            self._repo.set_meta("active_strategy_id", self._active_id)
            return
        _atomic_write_json(
            self.runtime_path,
            {
                "active_id": self._active_id,
                "plans": [
                    p.model_dump(mode="json") for p in self._plans.values()
                ],
            },
            prefix="strategies-",
        )

    # ------------------------------------------------------------ API

    def list(self) -> list[TradingPlan]:
        return list(self._plans.values())

    def get(self, plan_id: str) -> TradingPlan | None:
        return self._plans.get(plan_id)

    def get_active(self) -> TradingPlan | None:
        if self._active_id is None:
            return None
        return self._plans.get(self._active_id)

    def active_id(self) -> str | None:
        return self._active_id

    def create(self, data: TradingPlanCreate) -> TradingPlan:
        plan = TradingPlan(id=_new_id(), **data.model_dump(mode="json"))
        self._plans[plan.id] = plan
        self._save()
        return plan

    def update(self, plan_id: str, data: TradingPlanCreate) -> TradingPlan | None:
        if plan_id not in self._plans:
            return None
        plan = TradingPlan(id=plan_id, **data.model_dump(mode="json"))
        self._plans[plan_id] = plan
        self._save()
        return plan

    def delete(self, plan_id: str) -> bool:
        if plan_id not in self._plans:
            return False
        del self._plans[plan_id]
        if self._active_id == plan_id:
            self._active_id = None
        self._save()
        return True

    def activate(self, plan_id: str) -> TradingPlan | None:
        plan = self._plans.get(plan_id)
        if plan is None:
            return None
        self._active_id = plan_id
        self._save()
        return plan

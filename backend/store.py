"""JSON-file store for saved trading plans (Phase 1, local dev).

Two files, two roles:

* **Seed** — ``backend/data/strategies.json``. Committed to git. Ships
  the brief's default plan so a fresh checkout always has a plan.
* **Runtime** — ``backend/data/runtime/strategies.json``. Written by the
  API on every mutation. The ``runtime/`` directory is gitignored, so
  local edits never land in the repository by accident.

Read order: runtime file if it exists, otherwise the seed file,
otherwise the built-in default plan from ``models.DEFAULT_PLAN``.
Writes always go to the runtime file, atomically (temp file + rename).

This is the local-dev store only. When the database is connected, this
module is replaced by the Supabase layer — the tables already exist in
``supabase/schema.sql`` (``strategies``) and the API shapes stay the
same. See ``backend/README.md`` for the migration path.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from models import DEFAULT_PLAN, DEFAULT_PLAN_ID, TradingPlan, TradingPlanCreate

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
    """Append-only log of chart analyses (Phase 2, local dev).

    Each record is metadata only: filename, size, timestamp, the plan
    enforced, the verdict, the checklist and the engine numbers. The
    image bytes are never stored — the chart belongs to the trader and
    is processed in memory only.

    One file: ``backend/data/runtime/analyses.json`` (gitignored). When
    the database is connected, this is replaced by the ``analyses``
    table in ``supabase/schema.sql`` behind the same method names.
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_ANALYSIS_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self._entries: list[dict] = []
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "analyses")
        if records is not None:
            self._entries = records

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"analyses": self._entries}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="analyses-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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
# Trade plans (Phase 3)
# ----------------------------------------------------------------------

DEFAULT_TRADE_PLAN_FILE = Path(
    os.environ.get(
        "TRADING_AI_TRADE_PLAN_FILE",
        _BACKEND_DIR / "data" / "runtime" / "trade_plans.json",
    )
)


class TradePlanStore:
    """Stored executable trade plans (Phase 3, local dev).

    One file: ``backend/data/runtime/trade_plans.json`` (gitignored).
    Each record is a TradePlan document: levels, engine numbers,
    management rules and lifecycle status. No image bytes are ever
    stored — a plan only references an analysis by id.

    When the database is connected, this is replaced by a Supabase
    table behind the same method names.
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_TRADE_PLAN_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self._plans: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "trade_plans")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._plans[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"trade_plans": list(self._plans.values())}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="trade-plans-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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
    """Stored monitoring sessions (Phase 4, local dev).

    One file: ``backend/data/runtime/monitoring_sessions.json``
    (gitignored). Each record is a MonitoringSession document: state,
    per-rule condition statuses, what is missing while WAITING, the
    engine-validated levels once confirmed, the open trade's
    management triggers, and the append-only instruction log.

    When the database is connected, this is replaced by a Supabase
    table behind the same method names.
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_MONITORING_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self._sessions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "sessions")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._sessions[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"sessions": list(self._sessions.values())}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="monitoring-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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
    """Stored voice sessions (Phase 5, local dev).

    One file: ``backend/data/runtime/voice_sessions.json``
    (gitignored). Each record is a VoiceSession document: linked
    monitoring session, recording flag, mode, and the transcript
    (trader + assistant turns). The transcript is always kept — it
    is the record of what was said. Audio files live only when
    recording is enabled, under
    ``backend/data/runtime/voice/<session_id>/`` (gitignored);
    production storage is the trader's private Supabase storage
    bucket (see docs/VOICE.md and supabase/schema.sql).

    When the database is connected, this is replaced by a Supabase
    layer behind the same method names.
    """

    def __init__(
        self,
        runtime_path: Path | str = DEFAULT_VOICE_SESSION_FILE,
        audio_dir: Path | str = DEFAULT_VOICE_AUDIO_DIR,
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self.audio_dir = Path(audio_dir)
        self._sessions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "sessions")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._sessions[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"sessions": list(self._sessions.values())}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="voice-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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
    """Stored notifications (Phase 5, local dev).

    One file: ``backend/data/runtime/notifications.json``
    (gitignored). Each record is a Notification document: type,
    title, body, linked ids, and the read flag. Newest first.

    When the database is connected, this is replaced by a Supabase
    table behind the same method names.
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_NOTIFICATION_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self._notifications: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "notifications")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._notifications[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"notifications": list(self._notifications.values())}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="notifications-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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

    One file: ``backend/data/runtime/journal.json`` (gitignored).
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
    ``supabase/schema.sql``): id, created_at, instrument, timeframe,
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
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_JOURNAL_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self._entries: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "entries")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._entries[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"entries": list(self._entries.values())}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="journal-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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
    """Stored backtest runs (Phase 6, local dev).

    One file: ``backend/data/runtime/backtests.json`` (gitignored).
    Each record is one ``run_backtest`` result (strategy, instrument,
    timeframe, candle source + origin, trade list with entry/exit
    bars and exit reasons, signals, metrics for that run only, and
    the labelling note) plus id and created_at.

    Backtest trades live ONLY here — never in the journal, and never
    counted in GET /performance. A backtest result is a description
    of the tested history, never a promise about live trading.

    When the database is connected, this is replaced by a Supabase
    table behind the same method names.
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_BACKTEST_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
        self._runs: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        records = _read_store_list(self.runtime_path, "runs")
        if records is not None:
            for raw in records:
                if isinstance(raw, dict) and raw.get("id"):
                    self._runs[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"runs": list(self._runs.values())}
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="backtests-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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
# Broker orders + positions (Phase 7)
# ----------------------------------------------------------------------

DEFAULT_BROKER_FILE = Path(
    os.environ.get(
        "TRADING_AI_BROKER_FILE",
        _BACKEND_DIR / "data" / "runtime" / "broker.json",
    )
)


class BrokerStore:
    """Stored broker orders, positions and the paper account (Phase 7).

    One file: ``backend/data/runtime/broker.json`` (gitignored).
    Document shape::

        {"account": {"balance": 10000.0, "currency": "USD"},
         "orders": [...], "positions": [...]}

    Only PAPER orders and positions live here. A live (OANDA) order
    is never stored as if it were paper: live orders are fetched
    from the broker when listed, and the paper account is never
    mixed with a live balance. The paper account starts at
    ``PAPER_ACCOUNT_BALANCE`` (default 10000) and is adjusted only
    by realised paper closes (outcome in R x the order's risk
    amount) — never by a live trade.

    When the database is connected, this is replaced by a Supabase
    table behind the same method names.
    """

    def __init__(
        self, runtime_path: Path | str = DEFAULT_BROKER_FILE
    ) -> None:
        self.runtime_path = Path(runtime_path)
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
        self._orders: dict[str, dict] = {}
        self._positions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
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
        if isinstance(data.get("orders"), list):
            for raw in data["orders"]:
                if isinstance(raw, dict) and raw.get("id"):
                    self._orders[raw["id"]] = raw
        if isinstance(data.get("positions"), list):
            for raw in data["positions"]:
                if isinstance(raw, dict) and raw.get("id"):
                    self._positions[raw["id"]] = raw

    def _save(self) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "account": self._account,
            "orders": list(self._orders.values()),
            "positions": list(self._positions.values()),
        }
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="broker-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    # ------------------------------------------------------------ account

    def get_account(self) -> dict:
        """The paper account (balance + currency). A copy."""
        return dict(self._account)

    def adjust_balance(self, amount: float) -> dict:
        """Adjust the paper balance by a realised amount (can be
        negative) and persist it. Returns the updated account."""
        self._account["balance"] = round(
            self._account["balance"] + amount, 2
        )
        self._save()
        return dict(self._account)

    # ------------------------------------------------------------ orders

    def create_order(self, order: dict) -> dict:
        self._orders[order["id"]] = order
        self._save()
        return order

    def get_order(self, order_id: str) -> dict | None:
        return self._orders.get(order_id)

    def list_orders(self, limit: int = 50) -> list[dict]:
        ordered = sorted(
            self._orders.values(),
            key=lambda o: o.get("created_at", ""),
            reverse=True,
        )
        return ordered[:limit]

    def update_order(self, order: dict) -> dict:
        self._orders[order["id"]] = order
        self._save()
        return order

    def find_order_for_trade_plan(self, trade_plan_id: str) -> dict | None:
        """The live (non-cancelled) order placed from one trade plan.

        The idempotency guard for the execution gate: a plan that
        already has an order linked returns that order instead of
        placing a second one. A cancelled order does not block a
        fresh placement.
        """
        for order in self._orders.values():
            if (
                order.get("trade_plan_id") == trade_plan_id
                and order.get("status") != "cancelled"
            ):
                return order
        return None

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
    """Load/save trading plans as one JSON document.

    Document shape::

        {"active_id": "default", "plans": [{...TradingPlan fields...}]}

    ``active_id`` is the id of the plan the engine enforces, or ``None``
    when no plan is active.
    """

    def __init__(
        self,
        seed_path: Path | str = DEFAULT_SEED_PATH,
        runtime_path: Path | str = DEFAULT_RUNTIME_PATH,
    ) -> None:
        self.seed_path = Path(seed_path)
        self.runtime_path = Path(runtime_path)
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

    def _load(self) -> None:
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
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "active_id": self._active_id,
            "plans": [p.model_dump(mode="json") for p in self._plans.values()],
        }
        fd, tmp_name = tempfile.mkstemp(
            dir=self.runtime_path.parent, prefix="strategies-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self.runtime_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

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

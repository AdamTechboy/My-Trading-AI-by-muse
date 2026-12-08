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
        try:
            with open(self.runtime_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict) and isinstance(data.get("analyses"), list):
            self._entries = data["analyses"]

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
        try:
            with open(self.runtime_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict) and isinstance(data.get("trade_plans"), list):
            for raw in data["trade_plans"]:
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
        try:
            with open(self.runtime_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict) and isinstance(data.get("sessions"), list):
            for raw in data["sessions"]:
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
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("plans"), list):
            return None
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

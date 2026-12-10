"""Supabase-backed implementations of the existing JSON store interfaces.

The database schema intentionally stores each domain object in a JSONB
payload column. This adapter preserves the current API/store contracts,
so trading logic and endpoint response shapes do not need to change.

This client is server-only and uses the service-role key. Never import it
from frontend code or expose its key through NEXT_PUBLIC_* variables.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from models import DEFAULT_PLAN, DEFAULT_PLAN_ID, TradingPlan, TradingPlanCreate


TABLES = {
    "strategies": "strategies",
    "analyses": "analyses",
    "trade_plans": "trade_plans",
    "monitoring": "monitoring_sessions",
    "voice": "voice_sessions",
    "notifications": "notifications",
    "journal": "journal_entries",
    "backtests": "backtests",
    "broker": "broker_records",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id() -> str:
    return uuid.uuid4().hex[:12]


class SupabaseStoreError(RuntimeError):
    """Raised when Supabase persistence fails; callers must not silently fall back."""


class _TableStore:
    def __init__(self, table: str) -> None:
        url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")).strip()
        if not url or not key:
            raise RuntimeError(
                "Supabase persistence requires SUPABASE_URL and "
                "SUPABASE_SECRET_KEY (or legacy SUPABASE_SERVICE_ROLE_KEY) on the backend."
            )
        self.table = table
        self.url = f"{url}/rest/v1/{table}"
        self.client = httpx.Client(
            timeout=httpx.Timeout(20.0, connect=8.0),
            headers={
                "apikey": key,
                **({} if key.startswith("sb_secret_") else {"Authorization": f"Bearer {key}"}),
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    def _request(self, method: str, *, params: dict | None = None,
                 body: Any = None, prefer: str | None = None) -> list[dict]:
        headers = {}
        if prefer:
            headers["Prefer"] = prefer
        try:
            response = self.client.request(
                method, self.url, params=params, json=body, headers=headers
            )
            response.raise_for_status()
            if not response.content:
                return []
            data = response.json()
            return data if isinstance(data, list) else [data]
        except (httpx.HTTPError, ValueError) as exc:
            detail = ""
            if isinstance(exc, httpx.HTTPStatusError):
                detail = f" (HTTP {exc.response.status_code}: {exc.response.text[:500]})"
            raise SupabaseStoreError(
                f"Supabase {self.table} {method} failed{detail}"
            ) from exc

    def get(self, record_id: str) -> dict | None:
        rows = self._request("GET", params={
            "select": "id,payload,created_at,updated_at",
            "id": f"eq.{record_id}", "limit": "1",
        })
        return rows[0]["payload"] if rows else None

    def rows(self, limit: int | None = None) -> list[dict]:
        # PostgREST applies a server-side max-row cap (commonly 1000).
        # Page explicitly so journal/performance lookups don't silently
        # truncate once the user's history grows beyond that cap.
        page_size = 1000
        output: list[dict] = []
        offset = 0
        while limit is None or len(output) < limit:
            count = page_size if limit is None else min(page_size, limit - len(output))
            params = {
                "select": "id,payload,created_at,updated_at",
                "order": "created_at.desc",
                "limit": str(count),
                "offset": str(offset),
            }
            batch = self._request("GET", params=params)
            output.extend(batch)
            if len(batch) < count:
                break
            offset += len(batch)
        return output if limit is None else output[:limit]

    def save(self, record: dict, *, record_id: str | None = None) -> dict:
        value = dict(record)
        rid = str(record_id or value.get("id") or _id())
        value["id"] = rid
        now = value.get("created_at") or _now()
        row = {
            "id": rid,
            "payload": value,
            "created_at": now,
            "updated_at": _now(),
        }
        result = self._request(
            "POST", params={"on_conflict": "id"}, body=row,
            prefer="resolution=merge-duplicates,return=representation",
        )
        return result[0]["payload"] if result else value

    def remove(self, record_id: str) -> bool:
        rows = self._request(
            "DELETE",
            params={"id": f"eq.{record_id}", "select": "id"},
            prefer="return=representation",
        )
        return bool(rows)


class SupabaseAnalysisStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["analyses"])

    def record(self, entry: dict) -> dict:
        return self.save({"id": _id(), "created_at": _now(), **entry})

    def list(self, limit: int = 20) -> list[dict]:
        return [r["payload"] for r in self.rows(limit)]

    def get(self, analysis_id: str) -> dict | None:
        return super().get(analysis_id)


class SupabaseTradePlanStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["trade_plans"])

    def create(self, plan: dict) -> dict:
        return self.save(plan)

    def get(self, plan_id: str) -> dict | None:
        return super().get(plan_id)

    def list(self, limit: int = 50) -> list[dict]:
        return [r["payload"] for r in self.rows(limit)]

    def update(self, plan: dict) -> dict:
        return self.save(plan)

    def delete(self, plan_id: str) -> bool:
        return self.remove(plan_id)


class SupabaseMonitoringSessionStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["monitoring"])

    def create(self, session: dict) -> dict:
        return self.save(session)

    def get(self, session_id: str) -> dict | None:
        return super().get(session_id)

    def list(self, limit: int = 50) -> list[dict]:
        return [r["payload"] for r in self.rows(limit)]

    def update(self, session: dict) -> dict:
        return self.save(session)

    def delete(self, session_id: str) -> bool:
        return self.remove(session_id)


class SupabaseVoiceSessionStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["voice"])

    def create(self, session: dict) -> dict:
        return self.save(session)

    def get(self, session_id: str) -> dict | None:
        return super().get(session_id)

    def list(self, limit: int = 50) -> list[dict]:
        return [r["payload"] for r in self.rows(limit)]

    def update(self, session: dict) -> dict:
        return self.save(session)

    def delete(self, session_id: str) -> bool:
        if self.get(session_id) is None:
            return False
        # Remove the object first; if Storage fails, retain the session
        # row so the user can retry instead of orphaning an audio object.
        self.delete_recordings(session_id)
        return self.remove(session_id)

    def save_recording(self, session_id: str, filename: str, audio_bytes: bytes) -> str:
        # Render's local filesystem is ephemeral. Audio storage must be
        # explicitly enabled with a private Supabase Storage bucket.
        bucket = os.environ.get("SUPABASE_VOICE_BUCKET", "").strip()
        if not bucket:
            raise SupabaseStoreError(
                "Voice recording storage is not configured. Set "
                "SUPABASE_VOICE_BUCKET to a private Storage bucket name."
            )
        key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ["SUPABASE_SERVICE_ROLE_KEY"]).strip()
        url = os.environ["SUPABASE_URL"].rstrip("/")
        object_path = f"{session_id}/{filename}"
        try:
            response = self.client.post(
                f"{url}/storage/v1/object/{quote(bucket)}/{quote(object_path, safe='/')}",
                content=audio_bytes,
                headers={
                    "apikey": key,
                    **({} if key.startswith("sb_secret_") else {"Authorization": f"Bearer {key}"}),
                    "Content-Type": "application/octet-stream",
                    "x-upsert": "true",
                },
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseStoreError("Supabase voice recording upload failed.") from exc
        return object_path

    def delete_recordings(self, session_id: str) -> None:
        bucket = os.environ.get("SUPABASE_VOICE_BUCKET", "").strip()
        if not bucket:
            return
        key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")).strip()
        if not key:
            raise SupabaseStoreError("Supabase voice recording deletion requires a server-side secret key.")
        url = os.environ["SUPABASE_URL"].rstrip("/")
        try:
            listing = self.client.post(
                f"{url}/storage/v1/object/list/{quote(bucket)}",
                json={"prefix": session_id, "limit": 100},
                headers={"apikey": key, **({} if key.startswith("sb_secret_") else {"Authorization": f"Bearer {key}"})},
            )
            listing.raise_for_status()
            names = [f"{session_id}/{item['name']}" for item in listing.json()]
            if names:
                deletion = self.client.delete(
                    f"{url}/storage/v1/object/{quote(bucket)}",
                    json={"prefixes": names},
                    headers={"apikey": key, **({} if key.startswith("sb_secret_") else {"Authorization": f"Bearer {key}"})},
                )
                deletion.raise_for_status()
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise SupabaseStoreError("Supabase voice recording deletion failed.") from exc


class SupabaseNotificationStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["notifications"])

    def create(self, payload: dict) -> dict:
        return self.save({"id": _id(), "created_at": _now(), "read": False, **payload})

    def get(self, notification_id: str) -> dict | None:
        return super().get(notification_id)

    def list(self, limit: int = 50, unread_only: bool = False) -> list[dict]:
        records = [r["payload"] for r in self.rows()]
        if unread_only:
            records = [r for r in records if not r.get("read")]
        return records[:limit]

    def mark_read(self, notification_id: str) -> dict | None:
        record = self.get(notification_id)
        if record is None:
            return None
        record["read"] = True
        return self.save(record)

    def mark_all_read(self) -> int:
        changed = 0
        for row in self.rows():
            record = row["payload"]
            if not record.get("read"):
                record["read"] = True
                self.save(record)
                changed += 1
        return changed


class SupabaseJournalStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["journal"])

    def create(self, entry: dict) -> dict:
        return self.save({
            "id": _id(), "created_at": _now(), "status": "open",
            "outcome_r": None, "closed_at": None, **entry,
        })

    def get(self, entry_id: str) -> dict | None:
        return super().get(entry_id)

    def list(self, limit: int = 50, *, strategy: str | None = None,
             instrument: str | None = None) -> list[dict]:
        entries = [r["payload"] for r in self.rows()]
        if strategy is not None:
            entries = [e for e in entries if e.get("strategy_name") == strategy]
        if instrument is not None:
            entries = [e for e in entries if e.get("instrument") == instrument]
        return entries[:limit]

    def find_closed_for_trade_plan(self, trade_plan_id: str) -> dict | None:
        return next((e for e in self.list(10000)
                     if e.get("trade_plan_id") == trade_plan_id
                     and e.get("status") == "closed"), None)

    def find_open_for_trade_plan(self, trade_plan_id: str) -> dict | None:
        return next((e for e in self.list(10000)
                     if e.get("trade_plan_id") == trade_plan_id
                     and e.get("status") == "open"), None)

    def find_open_for_monitoring_session(self, monitoring_session_id: str) -> dict | None:
        return next((e for e in self.list(10000)
                     if e.get("monitoring_session_id") == monitoring_session_id
                     and e.get("status") == "open"), None)

    def delete(self, entry_id: str) -> bool:
        return self.remove(entry_id)

    def update(self, entry: dict) -> dict:
        return self.save(entry)

    def open_entries(self, voice_session_id: str | None = None) -> list[dict]:
        entries = [e for e in self.list(10000) if e.get("status") == "open"]
        if voice_session_id is not None:
            entries = [e for e in entries if e.get("voice_session_id") == voice_session_id]
        return sorted(entries, key=lambda e: e.get("created_at", ""))

    def clear_voice_link(self, voice_session_id: str) -> None:
        for entry in self.list(10000):
            if entry.get("voice_session_id") == voice_session_id:
                entry["voice_session_id"] = None
                self.save(entry)


class SupabaseBacktestStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["backtests"])

    def create(self, run: dict) -> dict:
        return self.save({"id": _id(), "created_at": _now(), **run})

    def get(self, run_id: str) -> dict | None:
        return super().get(run_id)

    def list(self, limit: int = 50) -> list[dict]:
        return [r["payload"] for r in self.rows(limit)]


class SupabaseBrokerStore(_TableStore):
    ACCOUNT_ID = "__paper_account__"

    def __init__(self) -> None:
        super().__init__(TABLES["broker"])
        try:
            balance = float(os.environ.get("PAPER_ACCOUNT_BALANCE", "10000") or 10000)
        except ValueError as exc:
            raise RuntimeError("PAPER_ACCOUNT_BALANCE must be numeric.") from exc
        self._default_account = {"balance": balance, "currency": "USD"}

    def _account_record(self) -> dict:
        return super().get(self.ACCOUNT_ID) or {
            "id": self.ACCOUNT_ID, "record_type": "paper_account",
            **self._default_account,
        }

    def get_account(self) -> dict:
        record = self._account_record()
        return {"balance": float(record.get("balance", 10000)), "currency": record.get("currency", "USD")}

    def adjust_balance(self, amount: float) -> dict:
        account = self._account_record()
        account["balance"] = round(float(account.get("balance", 10000)) + amount, 2)
        self.save(account, record_id=self.ACCOUNT_ID)
        return self.get_account()

    def create_position(self, position: dict) -> dict:
        return self.save({"record_type": "paper_position", **position})

    def get_position(self, position_id: str) -> dict | None:
        return super().get(position_id)

    def list_positions(self, limit: int = 50, *, open_only: bool = False) -> list[dict]:
        positions = [r["payload"] for r in self.rows()
                     if r["payload"].get("record_type") == "paper_position"]
        if open_only:
            positions = [p for p in positions if p.get("status") == "open"]
        return positions[:limit]

    def update_position(self, position: dict) -> dict:
        return self.save({"record_type": "paper_position", **position})

    def find_open_position_for_trade_plan(self, trade_plan_id: str) -> dict | None:
        return next((p for p in self.list_positions(10000, open_only=True)
                     if p.get("trade_plan_id") == trade_plan_id), None)


class SupabaseStrategyStore(_TableStore):
    def __init__(self) -> None:
        super().__init__(TABLES["strategies"])
        # Match the JSON store's first-run behaviour: a fresh installation
        # gets the built-in default plan, persisted exactly once.
        if not self.rows():
            payload = DEFAULT_PLAN.model_dump(mode="json")
            payload["_active"] = True
            self.save(payload, record_id=DEFAULT_PLAN_ID)

    def _plans(self) -> list[TradingPlan]:
        plans = []
        for row in self.rows():
            payload = row["payload"]
            try:
                plans.append(TradingPlan(**{k: v for k, v in payload.items() if k != "_active"}))
            except Exception as exc:
                raise SupabaseStoreError(f"Stored strategy {row['id']} is invalid: {exc}") from exc
        return plans

    def list(self) -> list[TradingPlan]:
        return self._plans()

    def get(self, plan_id: str) -> TradingPlan | None:
        raw = super().get(plan_id)
        if raw is None:
            return None
        return TradingPlan(**{k: v for k, v in raw.items() if k != "_active"})

    def active_id(self) -> str | None:
        for row in self.rows():
            if row["payload"].get("_active"):
                return row["id"]
        return None

    def get_active(self) -> TradingPlan | None:
        active = self.active_id()
        return self.get(active) if active else None

    def create(self, data: TradingPlanCreate) -> TradingPlan:
        plan = TradingPlan(id=_id(), **data.model_dump(mode="json"))
        payload = plan.model_dump(mode="json")
        payload["_active"] = self.active_id() is None
        self.save(payload, record_id=plan.id)
        return plan

    def update(self, plan_id: str, data: TradingPlanCreate) -> TradingPlan | None:
        existing = self.get(plan_id)
        if existing is None:
            return None
        plan = TradingPlan(id=plan_id, **data.model_dump(mode="json"))
        old = super().get(plan_id) or {}
        payload = plan.model_dump(mode="json")
        payload["_active"] = bool(old.get("_active"))
        self.save(payload, record_id=plan_id)
        return plan

    def delete(self, plan_id: str) -> bool:
        was_active = self.active_id() == plan_id
        removed = self.remove(plan_id)
        if was_active:
            remaining = self.rows()
            if remaining:
                payload = remaining[0]["payload"]
                payload["_active"] = True
                self.save(payload, record_id=remaining[0]["id"])
        return removed

    def activate(self, plan_id: str) -> TradingPlan | None:
        plan = self.get(plan_id)
        if plan is None:
            return None
        for row in self.rows():
            payload = row["payload"]
            active = row["id"] == plan_id
            if bool(payload.get("_active")) != active:
                payload["_active"] = active
                self.save(payload, record_id=row["id"])
        return plan

"""Server-side session worker (Phase R3).

Before R3 the browser drove monitoring with a 1-second timer:
closing the tab stopped the loop. This worker moves the engine to
the server. An asyncio task started in the app lifespan wakes every
``SESSION_WORKER_TICK_SECONDS`` (default 15) and advances every
active (not stopped, not paused) monitoring session from
server-side data:

* candles/prices from the OANDA read-only feed (or the generic
  feed) through the deterministic structure engine — the MT5 bridge
  lives on the trader's PC and the deployed backend cannot reach it
  (Decision D3), so bridge candles still arrive only with a browser
  frame; simulated sessions use the labelled simulated feed;
* market events diffed from structure snapshots
  (``session_events.py``), recorded on the session and pushed to
  the browser over SSE;
* one throttled analysis per burst of qualifying events, through
  the same guarded pipeline as HTTP analysis (cost cap checked
  before the call, hard guards + news guard + kill switch override
  the model, second opinion when configured). The worker has no
  screenshot: the prompt carries measured structure facts and says
  so, and WAIT is required when the facts do not confirm a setup;
* the shared ``services.tick_service.apply_tick`` state-machine
  advance, so kill switch / daily loss / news guard are enforced
  exactly as on the HTTP path — one code path, no worker bypass.

No candle source (production feed unconfigured today) means an
honest ``waiting_no_feed`` status on the session — candles, prices
and events are never fabricated. Provider failure (e.g. HTTP 429
credit exhausted) means WAIT with the reason on the session and
exponential backoff — no retry storm, no invented verdict.

Lease: two instances must never double-process a session (double
analysis spend, double transitions). With ``DATABASE_URL`` set the
lease is a Postgres session advisory lock
(``pg_try_advisory_lock(727273, crc32(session_id))``) held on a
dedicated connection for the duration of one session tick: exact
mutual exclusion across instances, auto-released if the process or
connection dies, no lease-row heartbeat/expiry tuning, no schema
migration. It needs the session-mode pooler — the same requirement
migrations already impose (never the transaction pooler). Without
a database (dev/tests, in-memory stores) an in-process lock registry
gives the same guarantee within the one process that owns the data.

Free-tier honesty: on Render free the instance sleeps after ~15
minutes idle and this worker stops with it; it resumes when the
instance wakes (~1 minute cold start). Always-on needs a paid
instance. See docs/SESSION_WORKER.md.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

import monitoring
from ai_usage import AiCostCapError, daily_cap_from_env
from analysis import build_vision_prompt, finalise_structured, parse_structured_analysis
from deps import (
    _kill_switch,
    get_ai_usage_store,
    get_analysis_store,
    get_feed_provider_dep,
    get_journal_store,
    get_monitoring_store,
    get_news_service_dep,
    get_notification_store,
    get_oanda_feed_dep,
    get_safety_store,
    get_scorecard_store,
    get_second_vision_provider_dep,
    get_store,
    get_trade_plan_store,
    get_vision_provider_dep,
)
from feed import FEED_NOT_CONFIGURED_MESSAGE, FeedError, SimulatedFeed
from hardening import kill_switch_reason
from models import MonitoringSession, MonitoringState
from monitoring import TickObservation
from news_calendar import evaluate_for_plan
from services.analysis_service import (
    _apply_ensemble_downgrade,
    _load_analysis_context,
    _run_vision_call,
    _second_opinion,
)
from services.scorecard_service import _capture_scorecard_call
from services.session_service import _load_trade_plan_or_404
from services.tick_service import apply_tick
from session_events import detect_events
from structure import analyse_structure, format_structure_for_prompt
from vision import VisionParseError, VisionProviderError

logger = logging.getLogger("session_worker")

WORKER_ENABLED_ENV = "SESSION_WORKER_ENABLED"
TICK_SECONDS_ENV = "SESSION_WORKER_TICK_SECONDS"
THROTTLE_SECONDS_ENV = "SESSION_WORKER_ANALYSIS_THROTTLE_SECONDS"
DEFAULT_TICK_SECONDS = 15
DEFAULT_THROTTLE_SECONDS = 120
CANDLE_LIMIT = 100
MAX_EVENTS_KEPT = 50
BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 900
_ADVISORY_LOCK_CLASS = 727273


def worker_enabled() -> bool:
    """``SESSION_WORKER_ENABLED`` (default on; false/0/off/no = off)."""
    raw = os.environ.get(WORKER_ENABLED_ENV, "").strip().lower()
    return raw not in ("false", "0", "off", "no")


def _env_seconds(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def tick_interval_seconds() -> int:
    return _env_seconds(
        TICK_SECONDS_ENV, DEFAULT_TICK_SECONDS, minimum=2, maximum=300
    )


def analysis_throttle_seconds() -> int:
    return _env_seconds(
        THROTTLE_SECONDS_ENV, DEFAULT_THROTTLE_SECONDS, minimum=0, maximum=3600
    )


# ----------------------------------------------------------------------
# Per-session lease
# ----------------------------------------------------------------------

_inprocess_locks: dict[str, threading.Lock] = {}
_inprocess_guard = threading.Lock()


class SessionLease:
    """Mutual exclusion for one session tick (see module docstring)."""

    def __init__(self, session_id: str, *, database_url_value: str | None = None):
        self.session_id = session_id
        if database_url_value is None:
            from db import database_url

            database_url_value = database_url()
        self._database_url = database_url_value
        self._conn = None
        self._lock: threading.Lock | None = None
        self.acquired = False

    def acquire(self) -> bool:
        if self._database_url:
            import psycopg

            self._conn = psycopg.connect(self._database_url, autocommit=True)
            key = zlib.crc32(self.session_id.encode("utf-8")) & 0x7FFFFFFF
            with self._conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_lock(%s, %s)",
                    (_ADVISORY_LOCK_CLASS, key),
                )
                self.acquired = bool(cur.fetchone()[0])
            if not self.acquired:
                self._conn.close()
                self._conn = None
            return self.acquired
        with _inprocess_guard:
            lock = _inprocess_locks.setdefault(
                self.session_id, threading.Lock()
            )
        self._lock = lock
        self.acquired = lock.acquire(blocking=False)
        return self.acquired

    def release(self) -> None:
        if not self.acquired:
            return
        self.acquired = False
        if self._conn is not None:
            try:
                key = zlib.crc32(self.session_id.encode("utf-8")) & 0x7FFFFFFF
                with self._conn.cursor() as cur:
                    cur.execute(
                        "SELECT pg_advisory_unlock(%s, %s)",
                        (_ADVISORY_LOCK_CLASS, key),
                    )
            finally:
                self._conn.close()
                self._conn = None
        elif self._lock is not None:
            self._lock.release()
            self._lock = None

    def __enter__(self) -> "SessionLease":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


# ----------------------------------------------------------------------
# Dependencies
# ----------------------------------------------------------------------


@dataclass
class WorkerDeps:
    store: object
    monitoring_store: object
    analysis_store: object
    trade_plan_store: object
    journal_store: object
    notification_store: object
    scorecard_store: object
    safety_store: object
    ai_usage_store: object
    news_service: object
    feed: object | None = None
    oanda_feed: object | None = None
    vision_provider: object | None = None
    second_provider: object | None = None
    second_error: str | None = None
    clock: Callable[[], datetime] = field(
        default=lambda: datetime.now(timezone.utc)
    )


def default_deps() -> WorkerDeps:
    """Production deps from the same singletons the routers use."""
    second_provider, second_error = get_second_vision_provider_dep()
    return WorkerDeps(
        store=get_store(),
        monitoring_store=get_monitoring_store(),
        analysis_store=get_analysis_store(),
        trade_plan_store=get_trade_plan_store(),
        journal_store=get_journal_store(),
        notification_store=get_notification_store(),
        scorecard_store=get_scorecard_store(),
        safety_store=get_safety_store(),
        ai_usage_store=get_ai_usage_store(),
        news_service=get_news_service_dep(),
        feed=get_feed_provider_dep(),
        oanda_feed=get_oanda_feed_dep(),
        vision_provider=get_vision_provider_dep(),
        second_provider=second_provider,
        second_error=second_error,
    )


def _log(message: str) -> None:
    logger.info(message)
    print(message, flush=True)


def _iso(now: datetime) -> str:
    return now.astimezone(timezone.utc).isoformat()


class SessionWorker:
    """Advances active sessions from server-side data (see module)."""

    def __init__(
        self,
        deps_factory: Callable[[], WorkerDeps] = default_deps,
        *,
        interval_seconds: int | None = None,
        throttle_seconds: int | None = None,
        lease_factory: Callable[[str], SessionLease] = SessionLease,
    ):
        self.deps_factory = deps_factory
        self.interval_seconds = (
            interval_seconds
            if interval_seconds is not None
            else tick_interval_seconds()
        )
        self.throttle_seconds = (
            throttle_seconds
            if throttle_seconds is not None
            else analysis_throttle_seconds()
        )
        self.lease_factory = lease_factory

    # -- lifecycle ----------------------------------------------------

    async def run(self, stop_event: asyncio.Event) -> None:
        _log(
            "session_worker started "
            f"interval={self.interval_seconds}s "
            f"analysis_throttle={self.throttle_seconds}s"
        )
        while not stop_event.is_set():
            try:
                await asyncio.to_thread(self.tick_once)
            except Exception as exc:  # worker errors never crash the API
                _log(f"session_worker cycle_error error={exc!r}")
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self.interval_seconds
                )
            except asyncio.TimeoutError:
                pass
        _log("session_worker stopped")

    def tick_once(self) -> list[dict]:
        """One pass over active sessions. Returns per-session summaries."""
        deps = self.deps_factory()
        summaries: list[dict] = []
        for raw in deps.monitoring_store.list(limit=100):
            if raw.get("stopped") or raw.get("paused"):
                continue
            if raw.get("state") in (MonitoringState.IDLE.value, None):
                continue
            try:
                summaries.append(self.process_session(deps, raw["id"]))
            except Exception as exc:  # one bad session never stops others
                _log(
                    f"session_worker session={raw.get('id')} "
                    f"status=error error={exc!r}"
                )
                summaries.append(
                    {"session_id": raw.get("id"), "status": "error",
                     "error": str(exc)}
                )
        return summaries

    # -- one session ----------------------------------------------------

    def process_session(self, deps: WorkerDeps, session_id: str) -> dict:
        lease = self.lease_factory(session_id)
        try:
            acquired = lease.acquire()
        except Exception as exc:
            _log(
                f"session_worker session={session_id} "
                f"status=lease_error error={exc!r}"
            )
            return {"session_id": session_id, "status": "lease_error"}
        if not acquired:
            _log(
                f"session_worker session={session_id} "
                "status=skipped_lease_held"
            )
            return {"session_id": session_id, "status": "skipped_lease_held"}
        try:
            return self._process_locked(deps, session_id)
        finally:
            lease.release()

    def _process_locked(self, deps: WorkerDeps, session_id: str) -> dict:
        now = deps.clock()
        raw = deps.monitoring_store.get(session_id)
        if raw is None:
            return {"session_id": session_id, "status": "not_found"}
        session = MonitoringSession(**raw)
        if session.stopped or session.paused or session.state is MonitoringState.IDLE:
            return {"session_id": session_id, "status": "inactive"}
        prev_state = session.state
        worker = dict(session.worker or {})
        plan = deps.store.get(session.strategy_id)
        if plan is None:
            return self._finish(
                deps, session, worker, now,
                status="plan_missing",
                reason=f"strategy plan {session.strategy_id} not found",
                prev_state=prev_state,
            )
        linked = None
        if session.trade_plan_id is not None:
            try:
                linked = _load_trade_plan_or_404(
                    session.trade_plan_id, deps.trade_plan_store
                )
            except Exception:
                linked = None

        candles, price, source, wait_reason = self._candles(deps, session)
        if wait_reason is not None:
            return self._finish(
                deps, session, worker, now,
                status="waiting_no_feed",
                reason=wait_reason,
                prev_state=prev_state,
            )
        try:
            structure = analyse_structure(
                candles,
                symbol=session.instrument,
                timeframe=session.timeframe,
            )
        except ValueError as exc:
            return self._finish(
                deps, session, worker, now,
                status="waiting_insufficient_candles",
                reason=str(exc),
                prev_state=prev_state,
            )
        structure["source"] = source

        news = evaluate_for_plan(
            plan, session.instrument, now=now, service=deps.news_service
        )
        upcoming = [e.to_dict() for e in (news.upcoming or [])]
        events, baseline = detect_events(
            previous_structure=worker.get("structure"),
            structure=structure,
            candles=candles,
            instrument=session.instrument,
            timeframe=session.timeframe,
            now=now,
            previous_killzones=worker.get("killzones"),
            news_upcoming=upcoming,
            previous_news_keys=worker.get("news_keys"),
            news_approaching_minutes=getattr(
                plan, "news_blackout_minutes_before", 30
            ),
        )
        # Statistic detectors describe the latest closed bar; the
        # same bar must not re-fire on every poll.
        last_bar = candles[-1].time
        if worker.get("last_stat_bar") == last_bar:
            events = [
                e for e in events
                if e["type"] not in ("tick_volume_spike", "atr_expansion")
            ]
        elif any(
            e["type"] in ("tick_volume_spike", "atr_expansion") for e in events
        ):
            worker["last_stat_bar"] = last_bar
        baseline_pass = worker.get("structure") is None
        seq = int(worker.get("event_seq") or 0)
        for event in events:
            seq += 1
            event["seq"] = seq
            event["session_id"] = session.id
        session.events = (list(session.events or []) + events)[-MAX_EVENTS_KEPT:]
        worker["event_seq"] = seq
        worker["structure"] = structure
        worker["killzones"] = baseline["killzones"]
        worker["news_keys"] = baseline["news_keys"]
        worker["last_candle_time"] = last_bar
        worker["candle_source"] = source
        session.last_price = price
        session.price_simulated = session.feed_mode.value == "simulated"

        qualifying = [e for e in events if e["qualifying"]]
        pending = list(worker.get("pending_events") or []) + [
            e["type"] for e in qualifying
        ]
        worker["pending_events"] = pending

        kill = _kill_switch(deps.safety_store)
        kill_reason = kill_switch_reason(kill) if kill["kill_switch"] else None
        in_trade = session.state in (
            MonitoringState.IN_TRADE, MonitoringState.MANAGING
        )

        # Open-trade management continues tab-closed, paced to new
        # closed bars (immediately when price breaches a trigger).
        if in_trade:
            if self._management_due(session, worker, price, last_bar):
                worker["last_managed_bar"] = last_bar
                updated = apply_tick(
                    session, plan,
                    TickObservation(
                        price=price, candles=candles, candle_source=source
                    ),
                    linked,
                    **self._tick_kwargs(deps),
                )
                return self._finish(
                    deps, updated, worker, now,
                    status="managing", reason="open-trade management tick",
                    prev_state=prev_state, events=events, price=price,
                    source=source,
                )
            return self._finish(
                deps, session, worker, now,
                status="managing",
                reason="open trade; next management tick on new bar or trigger breach",
                prev_state=prev_state, events=events, price=price,
                source=source,
            )

        # Kill switch / news blackout: block new entries through the
        # shared state machine once per block transition (no log spam,
        # no analysis spend while blocked).
        block_key = None
        if kill_reason:
            block_key = f"kill:{kill_reason}"
        elif news.blocked and session.state in (
            MonitoringState.CONFIRMATION, MonitoringState.WAITING
        ):
            block_key = f"news:{news.block_reason()}"
        if block_key is not None:
            if worker.get("last_block_key") != block_key:
                worker["last_block_key"] = block_key
                updated = apply_tick(
                    session, plan,
                    TickObservation(price=price, candles=candles,
                                    candle_source=source),
                    linked,
                    **self._tick_kwargs(deps),
                )
                return self._finish(
                    deps, updated, worker, now,
                    status="blocked",
                    reason=kill_reason or news.block_reason(),
                    prev_state=prev_state, events=events, price=price,
                    source=source,
                )
            return self._finish(
                deps, session, worker, now,
                status="blocked",
                reason=kill_reason or news.block_reason(),
                prev_state=prev_state, events=events, price=price,
                source=source,
            )
        worker["last_block_key"] = None

        if session.state is MonitoringState.EXITED:
            updated = apply_tick(
                session, plan, TickObservation(price=price), linked,
                **self._tick_kwargs(deps),
            )
            return self._finish(
                deps, updated, worker, now,
                status="watching", reason="returned to watching after exit",
                prev_state=prev_state, events=events, price=price,
                source=source,
            )

        if baseline_pass:
            return self._finish(
                deps, session, worker, now,
                status="watching",
                reason="baseline structure recorded; watching for events",
                prev_state=prev_state, events=events, price=price,
                source=source,
            )

        if not pending:
            # CONFIRMATION expiry (price ran away) is checked on new
            # bars only, so the instruction log is not spammed.
            if (
                session.state is MonitoringState.CONFIRMATION
                and worker.get("last_confirmation_bar") != last_bar
            ):
                worker["last_confirmation_bar"] = last_bar
                updated = apply_tick(
                    session, plan, TickObservation(price=price), linked,
                    **self._tick_kwargs(deps),
                )
                return self._finish(
                    deps, updated, worker, now,
                    status="watching",
                    reason="confirmation window checked on new bar",
                    prev_state=prev_state, events=events, price=price,
                    source=source,
                )
            return self._finish(
                deps, session, worker, now,
                status="watching", reason="no qualifying event",
                prev_state=prev_state, events=events, price=price,
                source=source,
            )

        # Qualifying burst: one analysis, throttled + backoff-aware.
        now_ts = now.timestamp()
        backoff_until = float(worker.get("backoff_until_ts") or 0)
        if now_ts < backoff_until:
            return self._finish(
                deps, session, worker, now,
                status="wait_provider_backoff",
                reason=(
                    "WAIT — analysis provider unavailable; retry after "
                    f"{datetime.fromtimestamp(backoff_until, timezone.utc).isoformat()} "
                    f"({worker.get('last_provider_error') or 'provider error'})"
                ),
                prev_state=prev_state, events=events, price=price,
                source=source,
            )
        last_analysis_ts = float(worker.get("last_analysis_ts") or 0)
        if now_ts - last_analysis_ts < self.throttle_seconds:
            return self._finish(
                deps, session, worker, now,
                status="throttled",
                reason=(
                    f"{len(pending)} qualifying event(s) pending; one "
                    f"analysis per {self.throttle_seconds}s burst window"
                ),
                prev_state=prev_state, events=events, price=price,
                source=source,
            )
        if deps.vision_provider is None:
            worker["pending_events"] = []
            return self._finish(
                deps, session, worker, now,
                status="wait_no_provider",
                reason=(
                    "WAIT — qualifying event detected but no analysis "
                    "provider is configured on the server"
                ),
                prev_state=prev_state, events=events, price=price,
                source=source,
            )

        worker["pending_events"] = []
        worker["last_analysis_ts"] = now_ts
        try:
            analysis = self._analyse(
                deps, session, plan, structure, events, news,
                kill_reason, now=now,
            )
        except AiCostCapError as exc:
            return self._finish(
                deps, session, worker, now,
                status="wait_cost_cap",
                reason=f"WAIT — {exc}",
                prev_state=prev_state, events=events, price=price,
                source=source,
            )
        except (VisionProviderError, VisionParseError) as exc:
            failures = int(worker.get("provider_failures") or 0) + 1
            worker["provider_failures"] = failures
            backoff = min(
                BACKOFF_BASE_SECONDS * (2 ** (failures - 1)),
                BACKOFF_MAX_SECONDS,
            )
            worker["backoff_until_ts"] = now_ts + backoff
            worker["last_provider_error"] = str(exc)
            monitoring.log_instruction(
                session,
                f"WAIT — analysis provider unavailable ({exc}). "
                f"Retrying after {backoff}s backoff; no verdict invented.",
                rule="worker provider backoff",
                reasons=[str(exc)],
            )
            return self._finish(
                deps, session, worker, now,
                status="wait_provider_backoff",
                reason=f"WAIT — provider failed: {exc}; backoff {backoff}s",
                prev_state=prev_state, events=events, price=price,
                source=source,
            )
        worker["provider_failures"] = 0
        worker["backoff_until_ts"] = 0
        worker["last_analysis_id"] = analysis["id"]
        worker["last_analysis_status"] = analysis["status"]
        data_first = analysis.get("data_first") or {}
        worker["last_data_first"] = {
            "mode": data_first.get("mode"),
            "banner": data_first.get("banner"),
            "conflicts": len(data_first.get("conflicts") or []),
        }

        conditions = {
            item["rule"]: (bool(item.get("passed")), str(item.get("evidence", "")))
            for item in analysis.get("checklist", [])
        }
        levels = analysis.get("levels") or {}
        updated = apply_tick(
            session, plan,
            TickObservation(
                price=price,
                conditions=conditions,
                direction=(
                    analysis["verdict"]
                    if analysis["verdict"] in ("BUY", "SELL") else "NONE"
                ),
                entry=levels.get("entry"),
                stop_loss=levels.get("stop_loss"),
                take_profit=levels.get("take_profit"),
                candles=candles,
                candle_source=source,
            ),
            linked,
            **self._tick_kwargs(deps),
        )
        return self._finish(
            deps, updated, worker, now,
            status="analysed",
            reason=(
                f"event analysis {analysis['id']}: {analysis['status']} "
                f"({', '.join(pending)})"
            ),
            prev_state=prev_state, events=events, price=price,
            source=source, analysis_id=analysis["id"],
        )

    # -- helpers ----------------------------------------------------------

    def _tick_kwargs(self, deps: WorkerDeps) -> dict:
        return {
            "monitoring_store": deps.monitoring_store,
            "trade_plan_store": deps.trade_plan_store,
            "notification_store": deps.notification_store,
            "journal_store": deps.journal_store,
            "news_service": deps.news_service,
            "scorecard_store": deps.scorecard_store,
            "oanda_feed": deps.oanda_feed,
            "safety_store": deps.safety_store,
        }

    def _candles(self, deps: WorkerDeps, session: MonitoringSession):
        """(candles, price, source, wait_reason) — never fabricated."""
        if session.feed_mode.value == "simulated":
            sim = SimulatedFeed(
                start_price=session.simulation_start_price,
                seed=session.simulation_seed,
                pip_size=session.pip_size,
                prices=session.simulation_prices,
            )
            price = sim.price_at(session.feed_cursor)
            session.feed_cursor += 1
            candles = sim.recent_candles(
                session.instrument, session.timeframe, CANDLE_LIMIT
            )
            return candles, price, "simulated", None
        feed = deps.oanda_feed or deps.feed
        if feed is None:
            return None, None, None, (
                "WAIT — no server candle source configured. "
                + FEED_NOT_CONFIGURED_MESSAGE
            )
        try:
            candles = feed.recent_candles(
                session.instrument, session.timeframe, CANDLE_LIMIT
            )
        except FeedError as exc:
            return None, None, None, f"WAIT — candle feed failed: {exc}"
        candles = [c for c in candles if c.complete is not False]
        if len(candles) < 3:
            return None, None, None, (
                f"WAIT — only {len(candles)} closed candle(s) from the "
                "feed; structure needs at least 3. Nothing fabricated."
            )
        source = "oanda" if deps.oanda_feed is not None else "feed"
        return candles, candles[-1].close, source, None

    def _management_due(self, session, worker, price, last_bar) -> bool:
        if worker.get("last_managed_bar") != last_bar:
            return True
        trade = session.trade or {}
        if price is None or not trade:
            return False
        direction = trade.get("direction")
        triggers = [
            trade.get("stop_loss"), trade.get("take_profit"),
            trade.get("breakeven_trigger"),
        ]
        for trigger in triggers:
            if trigger is None:
                continue
            if direction == "BUY" and (
                price <= trade.get("stop_loss", float("-inf"))
                or price >= float(trigger)
            ):
                return True
            if direction == "SELL" and (
                price >= trade.get("stop_loss", float("inf"))
                or price <= float(trigger)
            ):
                return True
        return False

    def _analyse(self, deps, session, plan, structure, events, news, kill_reason, now=None):
        """One guarded structured analysis from measured facts.

        Same pipeline as HTTP analysis: cost cap before the call,
        strict parse, hard guards/news/kill override, second opinion
        when configured. No screenshot exists server-side; the
        prompt says the input is measured structure only.
        """
        context = _load_analysis_context(
            plan=plan,
            monitoring_session_id=session.id,
            monitoring_store=deps.monitoring_store,
            analysis_store=deps.analysis_store,
            trade_plan_store=deps.trade_plan_store,
            journal_store=deps.journal_store,
        )
        event_lines = "\n".join(
            f"- {e['type']}: {e['reason']}" for e in events
        ) or "- (pending qualifying events from this burst)"
        structure_text = (
            format_structure_for_prompt(structure)
            + "\n\nSERVER-SIDE EVENT ANALYSIS: there is no chart "
            "screenshot. Judge ONLY from the measured structure above "
            f"for {session.instrument} {session.timeframe} and these "
            f"detected events:\n{event_lines}\n"
            "If the measured facts do not fully confirm the plan's "
            "entry conditions, answer WAIT. Never invent a price "
            "level the structure does not show."
        )
        prompt = build_vision_prompt(
            plan,
            history_text=context["history_text"],
            structure_text=structure_text,
        )
        ai_calls: list[dict] = []
        raw, primary_call = _run_vision_call(
            deps.vision_provider,
            role="primary",
            images=[],
            prompt=prompt,
            usage_store=deps.ai_usage_store,
        )
        ai_calls.append(primary_call)
        structured = parse_structured_analysis(raw)
        # The session's instrument/timeframe are the truth; a model
        # naming another chart cannot redirect the session.
        structured.symbol = session.instrument
        structured.timeframe = session.timeframe
        final = finalise_structured(
            structured,
            plan,
            account_balance=session.account_balance,
            risk_percent=session.risk_percent,
            pip_size=session.pip_size,
            pip_value_per_lot=session.pip_value_per_lot,
            trades_today=context["trades_today"],
            daily_net_r=context["daily_net_r"],
            open_trade=context["open_trade"],
            news=news,
            kill_switch_reason=kill_reason,
            structure_result=structure,
            structure_source=structure.get("source"),
            reference_time=now,
            cost_cap_usd=daily_cap_from_env(),
        )
        status, verdict = final["status"], final["verdict"]
        levels, risk_numbers, reasons = (
            final["levels"], final["risk"], final["reasons"],
        )
        ensemble = asyncio.run(
            _second_opinion(
                second_provider=deps.second_provider,
                second_error=deps.second_error,
                primary_structured=structured,
                guarded_status=status,
                images=[],
                prompt=prompt,
                atr=structure.get("atr_14"),
                usage_store=deps.ai_usage_store,
                ai_calls=ai_calls,
            )
        )
        status, verdict, levels, risk_numbers, reasons = (
            _apply_ensemble_downgrade(
                status=status, verdict=verdict, levels=levels,
                risk_numbers=risk_numbers, reasons=reasons,
                ensemble=ensemble,
            )
        )
        reading = final["reading"]
        record = deps.analysis_store.record(
            {
                "filename": "session-worker (no screenshot)",
                "size_bytes": 0,
                "content_type": "text/plain",
                "source": "session_worker",
                "strategy_id": plan.id,
                "strategy_name": plan.name,
                "instrument": session.instrument,
                "timeframe": session.timeframe,
                "status": status,
                "verdict": verdict,
                "direction": reading.direction,
                "checklist": [
                    item.model_dump() for item in reading.checklist
                ],
                "levels": levels,
                "risk": risk_numbers,
                "vetoes": final["vetoes"],
                "reasons": reasons,
                "spoken_instruction": structured.spoken_instruction,
                "next_check_seconds": final["next_check_seconds"],
                "structure": structure,
                "structure_source": structure.get("source"),
                "events": events,
                "news": final["news"],
                "ensemble": ensemble,
                "data_first": final["data_first"],
                "ai_calls": ai_calls,
                "ai_usage_today": deps.ai_usage_store.today_summary(
                    daily_cap_from_env()
                ),
            }
        )
        _capture_scorecard_call(
            deps.scorecard_store,
            record=record,
            plan=plan,
            structured=structured,
            status=status,
            levels=levels,
            ensemble=ensemble,
            ai_calls=ai_calls,
            structure_source=structure.get("source"),
            monitoring_session_id=session.id,
            timeframe=session.timeframe,
        )
        return record

    def _finish(
        self, deps, session, worker, now, *, status, reason, prev_state,
        events=None, price=None, source=None, analysis_id=None,
    ) -> dict:
        worker["status"] = status
        worker["reason"] = reason
        worker["updated_at"] = _iso(now)
        worker["interval_seconds"] = self.interval_seconds
        session.worker = worker
        session.updated_at = _iso(now)
        deps.monitoring_store.update(session.model_dump(mode="json"))
        event_types = ",".join(e["type"] for e in (events or [])) or "none"
        _log(
            f"session_worker session={session.id} status={status} "
            f"events={event_types} "
            f"transition={prev_state.value}->{session.state.value} "
            f"analysis={analysis_id or 'none'} "
            f"price={price if price is not None else 'none'} "
            f"source={source or 'none'} reason={reason}"
        )
        return {
            "session_id": session.id,
            "status": status,
            "reason": reason,
            "events": events or [],
            "transition": f"{prev_state.value}->{session.state.value}",
            "analysis_id": analysis_id,
        }


# ----------------------------------------------------------------------
# Lifespan wiring
# ----------------------------------------------------------------------


async def start_worker(app) -> None:
    """Start the worker task in the app lifespan (unless disabled)."""
    app.state.session_worker_task = None
    app.state.session_worker_stop = None
    if not worker_enabled():
        _log("session_worker disabled via SESSION_WORKER_ENABLED")
        return
    stop_event = asyncio.Event()
    worker = SessionWorker()
    app.state.session_worker_stop = stop_event
    app.state.session_worker_task = asyncio.create_task(worker.run(stop_event))


async def stop_worker(app) -> None:
    """Graceful shutdown: signal, then wait briefly for the cycle."""
    stop_event = getattr(app.state, "session_worker_stop", None)
    task = getattr(app.state, "session_worker_task", None)
    if stop_event is not None:
        stop_event.set()
    if task is not None:
        try:
            await asyncio.wait_for(task, timeout=10)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()

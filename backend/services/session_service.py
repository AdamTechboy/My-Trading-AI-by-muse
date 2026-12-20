"""Monitoring-session service layer (Phase R2): journal closing,
session/plan loading and plan<->session sync. This is the logic the
Phase R3 server-side session worker will call without HTTP, so it
takes stores as arguments and never touches Request/Response.
Moved verbatim from main.py; no behaviour change.
"""

from datetime import (
    datetime,
    timezone,
)
from fastapi import HTTPException
from models import (
    MonitoringSession,
    MonitoringState,
    TradePlan,
    TradePlanStatus,
)
from performance import session_for_time
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    TradePlanStore,
)
from trade_plans import apply_status_transition


# ------------------------------------------------------------ journal
# Phase 6: the journal is the one record of every live trade.
# Trade-plan closes, monitoring exits and voice logs all land here;
# backtest trades never do (they live in the backtest store).


def _ai_notes_from_session(session: MonitoringSession) -> str:
    """The AI's own words for a trade: its latest instruction.

    The instruction log is append-only and every line names the
    rule that triggered it, so the last line is the AI's current
    note on the trade — the ENTER call when the trade was taken,
    the EXIT call when it closed. An empty log means the AI never
    spoke about this trade: no notes, never invented ones.
    """
    log = session.instruction_log or []
    if not log:
        return ""
    last = log[-1]
    state = last.state.value if hasattr(last.state, "value") else str(last.state)
    return f"{state}: {last.instruction}"


def _ai_notes_from_analysis(
    analysis_store: AnalysisStore, analysis_id: str | None
) -> str:
    """The AI's spoken instruction from the linked analysis record.

    Used when a trade plan closes without a monitoring session —
    the plan was built from an analysis, and that analysis carries
    the one sentence the trader heard. No linked analysis, or no
    instruction stored on it: no notes.
    """
    if not analysis_id:
        return ""
    record = analysis_store.get(analysis_id)
    if record is None:
        return ""
    spoken = (record.get("spoken_instruction") or "").strip()
    if not spoken:
        return ""
    return f"AI: {spoken}"


def _journal_trade_close(
    journal_store: JournalStore,
    *,
    source: str,
    strategy_name: str,
    instrument: str,
    timeframe: str,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    outcome_r: float,
    trade_plan_id: str | None = None,
    monitoring_session_id: str | None = None,
    analysis_id: str | None = None,
    exit_price: float | None = None,
    ai_notes: str = "",
) -> dict | None:
    """Record a closed live trade in the journal, once.

    A trade plan closes once, but two paths can observe the close
    (the monitoring loop's EXITED sync and the status endpoint), so
    a closed entry for the same trade plan is never written twice.
    Feature 11: when the trader already logged the trade as taken
    ("I took this trade"), an OPEN entry exists for the same plan
    or session — that entry is closed in place (status, outcome,
    exit price) instead of a second row being written for the same
    trade. Returns the entry, or None when one already exists for
    that plan.

    Feature 12: every entry carries ``ai_notes`` — the AI's own
    words for the trade (its latest instruction, or the linked
    analysis's spoken instruction) — and ``session``, the trading
    session in effect when the trade was logged. Notes are only
    ever added, never overwritten: an entry that already has
    notes keeps them.
    """
    if trade_plan_id is not None:
        existing = journal_store.find_closed_for_trade_plan(trade_plan_id)
        if existing is not None:
            return None
        open_entry = journal_store.find_open_for_trade_plan(trade_plan_id)
        if open_entry is not None:
            open_entry["status"] = "closed"
            open_entry["outcome_r"] = outcome_r
            open_entry["closed_at"] = datetime.now(timezone.utc).isoformat()
            if exit_price is not None:
                open_entry["exit_price"] = exit_price
            if ai_notes and not open_entry.get("ai_notes"):
                open_entry["ai_notes"] = ai_notes
            if not open_entry.get("session"):
                open_entry["session"] = session_for_time(
                    open_entry.get("created_at")
                )
            return journal_store.update(open_entry)
    if monitoring_session_id is not None:
        open_entry = journal_store.find_open_for_monitoring_session(
            monitoring_session_id
        )
        if open_entry is not None:
            open_entry["status"] = "closed"
            open_entry["outcome_r"] = outcome_r
            open_entry["closed_at"] = datetime.now(timezone.utc).isoformat()
            if exit_price is not None:
                open_entry["exit_price"] = exit_price
            if ai_notes and not open_entry.get("ai_notes"):
                open_entry["ai_notes"] = ai_notes
            if not open_entry.get("session"):
                open_entry["session"] = session_for_time(
                    open_entry.get("created_at")
                )
            return journal_store.update(open_entry)
    entry = {
        "source": source,
        "strategy_name": strategy_name,
        "instrument": instrument,
        "timeframe": timeframe,
        "direction": direction,
        "entry": entry,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "outcome_r": outcome_r,
        "status": "closed",
        "closed_at": datetime.now(timezone.utc).isoformat(),
        "trade_plan_id": trade_plan_id,
        "monitoring_session_id": monitoring_session_id,
        "analysis_id": analysis_id,
        "ai_notes": ai_notes,
        "session": session_for_time(
            datetime.now(timezone.utc).isoformat()
        ),
    }
    if exit_price is not None:
        entry["exit_price"] = exit_price
    return journal_store.create(entry)

def _load_session(
    session_id: str, monitoring_store: MonitoringSessionStore
) -> MonitoringSession:
    raw = monitoring_store.get(session_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="monitoring session not found")
    try:
        return MonitoringSession(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored monitoring session is corrupt: {exc}"
        ) from exc


def _load_trade_plan_or_404(
    plan_id: str, trade_plan_store: TradePlanStore
) -> TradePlan:
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    try:
        return TradePlan(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored trade plan is corrupt: {exc}"
        ) from exc


def _sync_trade_plan_with_session(
    session: MonitoringSession,
    prev_state: MonitoringState,
    prev_trade: dict | None,
    trade_plan_store: TradePlanStore,
) -> None:
    """Keep the linked trade plan in step with the session.

    The session is the source of truth for the loop; the trade plan
    is the durable record. On exit, the plan closes with the
    outcome in R. When management starts (partial taken or stop
    loss moved to breakeven), the plan moves to managed.
    """
    if session.trade_plan_id is None:
        return
    raw = trade_plan_store.get(session.trade_plan_id)
    if raw is None:
        return
    try:
        plan = TradePlan(**raw)
    except Exception:
        return
    new_trade = session.trade or {}
    prev_trade = prev_trade or {}

    if session.state is MonitoringState.EXITED and session.outcome_r is not None:
        if plan.status in (TradePlanStatus.ACTIVE, TradePlanStatus.MANAGED):
            try:
                updated = apply_status_transition(
                    plan, TradePlanStatus.CLOSED, session.outcome_r
                )
            except ValueError:
                return
            trade_plan_store.update(updated.model_dump(mode="json"))
        return

    managed_now = new_trade.get("partial_taken") or new_trade.get(
        "breakeven_moved"
    )
    managed_before = prev_trade.get("partial_taken") or prev_trade.get(
        "breakeven_moved"
    )
    if (
        managed_now
        and not managed_before
        and plan.status is TradePlanStatus.ACTIVE
    ):
        try:
            updated = apply_status_transition(
                plan, TradePlanStatus.MANAGED, None
            )
        except ValueError:
            return
        trade_plan_store.update(updated.model_dump(mode="json"))

def _activate_linked_plan(
    session: MonitoringSession,
    trade_plan_store: TradePlanStore,
) -> None:
    """Move the session's linked trade plan planned -> active.

    Shared by confirm-entry and took-trade: entering the trade in
    the app activates the plan. A plan in any other state than
    planned/active cannot be entered — 409.
    """
    if session.trade_plan_id is None:
        return
    linked = _load_trade_plan_or_404(
        session.trade_plan_id, trade_plan_store
    )
    if linked.status is TradePlanStatus.PLANNED:
        try:
            activated = apply_status_transition(
                linked, TradePlanStatus.ACTIVE, None
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        trade_plan_store.update(activated.model_dump(mode="json"))
    elif linked.status is not TradePlanStatus.ACTIVE:
        raise HTTPException(
            status_code=409,
            detail=(
                "linked trade plan is "
                f"{linked.status.value} — it cannot be entered"
            ),
        )

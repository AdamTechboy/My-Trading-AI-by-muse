"""Shared tick-advance orchestration (Phase R3).

One code path advances a monitoring session, whoever drives it:
the HTTP tick/frame endpoints and the server-side session worker.
Kill switch, daily-loss limit and the news guard are evaluated
here, exactly once, so the worker can never bypass a guard the
HTTP path enforces. Moved verbatim from routers/sessions.py.
"""

import monitoring
from analysis import daily_loss_status, day_totals
from deps import _emit_notification, _kill_switch
from feed import OandaFeed
from hardening import kill_switch_reason
from models import MonitoringSession, MonitoringState, NotificationType, TradePlan
from monitoring import TickObservation
from news_calendar import NewsCalendarService, evaluate_for_plan
from services.scorecard_service import _attempt_scorecard_resolution_oanda
from services.session_service import (
    _ai_notes_from_session,
    _journal_trade_close,
    _sync_trade_plan_with_session,
)
from store import (
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    SafetyStore,
    ScorecardStore,
    TradePlanStore,
)


def apply_tick(
    session: MonitoringSession,
    plan,
    obs: TickObservation,
    linked: TradePlan | None,
    *,
    monitoring_store: MonitoringSessionStore,
    trade_plan_store: TradePlanStore,
    notification_store: NotificationStore,
    journal_store: JournalStore,
    news_service: NewsCalendarService,
    scorecard_store: ScorecardStore,
    oanda_feed: OandaFeed | None,
    safety_store: SafetyStore,
) -> MonitoringSession:
    """Advance one session by one observation and persist it.

    Syncs the linked trade plan, attempts scorecard resolution,
    journals an EXITED outcome once, and notifies on CONFIRMATION /
    EXITED / management alerts. Returns the updated session.
    """
    prev_state = session.state
    prev_trade = dict(session.trade) if session.trade else None
    prev_log_len = len(session.instruction_log)
    kill = _kill_switch(safety_store)
    _, daily_net_r = day_totals(journal_store.list(limit=200), plan.name)
    loss = daily_loss_status(plan, daily_net_r)
    updated = monitoring.advance(
        session, plan, obs, linked,
        news=evaluate_for_plan(
            plan, session.instrument, service=news_service
        ),
        kill_switch_reason=(
            kill_switch_reason(kill) if kill["kill_switch"] else None
        ),
        daily_loss_reason=loss["reason"] if loss["breached"] else None,
    )
    _sync_trade_plan_with_session(
        updated, prev_state, prev_trade, trade_plan_store
    )
    monitoring_store.update(updated.model_dump(mode="json"))
    # Step 5: a monitoring tick is a resolution opportunity for
    # unresolved ENTER calls on this instrument (OANDA closed
    # candles). Best-effort: scorecard resolution must never fail
    # the tick, and with no OANDA configured it is skipped without
    # overwriting the recorded unresolved reason.
    try:
        _attempt_scorecard_resolution_oanda(
            scorecard_store,
            oanda_feed,
            instrument=session.instrument,
            mark_unconfigured=False,
        )
    except Exception:
        pass
    # Phase 6: the EXITED outcome is a live trade — write it to the
    # journal (source ``monitoring_exit``). The linked trade plan
    # was already closed by _sync_trade_plan_with_session above; the
    # journal helper dedupes on the plan id, so the same exit is
    # never recorded twice.
    if (
        updated.state is MonitoringState.EXITED
        and prev_state is not MonitoringState.EXITED
        and updated.outcome_r is not None
        and updated.trade is not None
    ):
        trade = updated.trade
        _journal_trade_close(
            journal_store,
            source="monitoring_exit",
            strategy_name=updated.strategy_name,
            instrument=updated.instrument,
            timeframe=updated.timeframe,
            direction=str(trade.get("direction", "")),
            entry=float(trade["entry"]),
            stop_loss=float(trade["stop_loss"]),
            take_profit=float(trade["take_profit"]),
            outcome_r=updated.outcome_r,
            trade_plan_id=updated.trade_plan_id,
            monitoring_session_id=updated.id,
            ai_notes=_ai_notes_from_session(updated),
        )
    # Phase 5: notify on the loop events that matter — a
    # CONFIRMATION issued, a management instruction, an EXITED
    # outcome. A plain "hold" tick is not a notification.
    if (
        updated.state is MonitoringState.CONFIRMATION
        and prev_state is not MonitoringState.CONFIRMATION
        and updated.trade is not None
    ):
        trade = updated.trade
        _emit_notification(
            notification_store,
            type=NotificationType.CONFIRMATION,
            title=(
                f"{trade['direction']} {updated.instrument} "
                f"{updated.timeframe} confirmed — entry {trade['entry']}"
            ),
            body=(
                f"{trade['direction']} {updated.instrument} at "
                f"{trade['entry']}, stop loss {trade['stop_loss']}, "
                f"take profit {trade['take_profit']}, risk-to-reward "
                f"1:{trade['risk_reward_ratio']}"
                + (
                    f", {updated.risk['position_size_lots']} lots"
                    if updated.risk is not None
                    else ""
                )
                + ". Confirm to enter, or decline — no chasing."
            ),
            monitoring_session_id=updated.id,
            trade_plan_id=updated.trade_plan_id,
        )
    elif (
        updated.state is MonitoringState.EXITED
        and prev_state is not MonitoringState.EXITED
    ):
        _emit_notification(
            notification_store,
            type=NotificationType.EXIT,
            title=(
                f"Trade exited — {updated.outcome_r:+.2f}R"
                if updated.outcome_r is not None
                else "Trade exited"
            ),
            body=(
                f"Outcome: {updated.outcome_r:+.2f}R. "
                f"Exit reason: {updated.exit_reason}."
                if updated.outcome_r is not None
                else (updated.exit_reason or "The trade closed.")
            ),
            monitoring_session_id=updated.id,
            trade_plan_id=updated.trade_plan_id,
        )
    elif (
        updated.state is MonitoringState.MANAGING
        and len(updated.instruction_log) > prev_log_len
    ):
        latest = updated.instruction_log[-1]
        if latest.rule in monitoring.MANAGEMENT_ALERT_RULES:
            _emit_notification(
                notification_store,
                type=NotificationType.MANAGEMENT,
                title=latest.instruction,
                body=f"Rule: {latest.rule}",
                monitoring_session_id=updated.id,
                trade_plan_id=updated.trade_plan_id,
            )
    return updated

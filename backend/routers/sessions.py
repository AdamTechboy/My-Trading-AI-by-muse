"""Sessions router (Phase R2): monitoring sessions plus
notifications (separate router object, original route-table
position). Session domain logic lives in
services/session_service.py. Moved verbatim from main.py.
"""

import monitoring
import uuid
from analysis import (
    daily_loss_status,
    day_totals,
)
from auth import require_auth
from datetime import (
    datetime,
    timezone,
)
from deps import (
    _emit_notification,
    _entry_block_reason,
    _kill_switch,
    _news_block_or_409,
    get_analysis_store,
    get_feed_provider_dep,
    get_journal_store,
    get_monitoring_store,
    get_news_service_dep,
    get_notification_store,
    get_oanda_feed_dep,
    get_safety_store,
    get_scorecard_store,
    get_store,
    get_trade_plan_store,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
from feed import (
    FEED_NOT_CONFIGURED_MESSAGE,
    FeedError,
    OandaFeed,
    PriceFeed,
    SIMULATED_LABEL,
    SimulatedFeed,
    UnmappableSymbolError,
    UnsupportedTimeframeError,
)
from hardening import kill_switch_reason
from models import (
    CloseTradeRequest,
    MonitoringSession,
    MonitoringSessionCreate,
    MonitoringState,
    MonitoringTickRequest,
    NotificationType,
    TradePlan,
    TradePlanStatus,
)
from monitoring import TickObservation
from news_calendar import (
    NewsCalendarService,
    evaluate_for_plan,
)
from performance import session_for_time
from services.scorecard_service import _attempt_scorecard_resolution_oanda
from services.session_service import (
    _activate_linked_plan,
    _ai_notes_from_session,
    _journal_trade_close,
    _load_session,
    _load_trade_plan_or_404,
    _sync_trade_plan_with_session,
)
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    SafetyStore,
    ScorecardStore,
    StrategyStore,
    TradePlanStore,
)
from structure import parse_candles_json
from trade_plans import apply_status_transition


router = APIRouter()

# ------------------------------------------------------------ monitoring
# Phase 4: the live monitoring loop. A session watches one instrument
# and timeframe against a trading plan, continuously, through the
# states in docs/MONITORING_LOOP.md. Prices come from the feed
# (feed.py): simulated (deterministic, labelled) or live (OANDA v20 read-only
# feed, or the generic REST feed). The state machine lives in monitoring.py — this
# section is HTTP only: resolve the plan and feed, build the tick
# observation, advance the session, and sync the linked trade plan.

@router.post("/monitoring/sessions", status_code=201, dependencies=[Depends(require_auth)])
def create_monitoring_session(
    req: MonitoringSessionCreate,
    store: StrategyStore = Depends(get_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    feed: PriceFeed | None = Depends(get_feed_provider_dep),
) -> dict:
    """Start a monitoring session.

    The session starts in WATCHING. Live mode requires a configured
    price feed — without a configured feed it is an honest 503, never a
    silent fall-back to simulation. Simulated mode is labelled as
    simulation on the session and on every price it produces.
    """
    if req.strategy_id is not None:
        plan = store.get(req.strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
    else:
        plan = store.get_active()
        if plan is None:
            raise HTTPException(status_code=404, detail="no active trading plan")

    linked: TradePlan | None = None
    if req.trade_plan_id is not None:
        linked = _load_trade_plan_or_404(req.trade_plan_id, trade_plan_store)

    if req.feed_mode.value == "live" and feed is None:
        raise HTTPException(status_code=503, detail=FEED_NOT_CONFIGURED_MESSAGE)

    instrument = req.instrument or (
        linked.instrument if linked is not None else "EUR/USD"
    )
    timeframe = req.timeframe or (
        linked.timeframe if linked is not None else "15M"
    )
    feed_label = (
        "LIVE — authorised broker / licensed market-data feed"
        if req.feed_mode.value == "live"
        else SIMULATED_LABEL
    )

    now = datetime.now(timezone.utc).isoformat()
    session = MonitoringSession(
        id=uuid.uuid4().hex[:12],
        created_at=now,
        updated_at=now,
        strategy_id=plan.id,
        strategy_name=plan.name,
        trade_plan_id=req.trade_plan_id,
        instrument=instrument,
        timeframe=timeframe,
        feed_mode=req.feed_mode,
        feed_label=feed_label,
        state=MonitoringState.WATCHING,
        trades_today=req.trades_today,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
        simulation_prices=req.simulation_prices,
        simulation_seed=req.simulation_seed,
        simulation_start_price=req.simulation_start_price,
    )
    monitoring.log_instruction(
        session,
        f"Session started — watching {instrument} {timeframe} against "
        f"plan '{plan.name}' ({feed_label}).",
        rule="session started",
    )
    monitoring_store.create(session.model_dump(mode="json"))
    return {"created": True, "session": session.model_dump(mode="json")}


@router.get("/monitoring/sessions", dependencies=[Depends(require_auth)])
def list_monitoring_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Most recent monitoring sessions first."""
    return {"sessions": monitoring_store.list(limit=limit)}


@router.get("/monitoring/sessions/{session_id}", dependencies=[Depends(require_auth)])
def get_monitoring_session(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """One monitoring session, with its instruction log."""
    return _load_session(session_id, monitoring_store).model_dump(mode="json")


@router.post("/monitoring/sessions/{session_id}/tick", dependencies=[Depends(require_auth)])
def monitoring_tick(
    session_id: str,
    req: MonitoringTickRequest,
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    notification_store: NotificationStore = Depends(get_notification_store),
    journal_store: JournalStore = Depends(get_journal_store),
    feed: PriceFeed | None = Depends(get_feed_provider_dep),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    scorecard_store: ScorecardStore = Depends(get_scorecard_store),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Feed one observation to a session and advance the loop.

    The observation is either inline (price, per-rule conditions,
    direction, levels) or pulled from a Phase 2 screenshot analysis
    (``screenshot_analysis_id``). When no price is given, it comes
    from the session's feed: the simulated feed steps its script (or
    seeded walk) forward one tick; the live feed asks the configured
    provider. The response is the updated session document.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(
            status_code=409, detail="session is stopped — start a new session"
        )
    if session.paused:
        raise HTTPException(
            status_code=409,
            detail=(
                "session is paused — resume monitoring to advance the "
                "loop (voice: 'resume monitoring')"
            ),
        )
    plan = store.get(session.strategy_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")

    linked: TradePlan | None = None
    if session.trade_plan_id is not None:
        linked = _load_trade_plan_or_404(
            session.trade_plan_id, trade_plan_store
        )

    # --- Build the observation -------------------------------------
    conditions: dict[str, tuple[bool, str]] = {}
    direction = req.direction
    entry, stop_loss, take_profit = req.entry, req.stop_loss, req.take_profit
    invalidation = req.invalidation
    if req.screenshot_analysis_id is not None:
        analysis = analysis_store.get(req.screenshot_analysis_id)
        if analysis is None:
            raise HTTPException(status_code=404, detail="analysis not found")
        if (
            analysis.get("instrument") != session.instrument
            or analysis.get("timeframe") != session.timeframe
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Screenshot analysis is for "
                    f"{analysis.get('instrument')} "
                    f"{analysis.get('timeframe')}, but this session "
                    f"watches {session.instrument} {session.timeframe}."
                ),
            )
        for item in analysis.get("checklist", []):
            conditions[item["rule"]] = (
                bool(item.get("passed")),
                str(item.get("evidence", "")),
            )
        if direction is None:
            verdict = analysis.get("verdict")
            direction = verdict if verdict in ("BUY", "SELL") else "NONE"
        levels = analysis.get("levels") or {}
        if entry is None:
            entry = levels.get("entry")
        if stop_loss is None:
            stop_loss = levels.get("stop_loss")
        if take_profit is None:
            take_profit = levels.get("take_profit")
    if req.conditions is not None:
        for item in req.conditions:
            conditions[item.rule] = (item.passed, item.evidence)

    # --- Price: from the request, or from the session's feed --------
    price = req.price
    if price is None:
        if session.feed_mode.value == "simulated":
            sim = SimulatedFeed(
                start_price=session.simulation_start_price,
                seed=session.simulation_seed,
                pip_size=session.pip_size,
                prices=session.simulation_prices,
            )
            price = sim.price_at(session.feed_cursor)
            session.feed_cursor += 1
        else:
            if feed is None:
                raise HTTPException(
                    status_code=503, detail=FEED_NOT_CONFIGURED_MESSAGE
                )
            try:
                quote = feed.latest_price(session.instrument)
            except (UnmappableSymbolError, UnsupportedTimeframeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except FeedError as exc:
                raise HTTPException(
                    status_code=502, detail=f"price feed failed: {exc}"
                ) from exc
            price = quote.price

    # Step 6 trailing candles: bridge payload wins, else OANDA
    # server-side (closed candles only), else none — the monitor
    # keeps the stop and says trailing is unavailable.
    tick_candles = None
    candle_source = None
    if req.candles_json:
        try:
            parsed = parse_candles_json(req.candles_json)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if parsed and parsed["candles"]:
            tick_candles = [
                c for c in parsed["candles"] if c.complete is not False
            ]
            candle_source = "MT5 bridge candles"
    if (
        tick_candles is None
        and oanda_feed is not None
        and session.state in (
            MonitoringState.IN_TRADE, MonitoringState.MANAGING
        )
        and (session.trade or {}).get("partial_taken")
    ):
        try:
            fetched = oanda_feed.recent_candles(
                session.instrument, session.timeframe, limit=100
            )
            if fetched:
                tick_candles = fetched
                candle_source = "OANDA candles"
        except Exception:
            tick_candles = None  # honest unavailable, never invented

    obs = TickObservation(
        price=price,
        conditions=conditions,
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        htf_bias=req.htf_bias,
        excluded_present=list(req.excluded_present),
        vision_conflicts_feed=req.vision_conflicts_feed,
        instrument_identifiable=req.instrument_identifiable,
        invalidation=invalidation,
        candles=tick_candles,
        candle_source=candle_source,
    )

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
    return updated.model_dump(mode="json")

@router.post("/monitoring/sessions/{session_id}/confirm-entry", dependencies=[Depends(require_auth)])
def confirm_monitoring_entry(
    session_id: str,
    store: StrategyStore = Depends(get_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    journal_store: JournalStore = Depends(get_journal_store),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Trader confirms the instructed entry: CONFIRMATION -> IN_TRADE.

    The linked trade plan, if any, moves from planned to active.
    Confirming alone never trades — the app never places, modifies
    or cancels orders (Decision D2). To take the trade, the trader
    places it in their own broker and records it with
    ``took-trade``.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    # News guard (Step 3): re-check at the moment of entry — a
    # blackout may have opened since CONFIRMATION was issued.
    plan = store.get(session.strategy_id)
    if plan is not None:
        _news_block_or_409(plan, session.instrument, news_service)
    # Step 6: kill switch / daily loss re-checked at entry moment.
    block = _entry_block_reason(plan, journal_store, safety_store)
    if block:
        raise HTTPException(status_code=409, detail=block)
    try:
        updated = monitoring.confirm_entry(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    _activate_linked_plan(updated, trade_plan_store)

    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


@router.post("/monitoring/sessions/{session_id}/took-trade", dependencies=[Depends(require_auth)])
def took_trade(
    session_id: str,
    store: StrategyStore = Depends(get_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Trader took the instructed entry in their broker (Feature 11).

    The app never places trades — this records that the USER took
    the trade the AI called. From CONFIRMATION it confirms the
    entry first (session -> IN_TRADE, linked plan planned -> active,
    one trade counted), exactly like confirm-entry; from IN_TRADE /
    MANAGING it only logs. The journal entry is built from the
    session's validated levels (engine-approved entry/SL/TP/lots) —
    never from anything the trader types.

    Idempotent: a second call returns the existing open entry
    (``already_taken: true``) and changes nothing — a double-click
    never logs the trade twice and never counts a second trade.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    if session.state is MonitoringState.CONFIRMATION:
        # News guard (Step 3): same entry gate as confirm-entry.
        plan = store.get(session.strategy_id)
        if plan is not None:
            _news_block_or_409(plan, session.instrument, news_service)
        block = _entry_block_reason(plan, journal_store, safety_store)
        if block:
            raise HTTPException(status_code=409, detail=block)
        try:
            updated = monitoring.confirm_entry(session)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _activate_linked_plan(updated, trade_plan_store)
    elif session.state in (
        MonitoringState.IN_TRADE,
        MonitoringState.MANAGING,
    ):
        updated = session
    else:
        raise HTTPException(
            status_code=409,
            detail=(
                "no entry has been called — the AI must call an entry "
                f"(state is {session.state.value}) before it can be taken"
            ),
        )
    if updated.trade is None:
        raise HTTPException(
            status_code=409,
            detail="no validated trade levels — nothing to take",
        )
    existing = journal_store.find_open_for_monitoring_session(updated.id)
    if existing is not None:
        monitoring_store.update(updated.model_dump(mode="json"))
        return {
            "session": updated.model_dump(mode="json"),
            "journal_entry": existing,
            "already_taken": True,
        }
    trade = updated.trade
    risk = updated.risk or {}
    entry = journal_store.create(
        {
            "source": "user_took_trade",
            "strategy_name": updated.strategy_name,
            "instrument": updated.instrument,
            "timeframe": updated.timeframe,
            "direction": str(trade["direction"]),
            "entry": float(trade["entry"]),
            "stop_loss": float(trade["stop_loss"]),
            "take_profit": float(trade["take_profit"]),
            "lots": risk.get("position_size_lots"),
            "status": "open",
            "trade_plan_id": updated.trade_plan_id,
            "monitoring_session_id": updated.id,
            "ai_notes": _ai_notes_from_session(updated),
            "session": session_for_time(
                datetime.now(timezone.utc).isoformat()
            ),
            "note": (
                "Taken by the trader in their broker — the app never "
                "places trades."
            ),
        }
    )
    monitoring_store.update(updated.model_dump(mode="json"))
    return {
        "session": updated.model_dump(mode="json"),
        "journal_entry": entry,
        "already_taken": False,
    }


@router.post("/monitoring/sessions/{session_id}/close-trade", dependencies=[Depends(require_auth)])
def close_trade(
    session_id: str,
    req: CloseTradeRequest,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Trader closed the open trade in their broker (Feature 11).

    "I closed it" with the exit price. The outcome in R is computed
    by the backend risk engine from the session's validated
    entry/stop loss and this exit price — never by the frontend,
    never by the model. The linked trade plan closes with the same
    outcome, and the journal entry for the trade closes with it
    (the open "took trade" entry is closed in place when one
    exists; otherwise a closed entry is written once). The session
    moves to EXITED; the next tick returns the loop to WATCHING.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    try:
        updated = monitoring.close_trade_by_trader(session, req.exit_price)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if updated.trade_plan_id is not None:
        raw = trade_plan_store.get(updated.trade_plan_id)
        if raw is not None:
            try:
                linked = TradePlan(**raw)
            except Exception:
                linked = None
            if linked is not None and linked.status in (
                TradePlanStatus.ACTIVE,
                TradePlanStatus.MANAGED,
            ):
                try:
                    closed = apply_status_transition(
                        linked,
                        TradePlanStatus.CLOSED,
                        updated.outcome_r,
                    )
                except ValueError:
                    closed = None
                if closed is not None:
                    trade_plan_store.update(
                        closed.model_dump(mode="json")
                    )

    trade = updated.trade or {}
    journal_entry = _journal_trade_close(
        journal_store,
        source="user_closed_trade",
        strategy_name=updated.strategy_name,
        instrument=updated.instrument,
        timeframe=updated.timeframe,
        direction=str(trade.get("direction", "")),
        entry=float(trade["entry"]),
        stop_loss=float(trade["stop_loss"]),
        take_profit=float(trade["take_profit"]),
        outcome_r=updated.outcome_r if updated.outcome_r is not None else 0.0,
        trade_plan_id=updated.trade_plan_id,
        monitoring_session_id=updated.id,
        exit_price=req.exit_price,
        ai_notes=_ai_notes_from_session(updated),
    )
    if journal_entry is None and updated.trade_plan_id is not None:
        journal_entry = journal_store.find_closed_for_trade_plan(
            updated.trade_plan_id
        )

    monitoring_store.update(updated.model_dump(mode="json"))
    _emit_notification(
        notification_store,
        type=NotificationType.EXIT,
        title=(
            f"Trade closed by trader — "
            f"{updated.outcome_r:+.2f}R"
            if updated.outcome_r is not None
            else "Trade closed by trader"
        ),
        body=(
            f"Closed at {req.exit_price}. Outcome: "
            f"{updated.outcome_r:+.2f}R."
            if updated.outcome_r is not None
            else f"Closed at {req.exit_price}."
        ),
        monitoring_session_id=updated.id,
        trade_plan_id=updated.trade_plan_id,
    )
    return {
        "session": updated.model_dump(mode="json"),
        "journal_entry": journal_entry,
        "outcome_r": updated.outcome_r,
    }


@router.post("/monitoring/sessions/{session_id}/decline", dependencies=[Depends(require_auth)])
def decline_monitoring_entry(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Trader declines the instructed entry: CONFIRMATION -> WATCHING."""
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    try:
        updated = monitoring.decline_entry(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


@router.post("/monitoring/sessions/{session_id}/stop", dependencies=[Depends(require_auth)])
def stop_monitoring_session(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Stop the session: any state -> IDLE. Idempotent — stopping an
    already-stopped session returns it unchanged. An open trade plan
    is left as-is; the trader manages it manually."""
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        return session.model_dump(mode="json")
    updated = monitoring.stop_session(session)
    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


@router.post("/monitoring/sessions/{session_id}/reset", dependencies=[Depends(require_auth)])
def reset_monitoring_session(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Reset the session: any state -> WATCHING, setup forgotten."""
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(
            status_code=409, detail="cannot reset a stopped session"
        )
    try:
        updated = monitoring.reset_session(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")

notifications_router = APIRouter()

# ------------------------------------------------------------ notifications
# Phase 5: in-app notifications for monitoring events and analysis
# verdicts. Created inline where the events happen (analysis
# endpoint, monitoring tick) — not by a separate polling job. An
# optional webhook (NOTIFY_WEBHOOK_URL) forwards them; a failed
# webhook delivery never breaks the request that produced the
# notification.


@notifications_router.get("/notifications", dependencies=[Depends(require_auth)])
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Most recent notifications first (`?unread_only=1` for unread)."""
    return {
        "notifications": notification_store.list(
            limit=limit, unread_only=unread_only
        )
    }


@notifications_router.post("/notifications/{notification_id}/read", dependencies=[Depends(require_auth)])
def mark_notification_read(
    notification_id: str,
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Mark one notification read."""
    raw = notification_store.mark_read(notification_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="notification not found")
    return raw


@notifications_router.post("/notifications/read-all", dependencies=[Depends(require_auth)])
def mark_all_notifications_read(
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Mark every notification read."""
    return {"marked_read": notification_store.mark_all_read()}

"""Plans router (Phase R2): strategy plans and executable trade
plans. Two router objects so main.py can include them at their
original positions in the route table (strategies before analysis,
trade-plans after self-test). Moved verbatim from main.py.
"""

from auth import require_auth
from deps import (
    get_analysis_store,
    get_journal_store,
    get_store,
    get_trade_plan_store,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
from models import (
    TradePlan,
    TradePlanCreateRequest,
    TradePlanStatus,
    TradePlanStatusUpdate,
    TradingPlanCreate,
    TradingPlanOut,
)
from risk_engine import calculate_trade
from services.session_service import (
    _ai_notes_from_analysis,
    _journal_trade_close,
)
from store import (
    AnalysisStore,
    JournalStore,
    StrategyStore,
    TradePlanStore,
)
from trade_plans import (
    apply_status_transition,
    build_trade_plan,
)


def _out(plan, store: StrategyStore) -> dict:
    return TradingPlanOut(**plan.model_dump(mode="json"), active=plan.id == store.active_id()).model_dump(mode="json")

strategies_router = APIRouter()

# -------------------------------------------------------------- plans
# NOTE: /strategies/active is declared before /strategies/{plan_id} so
# FastAPI matches "active" as the literal route, not as a plan id.

@strategies_router.get("/strategies", dependencies=[Depends(require_auth)])
def list_strategies(store: StrategyStore = Depends(get_store)) -> dict:
    """List all saved trading plans, with each plan's active flag."""
    return {"plans": [_out(p, store) for p in store.list()]}


@strategies_router.post("/strategies", status_code=201, dependencies=[Depends(require_auth)])
def create_strategy(
    plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Save a new trading plan. Validation is done by the Pydantic
    model: min RR below 1.0, risk % above 100, or an empty conditions
    list are rejected with a 422. New plans start inactive."""
    saved = store.create(plan)
    return {"saved": True, "plan": _out(saved, store)}


@strategies_router.get("/strategies/active", dependencies=[Depends(require_auth)])
def get_active_strategy(store: StrategyStore = Depends(get_store)) -> dict:
    """Return the active plan — the one the engine enforces."""
    plan = store.get_active()
    if plan is None:
        raise HTTPException(status_code=404, detail="no active trading plan")
    return _out(plan, store)


@strategies_router.get("/strategies/{plan_id}", dependencies=[Depends(require_auth)])
def get_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    plan = store.get(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return _out(plan, store)


@strategies_router.put("/strategies/{plan_id}", dependencies=[Depends(require_auth)])
def update_strategy(
    plan_id: str, plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Replace a plan's fields (validated). Id and active status are
    preserved."""
    updated = store.update(plan_id, plan)
    if updated is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"saved": True, "plan": _out(updated, store)}


@strategies_router.delete("/strategies/{plan_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> None:
    """Delete a plan. Deleting the active plan leaves no active plan."""
    if not store.delete(plan_id):
        raise HTTPException(status_code=404, detail="strategy plan not found")


@strategies_router.post("/strategies/{plan_id}/activate", dependencies=[Depends(require_auth)])
def activate_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    """Make a plan the active one. Only one plan is active at a time."""
    plan = store.activate(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"activated": True, "plan": _out(plan, store)}

trade_plans_router = APIRouter()

# ------------------------------------------------------------ trade plans
# Phase 3: executable trade plans. An approved analysis (or manual
# levels) becomes a saved plan with engine numbers and management
# rules. A vetoed setup can never become a plan — the levels are
# re-validated by the risk engine under the enforcing plan's rules
# before anything is stored.


@trade_plans_router.post("/trade-plans", status_code=201, dependencies=[Depends(require_auth)])
def create_trade_plan(
    req: TradePlanCreateRequest,
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """Create an executable trade plan from an approved analysis or
    manual levels.

    Exactly one source must be given. From an analysis: the levels,
    instrument and timeframe come from that analysis, and the
    analysis must be an approved BUY/SELL (a NO TRADE analysis is a
    422 with its reasons). Manual levels must be complete. Either
    way the levels are re-run through the deterministic risk engine
    with the enforcing plan's minimum RR and maximum risk — a veto
    (422) means no plan is created.
    """
    manual_fields = [
        req.direction,
        req.instrument,
        req.timeframe,
        req.entry,
        req.stop_loss,
        req.take_profit,
    ]
    if req.analysis_id is not None and any(f is not None for f in manual_fields):
        raise HTTPException(
            status_code=422,
            detail=(
                "Give either analysis_id or manual levels, not both. "
                "From an analysis, the levels come from that analysis."
            ),
        )

    analysis_id: str | None = None
    if req.analysis_id is not None:
        analysis = analysis_store.get(req.analysis_id)
        if analysis is None:
            raise HTTPException(status_code=404, detail="analysis not found")
        levels = analysis.get("levels")
        if analysis.get("verdict") not in ("BUY", "SELL") or not levels:
            reasons = analysis.get("reasons") or analysis.get("vetoes") or [
                "the analysis was not an approved setup"
            ]
            raise HTTPException(
                status_code=422,
                detail=(
                    "Cannot build a trade plan from a vetoed or "
                    f"incomplete analysis: {'; '.join(reasons)}"
                ),
            )
        analysis_id = req.analysis_id
        direction = analysis["verdict"]
        instrument = analysis["instrument"]
        timeframe = analysis["timeframe"]
        entry = levels["entry"]
        stop_loss = levels["stop_loss"]
        take_profit = levels["take_profit"]
        strategy_id = req.strategy_id or analysis["strategy_id"]
    else:
        missing = [
            name
            for name, value in zip(
                (
                    "direction",
                    "instrument",
                    "timeframe",
                    "entry",
                    "stop_loss",
                    "take_profit",
                ),
                manual_fields,
            )
            if value is None
        ]
        if missing:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Manual trade plans need direction, instrument, "
                    f"timeframe, entry, stop loss and take profit "
                    f"(missing: {', '.join(missing)}). Or give analysis_id."
                ),
            )
        direction = req.direction  # type: ignore[assignment]
        instrument = req.instrument  # type: ignore[assignment]
        timeframe = req.timeframe  # type: ignore[assignment]
        entry = req.entry  # type: ignore[assignment]
        stop_loss = req.stop_loss  # type: ignore[assignment]
        take_profit = req.take_profit  # type: ignore[assignment]
        strategy_id = req.strategy_id
        if strategy_id is None:
            active = store.get_active()
            if active is None:
                raise HTTPException(
                    status_code=404, detail="no active trading plan"
                )
            strategy_id = active.id

    plan = store.get(strategy_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")

    result = calculate_trade(
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        min_rr=plan.minimum_rr,
        max_risk_percent=plan.max_account_risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
    )
    if not result.approved:
        raise HTTPException(
            status_code=422,
            detail=(
                "The setup fails the plan's rules and cannot become a "
                f"trade plan: {'; '.join(result.vetoes)}"
            ),
        )

    tp2_result = None
    if req.take_profit_2 is not None:
        tp2_result = calculate_trade(
            direction=direction,
            entry=entry,
            stop_loss=stop_loss,
            take_profit=req.take_profit_2,
            account_balance=req.account_balance,
            risk_percent=req.risk_percent,
            min_rr=plan.minimum_rr,
            max_risk_percent=plan.max_account_risk_percent,
            pip_size=req.pip_size,
            pip_value_per_lot=req.pip_value_per_lot,
        )
        if not tp2_result.approved:
            raise HTTPException(
                status_code=422,
                detail=(
                    "The second take profit fails the plan's rules: "
                    f"{'; '.join(tp2_result.vetoes)}"
                ),
            )

    invalidation = (
        req.invalidation if req.invalidation is not None else stop_loss
    )
    trade_plan = build_trade_plan(
        analysis_id=analysis_id,
        strategy_id=plan.id,
        strategy_name=plan.name,
        direction=direction,
        instrument=instrument,
        timeframe=timeframe,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        take_profit_2=req.take_profit_2,
        take_profit_2_result=tp2_result,
        invalidation=invalidation,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
        result=result,
        partial_percent=req.partial_percent,
        notes=req.notes,
    )
    trade_plan_store.create(trade_plan.model_dump(mode="json"))
    return {
        "created": True,
        "trade_plan": trade_plan.model_dump(mode="json"),
    }


@trade_plans_router.get("/trade-plans", dependencies=[Depends(require_auth)])
def list_trade_plans(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """Most recent trade plans first, optionally filtered by status."""
    plans = trade_plan_store.list(limit=1000)
    if status is not None:
        plans = [p for p in plans if p.get("status") == status]
    return {"trade_plans": plans[:limit]}


@trade_plans_router.get("/trade-plans/{plan_id}", dependencies=[Depends(require_auth)])
def get_trade_plan(
    plan_id: str,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """One trade plan by id."""
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    return raw


@trade_plans_router.post("/trade-plans/{plan_id}/status", dependencies=[Depends(require_auth)])
def update_trade_plan_status(
    plan_id: str,
    req: TradePlanStatusUpdate,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
) -> dict:
    """Move a trade plan through its lifecycle.

    planned -> active -> managed -> closed (active may also close
    directly). Closing requires ``outcome_r`` — the realised result
    in R. An invalid transition is a 409. Closing also writes the
    trade to the journal (source ``trade_plan_close``) — once; a
    close already recorded by the monitoring loop is not duplicated.
    """
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    try:
        plan = TradePlan(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored trade plan is corrupt: {exc}"
        ) from exc
    try:
        updated = apply_status_transition(plan, req.status, req.outcome_r)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    trade_plan_store.update(updated.model_dump(mode="json"))
    if (
        req.status is TradePlanStatus.CLOSED
        and updated.outcome_r is not None
    ):
        _journal_trade_close(
            journal_store,
            source="trade_plan_close",
            strategy_name=updated.strategy_name,
            instrument=updated.instrument,
            timeframe=updated.timeframe,
            direction=updated.direction,
            entry=updated.entry,
            stop_loss=updated.stop_loss,
            take_profit=updated.take_profit,
            outcome_r=updated.outcome_r,
            trade_plan_id=updated.id,
            analysis_id=updated.analysis_id,
            ai_notes=_ai_notes_from_analysis(
                analysis_store, updated.analysis_id
            ),
        )
    return {
        "updated": True,
        "trade_plan": updated.model_dump(mode="json"),
    }


@trade_plans_router.delete("/trade-plans/{plan_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_trade_plan(
    plan_id: str,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> None:
    """Delete a trade plan."""
    if not trade_plan_store.delete(plan_id):
        raise HTTPException(status_code=404, detail="trade plan not found")

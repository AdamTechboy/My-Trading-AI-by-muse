"""Trading AI backend — FastAPI (Phase 1).

Phase 1: trading strategy configuration. A trader can save trading
plans, activate one, and the deterministic risk engine enforces the
active plan's minimum risk-to-reward and maximum account risk on every
calculation.

Storage is the JSON-file store in ``store.py`` (local dev). It is
replaced by Supabase when the database is connected; the API shapes
stay the same. See ``backend/README.md``.

Risk numbers come only from ``risk_engine.py``. This module validates
inputs and enforces plan rules — it never computes a risk figure itself.
"""

import os

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from models import RiskRequest, TradingPlanCreate, TradingPlanOut
from risk_engine import calculate_trade
from store import StrategyStore

app = FastAPI(
    title="Trading AI API",
    description=(
        "Personal AI trading assistant. Analyses charts against the "
        "trader's own saved plan. Not financial advice."
    ),
    version="0.2.0",
)

# The frontend (Next.js, localhost:3000 in dev) calls this API from the
# browser, so CORS must allow it. Restrict in production via the
# CORS_ORIGINS environment variable (comma-separated).
_cors_origins = [
    o.strip()
    for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- store

_store: StrategyStore | None = None


def get_store() -> StrategyStore:
    """Return the process-wide strategy store (overridable in tests)."""
    global _store
    if _store is None:
        _store = StrategyStore()
    return _store


def _out(plan, store: StrategyStore) -> dict:
    return TradingPlanOut(**plan.model_dump(mode="json"), active=plan.id == store.active_id()).model_dump(mode="json")


# ---------------------------------------------------------------- health

@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "trading-ai-backend", "version": "0.2.0"}


# ---------------------------------------------------------------- risk

@app.post("/risk/calculate")
def risk_calculate(req: RiskRequest, store: StrategyStore = Depends(get_store)) -> dict:
    """Validate levels and compute risk numbers deterministically.

    When ``strategy_id`` is given, the named plan's minimum RR and
    maximum account risk % are enforced instead of the request's own
    values, and the response names the plan that was enforced. A
    response with ``approved: false`` must never be presented as a
    valid trade.
    """
    enforced = None
    min_rr = req.min_rr
    max_risk_percent = req.max_risk_percent
    if req.strategy_id is not None:
        plan = store.get(req.strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
        min_rr = plan.minimum_rr
        max_risk_percent = plan.max_account_risk_percent
        enforced = {
            "id": plan.id,
            "name": plan.name,
            "minimum_rr": plan.minimum_rr,
            "max_account_risk_percent": plan.max_account_risk_percent,
        }
    result = calculate_trade(
        direction=req.direction,
        entry=req.entry,
        stop_loss=req.stop_loss,
        take_profit=req.take_profit,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        min_rr=min_rr,
        max_risk_percent=max_risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
    )
    return {
        "approved": result.approved,
        "direction": result.direction,
        "entry": result.entry,
        "stop_loss": result.stop_loss,
        "take_profit": result.take_profit,
        "risk_pips": result.risk_pips,
        "reward_pips": result.reward_pips,
        "risk_reward_ratio": result.risk_reward_ratio,
        "risk_amount": result.risk_amount,
        "position_size_lots": result.position_size_lots,
        "vetoes": result.vetoes,
        "strategy_enforced": enforced,
    }


# -------------------------------------------------------------- plans
# NOTE: /strategies/active is declared before /strategies/{plan_id} so
# FastAPI matches "active" as the literal route, not as a plan id.

@app.get("/strategies")
def list_strategies(store: StrategyStore = Depends(get_store)) -> dict:
    """List all saved trading plans, with each plan's active flag."""
    return {"plans": [_out(p, store) for p in store.list()]}


@app.post("/strategies", status_code=201)
def create_strategy(
    plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Save a new trading plan. Validation is done by the Pydantic
    model: min RR below 1.0, risk % above 100, or an empty conditions
    list are rejected with a 422. New plans start inactive."""
    saved = store.create(plan)
    return {"saved": True, "plan": _out(saved, store)}


@app.get("/strategies/active")
def get_active_strategy(store: StrategyStore = Depends(get_store)) -> dict:
    """Return the active plan — the one the engine enforces."""
    plan = store.get_active()
    if plan is None:
        raise HTTPException(status_code=404, detail="no active trading plan")
    return _out(plan, store)


@app.get("/strategies/{plan_id}")
def get_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    plan = store.get(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return _out(plan, store)


@app.put("/strategies/{plan_id}")
def update_strategy(
    plan_id: str, plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Replace a plan's fields (validated). Id and active status are
    preserved."""
    updated = store.update(plan_id, plan)
    if updated is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"saved": True, "plan": _out(updated, store)}


@app.delete("/strategies/{plan_id}", status_code=204)
def delete_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> None:
    """Delete a plan. Deleting the active plan leaves no active plan."""
    if not store.delete(plan_id):
        raise HTTPException(status_code=404, detail="strategy plan not found")


@app.post("/strategies/{plan_id}/activate")
def activate_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    """Make a plan the active one. Only one plan is active at a time."""
    plan = store.activate(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"activated": True, "plan": _out(plan, store)}


# ------------------------------------------------------------ analysis
# Phase 2 placeholder. Screenshot analysis and the monitoring loop are
# not implemented yet.

@app.post("/analysis/screenshot")
def analyse_screenshot() -> dict:
    return {
        "status": "not_implemented",
        "detail": "Chart screenshot analysis is Phase 2. See docs/ARCHITECTURE.md.",
    }


@app.get("/monitoring/state")
def monitoring_state() -> dict:
    return {
        "status": "not_implemented",
        "detail": "The continuous monitoring loop is Phase 4. See docs/MONITORING_LOOP.md.",
    }

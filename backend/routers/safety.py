"""Safety router (Phase R2): kill-switch status/toggle plus the
deterministic risk calculator (folded here — it is a safety check,
not a plan CRUD route). Moved verbatim from main.py.
"""

from auth import require_auth
from deps import (
    _kill_switch,
    get_safety_store,
    get_store,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)
from models import (
    KillSwitchRequest,
    RiskRequest,
)
from risk_engine import calculate_trade
from store import (
    SafetyStore,
    StrategyStore,
)


router = APIRouter()

# ---------------------------------------------------------------- safety
# Step 6 kill switch: env (TRADING_KILL_SWITCH) forces STOP_TRADING
# regardless of the UI; the UI toggle persists in app_meta. Both
# block new entries only — open-trade management always works.

@router.get("/safety/status", dependencies=[Depends(require_auth)])
def safety_status(
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    return _kill_switch(safety_store)


@router.post("/safety/kill-switch", dependencies=[Depends(require_auth)])
def set_kill_switch(
    req: KillSwitchRequest,
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    safety_store.set_kill_switch_ui(req.enabled)
    return _kill_switch(safety_store)


# ---------------------------------------------------------------- risk

@router.post("/risk/calculate", dependencies=[Depends(require_auth)])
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
        symbol=req.symbol,
        price=req.price,
        quote_rate=req.quote_rate,
        tick_value=req.tick_value,
        tick_size=req.tick_size,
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
        "symbol": req.symbol,
        "pip_size": result.pip_size,
        "pip_value_per_lot": result.pip_value_per_lot,
        "rate_needed": result.rate_needed,
        "rate_needed_reason": result.rate_needed_reason,
        "vetoes": result.vetoes,
        "strategy_enforced": enforced,
    }

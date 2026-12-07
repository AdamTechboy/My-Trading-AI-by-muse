"""Trading AI backend — FastAPI skeleton (Phase 1).

Endpoints are placeholders for the phased build. The only production
logic in this skeleton is the deterministic risk engine
(``risk_engine.py``) — every risk number in the product comes from it.
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from risk_engine import calculate_trade

app = FastAPI(
    title="Trading AI API",
    description=(
        "Personal AI trading assistant. Analyses charts against the "
        "trader's own saved plan. Not financial advice."
    ),
    version="0.1.0",
)


# ---------------------------------------------------------------- models

class RiskRequest(BaseModel):
    direction: str = Field(pattern="^(BUY|SELL)$")
    entry: float
    stop_loss: float
    take_profit: float
    account_balance: float = Field(gt=0)
    risk_percent: float = Field(gt=0, le=100)
    min_rr: float = Field(default=2.0, gt=0)
    max_risk_percent: float | None = None
    pip_size: float = Field(default=0.0001, gt=0)
    pip_value_per_lot: float = Field(default=10.0, gt=0)


class StrategyPlan(BaseModel):
    """A saved trading plan. Full schema: strategy_schema.json."""

    name: str = "Default plan"
    trading_style: str = "Scalping"
    market: str = "Forex"
    timeframes: list[str] = ["15M", "5M"]
    strategy: str = "Market structure + liquidity + order blocks"
    entry_conditions: list[str] = [
        "liquidity_sweep",
        "market_structure_shift",
    ]
    stop_loss_rule: str = "beyond_invalidation_point"
    minimum_rr: float = 2.0
    max_account_risk_percent: float = 1.0
    max_trades_per_day: int = 3


# ---------------------------------------------------------------- health

@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "trading-ai-backend", "version": "0.1.0"}


# ---------------------------------------------------------------- risk

@app.post("/risk/calculate")
def risk_calculate(req: RiskRequest) -> dict:
    """Validate levels and compute risk numbers deterministically.

    Returns the full calculation, including any vetoes. A response with
    ``approved: false`` must never be presented as a valid trade.
    """
    result = calculate_trade(
        direction=req.direction,
        entry=req.entry,
        stop_loss=req.stop_loss,
        take_profit=req.take_profit,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        min_rr=req.min_rr,
        max_risk_percent=req.max_risk_percent,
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
    }


# ------------------------------------------------------- strategy routes
# Placeholder routes for Phase 1. Persistence moves to Supabase; these
# keep the API shape stable while the storage layer is built.

_PLANS: dict[str, StrategyPlan] = {}


@app.get("/strategies")
def list_strategies() -> dict:
    """List saved trading plans (in-memory placeholder)."""
    return {"plans": [p.model_dump() for p in _PLANS.values()]}


@app.post("/strategies", status_code=201)
def save_strategy(plan: StrategyPlan) -> dict:
    """Save a trading plan (in-memory placeholder)."""
    _PLANS[plan.name] = plan
    return {"saved": True, "name": plan.name, "plan": plan.model_dump()}


@app.get("/strategies/{name}")
def get_strategy(name: str) -> dict:
    plan = _PLANS.get(name)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return plan.model_dump()


# ------------------------------------------------------------ analysis
# Phase 2 placeholder. Screenshot analysis and the monitoring loop are
# not implemented in this skeleton.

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

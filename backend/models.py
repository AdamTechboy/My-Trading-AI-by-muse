"""Pydantic models for Trading AI Phase 1.

These models mirror ``strategy_schema.json`` exactly — the JSON schema is
the contract, these classes are its Python form. Field names, enums and
bounds match the schema, with one deliberate tightening documented below:

* ``minimum_rr`` must be >= 1.0. The schema only requires > 0, but a
  plan that demands less reward than risk (RR below 1:1) is not a
  trading plan — it is a guaranteed way to lose money slowly. The API
  rejects it with a 422. The same bound applies to the schema's
  ``exclusiveMinimum: 0`` examples; the API is stricter on purpose.

No risk numbers are computed here. All arithmetic lives in
``risk_engine.py``.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class TradingStyle(str, Enum):
    SCALPING = "Scalping"
    DAY_TRADING = "Day trading"
    SWING_TRADING = "Swing trading"
    POSITION_TRADING = "Position trading"


class Market(str, Enum):
    FOREX = "Forex"
    CRYPTO = "Crypto"
    STOCKS = "Stocks"
    INDICES = "Indices"
    COMMODITIES = "Commodities"
    MULTIPLE = "Multiple"


class StopLossRule(str, Enum):
    BEYOND_INVALIDATION = "beyond_invalidation_point"
    BEYOND_STRUCTURE = "beyond_structure"
    FIXED_PIPS = "fixed_pips"
    ATR_MULTIPLE = "atr_multiple"


class TradingPlanCreate(BaseModel):
    """A trading plan as submitted by the trader (no id yet)."""

    name: str = "Default plan"
    trading_style: TradingStyle = TradingStyle.SCALPING
    market: Market = Market.FOREX
    timeframes: list[str] = Field(default=["15M", "5M"], min_length=1)
    strategy: str = "Market structure + liquidity + order blocks"
    entry_conditions: list[str] = Field(
        default=["liquidity_sweep", "market_structure_shift"], min_length=1
    )
    excluded_conditions: list[str] = Field(default_factory=list)
    stop_loss_rule: StopLossRule = StopLossRule.BEYOND_INVALIDATION
    minimum_rr: float = Field(default=2.0, ge=1.0)
    max_account_risk_percent: float = Field(default=1.0, gt=0, le=100)
    max_trades_per_day: int = Field(default=3, ge=1)


class TradingPlan(TradingPlanCreate):
    """A stored trading plan: the submitted fields plus its id."""

    id: str


class TradingPlanOut(TradingPlan):
    """A stored plan as returned by the API, with its active flag."""

    active: bool = False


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
    strategy_id: str | None = Field(
        default=None,
        description=(
            "Optional id of a saved plan. When given, the calculation "
            "uses that plan's minimum RR and maximum account risk % for "
            "vetoes, and the response names the plan enforced."
        ),
    )


# ----------------------------------------------------------------------
# The seeded default plan — the brief's example, exactly as specified.
# Kept here (not only in the seed JSON) so the store can always fall
# back to it when no data files exist yet.
# ----------------------------------------------------------------------

DEFAULT_PLAN_ID = "default"

DEFAULT_PLAN = TradingPlan(
    id=DEFAULT_PLAN_ID,
    name="Default plan",
    trading_style=TradingStyle.SCALPING,
    market=Market.FOREX,
    timeframes=["15M", "5M"],
    strategy="Market structure + liquidity + order blocks",
    entry_conditions=["liquidity_sweep", "market_structure_shift"],
    excluded_conditions=[],
    stop_loss_rule=StopLossRule.BEYOND_INVALIDATION,
    minimum_rr=2.0,
    max_account_risk_percent=1.0,
    max_trades_per_day=3,
)

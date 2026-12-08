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


# ----------------------------------------------------------------------
# Trade plans (Phase 3)
#
# A trade plan is an approved setup packaged as an executable plan:
# direction, levels, engine numbers and the management rules the
# Phase 4 monitoring loop will later act on. Every number here comes
# from ``risk_engine.calculate_trade`` — this module computes nothing.
# ----------------------------------------------------------------------


class TradePlanStatus(str, Enum):
    PLANNED = "planned"  # created, not yet entered
    ACTIVE = "active"  # entered, trade is open
    MANAGED = "managed"  # open and being managed (partial taken / SL moved)
    CLOSED = "closed"  # exited — outcome in R is recorded


class ManagementRules(BaseModel):
    """Deterministic management rules for one trade plan.

    All trigger prices are derived from the engine numbers: the
    breakeven trigger is entry +/- 1R (one risk distance in the
    trade's favour), the partial is taken at TP1, and the trailing
    rule locks in +1R once TP1 is hit. These are rules, not live
    prices — Phase 4 acts on them as the market moves.
    """

    breakeven_trigger: float = Field(
        description="Price at which the stop loss moves to entry (breakeven): entry +/- 1R."
    )
    breakeven_action: str = "Move stop loss to entry (breakeven)"
    partial_target: float = Field(
        description="Price of the first take-profit target (TP1): the partial is taken here."
    )
    partial_percent: float = Field(
        default=50.0,
        description="% of the position closed at the partial target.",
    )
    partial_action: str = "Close the partial % of the position at TP1"
    trailing_trigger: float = Field(
        description="Price at which trailing starts: TP1."
    )
    trailing_rule: str = Field(
        description="What happens after TP1: move the stop loss to lock in +1R, then trail it behind the latest structure. Never move it further from entry."
    )
    exit_rule: str = Field(
        description="When to exit: a close beyond the invalidation level ends the setup premise."
    )


class TradePlanCreateRequest(BaseModel):
    """Create a trade plan from an approved analysis or manual levels.

    Exactly one source must be given: ``analysis_id`` (the levels,
    instrument and timeframe come from that analysis) or manual
    levels (``direction``, ``instrument``, ``timeframe``, ``entry``,
    ``stop_loss``, ``take_profit``). Either way the levels are
    re-validated by the risk engine under the plan's rules before a
    trade plan is created — a vetoed setup never becomes a plan.
    """

    analysis_id: str | None = None
    strategy_id: str | None = Field(
        default=None,
        description=(
            "Plan to enforce. Defaults to the analysis's plan, or the "
            "active plan for manual levels."
        ),
    )
    direction: str | None = Field(default=None, pattern="^(BUY|SELL)$")
    instrument: str | None = None
    timeframe: str | None = None
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    take_profit_2: float | None = Field(
        default=None,
        description="Optional second target, beyond TP1 in the trade direction.",
    )
    invalidation: float | None = Field(
        default=None,
        description=(
            "Invalidation level. Defaults to the stop loss when not "
            "supplied separately."
        ),
    )
    account_balance: float = Field(default=10000.0, gt=0)
    risk_percent: float = Field(default=1.0, gt=0, le=100)
    pip_size: float = Field(default=0.0001, gt=0)
    pip_value_per_lot: float = Field(default=10.0, gt=0)
    partial_percent: float = Field(default=50.0, gt=0, lt=100)
    notes: str = ""


class TradePlanStatusUpdate(BaseModel):
    """Move a trade plan through its lifecycle.

    ``outcome_r`` is required when closing (the realised result in R,
    e.g. +1.5 or -1.0) and must be absent otherwise.
    """

    status: TradePlanStatus
    outcome_r: float | None = None


class TradePlanStatusEntry(BaseModel):
    status: TradePlanStatus
    at: str


class TradePlan(BaseModel):
    """A stored, executable trade plan."""

    id: str
    created_at: str
    updated_at: str
    analysis_id: str | None = None
    strategy_id: str
    strategy_name: str
    direction: str
    instrument: str
    timeframe: str
    entry: float
    stop_loss: float
    take_profit: float
    take_profit_2: float | None = None
    invalidation: float
    account_balance: float
    risk_percent: float
    pip_size: float
    pip_value_per_lot: float
    risk_pips: float
    reward_pips: float
    risk_reward_ratio: float
    risk_amount: float
    position_size_lots: float
    reward_pips_2: float | None = None
    risk_reward_ratio_2: float | None = None
    management: ManagementRules
    status: TradePlanStatus = TradePlanStatus.PLANNED
    outcome_r: float | None = None
    closed_at: str | None = None
    status_history: list[TradePlanStatusEntry] = Field(default_factory=list)
    notes: str = ""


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

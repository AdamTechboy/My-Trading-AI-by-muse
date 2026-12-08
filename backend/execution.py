"""Execution gate (Phase 7): the only path from a trade plan to an order.

Nothing in this product places an order except through here, and
the gate enforces, in order:

1. **Idempotency** — a trade plan that already has a non-cancelled
   order linked returns that order. A closed plan cannot be executed
   twice, and a plan cannot be executed twice at all.
2. **Re-validation** — the plan's levels are re-run through
   ``risk_engine.calculate_trade`` under the enforcing strategy
   plan's minimum RR and maximum account risk. A veto means no
   order, and the veto is returned. The numbers (position size in
   lots, risk amount) come from that calculation, never from the
   request.
3. **Routing** — ``broker="paper"`` goes to the PaperBroker (the
   safe default). ``broker="live"`` goes to the OANDA adapter only
   when credentials are configured AND live trading is explicitly
   enabled AND the order carries an explicit live-trading
   confirmation. Missing credentials is a 503; live not enabled is
   a 403. A refused live order is never silently downgraded to
   paper — the caller gets the error.

This module does no HTTP and touches no FastAPI state: it takes the
stores as arguments so tests can pass temp stores. It never
activates or closes a trade plan itself — the API layer owns the
plan lifecycle (activate on a filled order, close on a position
close). It never computes a risk figure — all arithmetic lives in
``risk_engine.py``.
"""

from __future__ import annotations

from broker import (
    BROKER_NOT_CONFIGURED_MESSAGE,
    LIVE_TRADING_NOT_ENABLED_MESSAGE,
    BrokerNotConfiguredError,
    LiveTradingNotEnabledError,
    OandaBroker,
    PaperBroker,
    get_oanda_broker,
    live_trading_enabled,
)
from models import TradePlan
from risk_engine import calculate_trade


class ExecutionError(Exception):
    """An order the gate refused, with the HTTP status to return."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _veto_detail(vetoes: list[str]) -> str:
    return (
        "The setup fails the plan's rules and no order was placed: "
        + "; ".join(vetoes)
    )


def place_order_from_levels(
    *,
    direction: str,
    instrument: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    take_profit_2: float | None = None,
    account_balance: float,
    risk_percent: float,
    pip_size: float,
    pip_value_per_lot: float,
    strategy,  # a TradingPlan: minimum_rr + max_account_risk_percent
    strategy_name: str | None = None,
    trade_plan_id: str | None = None,
    broker_store=None,
    broker: str = "paper",
    entry_type: str = "market",
    live_trading_confirmed: bool = False,
    current_price: float | None = None,
) -> dict:
    """Validate levels through the risk engine, then place the order.

    Returns ``{"order": <order dict>, "created": True,
    "broker": "paper" | "live", "vetoes": []}``. Raises
    :class:`ExecutionError` (with ``status_code``) when the levels
    are vetoed (422), the broker choice is unknown (422), live
    credentials are missing (503), or live trading is not enabled
    (403).
    """
    if broker not in ("paper", "live"):
        raise ExecutionError(
            422, f"unknown broker: {broker!r} (expected paper or live)"
        )
    result = calculate_trade(
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        account_balance=account_balance,
        risk_percent=risk_percent,
        min_rr=strategy.minimum_rr,
        max_risk_percent=strategy.max_account_risk_percent,
        pip_size=pip_size,
        pip_value_per_lot=pip_value_per_lot,
    )
    if not result.approved:
        raise ExecutionError(422, _veto_detail(list(result.vetoes)))

    order_kwargs = dict(
        direction=result.direction,
        instrument=instrument,
        units_lots=result.position_size_lots,
        entry_type=entry_type,
        entry_price=result.entry,
        stop_loss=result.stop_loss,
        take_profit=result.take_profit,
        take_profit_2=take_profit_2,
        trade_plan_id=trade_plan_id,
        strategy_name=strategy_name or strategy.name,
        risk_amount=result.risk_amount,
        risk_reward_ratio=result.risk_reward_ratio,
        current_price=current_price,
    )
    if broker == "paper":
        if broker_store is None:
            raise ExecutionError(500, "paper broker store is not available")
        order = PaperBroker(broker_store).place_order(**order_kwargs)
        return {
            "order": order,
            "created": True,
            "broker": "paper",
            "vetoes": [],
        }

    # Live: credentials first, then the live gate — both checked
    # before any HTTP call, so a refused live order never touches
    # the broker and is never downgraded to paper.
    try:
        oanda = get_oanda_broker()
    except BrokerNotConfiguredError as exc:
        raise ExecutionError(503, str(exc)) from exc
    oanda.live_trading_enabled = live_trading_enabled()
    try:
        order = oanda.place_order(
            **order_kwargs, live_trading_confirmed=live_trading_confirmed
        )
    except LiveTradingNotEnabledError as exc:
        raise ExecutionError(403, str(exc)) from exc
    return {"order": order, "created": True, "broker": "live", "vetoes": []}


def place_order_from_plan(
    plan_id: str,
    *,
    trade_plan_store,
    strategy_store,
    broker_store=None,
    broker: str = "paper",
    entry_type: str = "market",
    live_trading_confirmed: bool = False,
    current_price: float | None = None,
) -> dict:
    """Place an order from an approved trade plan, through the gate.

    Loads the plan, returns the existing order when one is already
    linked (idempotency — a plan is never executed twice), refuses
    a closed plan, re-validates the plan's levels through the risk
    engine under the enforcing strategy's rules, and routes to the
    paper broker or the OANDA adapter. Returns the same shape as
    :func:`place_order_from_levels`, with ``"created": False`` when
    the existing order was returned.
    """
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise ExecutionError(404, "trade plan not found")
    try:
        plan = TradePlan(**raw)
    except Exception as exc:
        raise ExecutionError(
            500, f"stored trade plan is corrupt: {exc}"
        ) from exc

    # Idempotency first: an existing non-cancelled order is returned,
    # never duplicated — even if the plan has since closed.
    if broker_store is not None:
        existing = broker_store.find_order_for_trade_plan(plan_id)
        if existing is not None:
            return {
                "order": existing,
                "created": False,
                "broker": existing.get("broker", "paper"),
                "vetoes": [],
            }

    if plan.status.value == "closed":
        raise ExecutionError(
            409,
            "trade plan is closed — it cannot be executed again",
        )

    strategy = strategy_store.get(plan.strategy_id)
    if strategy is None:
        raise ExecutionError(404, "strategy plan not found")

    return place_order_from_levels(
        direction=plan.direction,
        instrument=plan.instrument,
        entry=plan.entry,
        stop_loss=plan.stop_loss,
        take_profit=plan.take_profit,
        take_profit_2=plan.take_profit_2,
        account_balance=plan.account_balance,
        risk_percent=plan.risk_percent,
        pip_size=plan.pip_size,
        pip_value_per_lot=plan.pip_value_per_lot,
        strategy=strategy,
        strategy_name=plan.strategy_name,
        trade_plan_id=plan.id,
        broker_store=broker_store,
        broker=broker,
        entry_type=entry_type,
        live_trading_confirmed=live_trading_confirmed,
        current_price=current_price,
    )


__all__ = [
    "BROKER_NOT_CONFIGURED_MESSAGE",
    "LIVE_TRADING_NOT_ENABLED_MESSAGE",
    "ExecutionError",
    "OandaBroker",
    "PaperBroker",
    "place_order_from_levels",
    "place_order_from_plan",
]

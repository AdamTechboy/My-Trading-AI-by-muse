"""Trade plans (Phase 3): management rules and status lifecycle.

A trade plan is an approved setup packaged as an executable plan —
the thing the Phase 4 monitoring loop will later act on. This module
holds the two pieces of trade-plan logic that are not HTTP:

1. :func:`derive_management_rules` — turns engine numbers into the
   management rules for a trade. Every trigger price is derived
   from the deterministic risk engine's output (risk pips, entry,
   TP1); nothing here invents a price.
2. :func:`apply_status_transition` — the lifecycle
   planned -> active -> managed -> closed, with the closing outcome
   recorded in R.

No risk number is computed here. All arithmetic lives in
``risk_engine.py``; this module only rearranges its outputs into
rules and validates state transitions.
"""

from __future__ import annotations

from datetime import datetime, timezone

from models import (
    ManagementRules,
    TradePlan,
    TradePlanStatus,
    TradePlanStatusEntry,
)
from risk_engine import RiskResult


def _price_decimals(pip_size: float) -> int:
    """Decimal places to quote a trigger price at.

    Prices are quoted one decimal finer than the pip size (5dp for
    0.0001 forex pairs, 3dp for 0.01 JPY pairs).
    """
    if pip_size >= 0.01:
        return 3
    return 5


def derive_management_rules(
    result: RiskResult,
    pip_size: float,
    partial_percent: float,
    invalidation: float,
) -> ManagementRules:
    """Derive the management rules for a trade from engine numbers.

    * **Breakeven trigger** — entry +/- 1R: one risk distance in the
      trade's favour. When price reaches it, the stop loss moves to
      entry (breakeven).
    * **Partial** — ``partial_percent`` of the position closed at TP1.
    * **Trailing** — starts once TP1 is hit: move the stop loss to
      entry +/- 1R to lock in +1R on the remainder, then trail it
      behind the latest structure. It is never moved further from
      entry.
    * **Exit** — a close beyond the invalidation level ends the
      setup's premise; exit.
    """
    decimals = _price_decimals(pip_size)
    sign = 1 if result.direction == "BUY" else -1
    breakeven_trigger = round(
        result.entry + sign * result.risk_pips * pip_size, decimals
    )
    trailing_lock = breakeven_trigger  # the price the SL moves to after TP1
    return ManagementRules(
        breakeven_trigger=breakeven_trigger,
        partial_target=result.take_profit,
        partial_percent=partial_percent,
        trailing_trigger=result.take_profit,
        trailing_rule=(
            f"After TP1 ({result.take_profit}), move the stop loss to "
            f"{trailing_lock} to lock in +1R on the remaining position, "
            "then trail it behind the latest structure in the trade's "
            "favour. Never move the stop loss further from entry."
        ),
        exit_rule=(
            f"Exit if price closes beyond the invalidation level "
            f"({invalidation}) — the setup premise is gone."
        ),
    )


# ----------------------------------------------------------------------
# Status lifecycle
# ----------------------------------------------------------------------

_ALLOWED_TRANSITIONS: dict[TradePlanStatus, set[TradePlanStatus]] = {
    # A planned trade can be entered. (A plan that never happens is
    # deleted, not closed — closing records a realised outcome.)
    TradePlanStatus.PLANNED: {TradePlanStatus.ACTIVE},
    # An open trade can move into management, or be exited directly
    # (stop loss hit, or an exit instruction before any management).
    TradePlanStatus.ACTIVE: {TradePlanStatus.MANAGED, TradePlanStatus.CLOSED},
    # A managed trade can only be exited.
    TradePlanStatus.MANAGED: {TradePlanStatus.CLOSED},
    # Closed is terminal.
    TradePlanStatus.CLOSED: set(),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def apply_status_transition(
    plan: TradePlan, new_status: TradePlanStatus, outcome_r: float | None
) -> TradePlan:
    """Move a trade plan to a new status, enforcing the lifecycle.

    planned -> active -> managed -> closed (active may also close
    directly). Closing requires ``outcome_r`` (the realised result in
    R, e.g. +1.5 or -1.0); any other transition must not carry one. An
    invalid transition raises :class:`ValueError` with a reason —
    the caller maps it to HTTP 409.

    Returns a new TradePlan with the updated status, timestamps and
    status history; the input plan is not mutated.
    """
    if new_status not in _ALLOWED_TRANSITIONS[plan.status]:
        raise ValueError(
            f"cannot move a {plan.status.value} trade plan to "
            f"{new_status.value}"
        )
    if new_status is TradePlanStatus.CLOSED and outcome_r is None:
        raise ValueError(
            "closing a trade plan requires outcome_r — the realised "
            "result in R (e.g. +1.5 or -1.0)"
        )
    if new_status is not TradePlanStatus.CLOSED and outcome_r is not None:
        raise ValueError(
            "outcome_r is only recorded when closing a trade plan"
        )

    now = _now_iso()
    updated = plan.model_copy(deep=True)
    updated.status = new_status
    updated.updated_at = now
    updated.status_history = [
        *plan.status_history,
        TradePlanStatusEntry(status=new_status, at=now),
    ]
    if new_status is TradePlanStatus.CLOSED:
        updated.outcome_r = outcome_r
        updated.closed_at = now
    return updated


def build_trade_plan(
    *,
    analysis_id: str | None,
    strategy_id: str,
    strategy_name: str,
    direction: str,
    instrument: str,
    timeframe: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    take_profit_2: float | None,
    take_profit_2_result: RiskResult | None,
    invalidation: float,
    account_balance: float,
    risk_percent: float,
    pip_size: float,
    pip_value_per_lot: float,
    result: RiskResult,
    partial_percent: float,
    notes: str,
) -> TradePlan:
    """Package an engine-approved setup as an executable trade plan.

    ``result`` is the engine's calculation for TP1 (the primary
    target); ``take_profit_2_result`` is the same calculation with
    TP2 as the target, when a second target was given. Both must
    already be approved — this factory never validates, it only
    assembles. The caller is responsible for rejecting vetoed setups
    before calling it.
    """
    import uuid

    now = _now_iso()
    management = derive_management_rules(
        result, pip_size, partial_percent, invalidation
    )
    return TradePlan(
        id=uuid.uuid4().hex[:12],
        created_at=now,
        updated_at=now,
        analysis_id=analysis_id,
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        direction=result.direction,
        instrument=instrument,
        timeframe=timeframe,
        entry=result.entry,
        stop_loss=result.stop_loss,
        take_profit=result.take_profit,
        take_profit_2=take_profit_2,
        invalidation=invalidation,
        account_balance=account_balance,
        risk_percent=risk_percent,
        pip_size=pip_size,
        pip_value_per_lot=pip_value_per_lot,
        risk_pips=result.risk_pips,
        reward_pips=result.reward_pips,
        risk_reward_ratio=result.risk_reward_ratio,
        risk_amount=result.risk_amount,
        position_size_lots=result.position_size_lots,
        reward_pips_2=(
            take_profit_2_result.reward_pips
            if take_profit_2_result is not None
            else None
        ),
        risk_reward_ratio_2=(
            take_profit_2_result.risk_reward_ratio
            if take_profit_2_result is not None
            else None
        ),
        management=management,
        status=TradePlanStatus.PLANNED,
        status_history=[
            TradePlanStatusEntry(status=TradePlanStatus.PLANNED, at=now)
        ],
        notes=notes,
    )

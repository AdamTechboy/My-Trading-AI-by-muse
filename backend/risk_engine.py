"""Deterministic risk engine.

The ONLY place risk numbers are computed. Pure arithmetic — no model
calls, no guessing, no hardcoded marketing figures.

Every function is deterministic: same inputs, same outputs. The AI
interprets charts and proposes levels; this module validates the levels
and computes the numbers. If a setup fails a rule, the result carries
vetoes with reasons and ``approved`` is False — callers must never
present a vetoed setup as a valid trade (the numbers are still present
in the result for diagnosis, but a vetoed setup is not a trade).

Conventions
-----------
- Prices are floats (e.g. EUR/USD 1.08500).
- ``pip_size`` is the value of one pip for the instrument
  (0.0001 for most forex pairs, 0.01 for JPY pairs).
- ``pip_value_per_lot`` is the account-currency value of one pip for
  one standard lot (default $10.00 for EUR/USD-style pairs).
  It must be supplied correctly per instrument — never assumed for
  instruments where it differs.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RiskResult:
    """Outcome of a validated risk calculation."""

    direction: str  # "BUY" or "SELL"
    entry: float
    stop_loss: float
    take_profit: float
    risk_pips: float
    reward_pips: float
    risk_reward_ratio: float
    risk_amount: float
    position_size_lots: float
    vetoes: list[str] = field(default_factory=list)

    @property
    def approved(self) -> bool:
        return not self.vetoes


def pips_between(price_a: float, price_b: float, pip_size: float = 0.0001) -> float:
    """Distance between two prices, in pips. Always positive."""
    if pip_size <= 0:
        raise ValueError("pip_size must be positive")
    return round(abs(price_a - price_b) / pip_size, 2)


def risk_reward_ratio(risk_pips: float, reward_pips: float) -> float:
    """Reward divided by risk, e.g. 40 pips reward / 20 pips risk = 2.0 (1:2)."""
    if risk_pips <= 0:
        raise ValueError("risk_pips must be positive")
    return round(reward_pips / risk_pips, 2)


def risk_amount(account_balance: float, risk_percent: float) -> float:
    """Account currency at risk. $10,000 at 1% = $100."""
    if account_balance <= 0:
        raise ValueError("account_balance must be positive")
    if not 0 < risk_percent <= 100:
        raise ValueError("risk_percent must be between 0 and 100")
    return round(account_balance * (risk_percent / 100.0), 2)


def position_size_lots(
    risk_amount_value: float,
    risk_pips: float,
    pip_value_per_lot: float = 10.0,
) -> float:
    """Lots such that (risk pips x pip value x lots) == risk amount.

    $100 risk / (20 pips x $10/pip/lot) = 0.50 lots.
    """
    if risk_pips <= 0:
        raise ValueError("risk_pips must be positive")
    if pip_value_per_lot <= 0:
        raise ValueError("pip_value_per_lot must be positive")
    return round(risk_amount_value / (risk_pips * pip_value_per_lot), 2)


def validate_levels(
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
) -> list[str]:
    """Check level geometry for the trade direction.

    BUY:  stop loss below entry, take profit above entry.
    SELL: stop loss above entry, take profit below entry.
    """
    vetoes: list[str] = []
    direction = direction.upper()
    if direction not in ("BUY", "SELL"):
        return [f"unknown direction: {direction!r} (expected BUY or SELL)"]
    if direction == "BUY":
        if stop_loss >= entry:
            vetoes.append("stop loss must be below entry for a BUY")
        if take_profit <= entry:
            vetoes.append("take profit must be above entry for a BUY")
    else:
        if stop_loss <= entry:
            vetoes.append("stop loss must be above entry for a SELL")
        if take_profit >= entry:
            vetoes.append("take profit must be below entry for a SELL")
    return vetoes


def calculate_trade(
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    account_balance: float,
    risk_percent: float,
    min_rr: float = 2.0,
    max_risk_percent: float | None = None,
    pip_size: float = 0.0001,
    pip_value_per_lot: float = 10.0,
) -> RiskResult:
    """Validate levels and compute every risk number for a proposed setup.

    Returns a RiskResult. If ``vetoes`` is non-empty the setup is
    rejected — the caller must not present it as a valid trade.
    """
    direction = direction.upper()
    vetoes = validate_levels(direction, entry, stop_loss, take_profit)

    risk_pips = pips_between(entry, stop_loss, pip_size)
    reward_pips = pips_between(entry, take_profit, pip_size)
    rr = risk_reward_ratio(risk_pips, reward_pips) if risk_pips > 0 else 0.0

    if risk_pips <= 0:
        # Zero risk distance: entry == stop loss, or a sub-pip gap
        # that rounds to 0.00 pips. There is nothing to size, so
        # veto instead of raising in position_size_lots — every
        # caller (risk calc, analysis, trade plans, monitoring,
        # execution gate) relies on the veto to refuse the setup
        # cleanly instead of answering HTTP 500.
        if entry == stop_loss:
            vetoes.append(
                "stop loss is at the entry price — "
                "there is no risk distance"
            )
        else:
            vetoes.append(
                "stop loss is too close to the entry price to "
                f"measure a risk distance ({risk_pips:.2f} pips)"
            )

    if rr < min_rr:
        vetoes.append(
            f"risk-to-reward {rr:.2f} is below the plan minimum {min_rr:.2f}"
        )
    if max_risk_percent is not None and risk_percent > max_risk_percent:
        vetoes.append(
            f"risk {risk_percent}% exceeds the plan maximum {max_risk_percent}%"
        )

    amount = risk_amount(account_balance, risk_percent)
    lots = (
        position_size_lots(amount, risk_pips, pip_value_per_lot)
        if risk_pips > 0
        else 0.0
    )

    return RiskResult(
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        risk_pips=risk_pips,
        reward_pips=reward_pips,
        risk_reward_ratio=rr,
        risk_amount=amount,
        position_size_lots=lots,
        vetoes=vetoes,
    )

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
  (0.0001 for most forex pairs, 0.01 for JPY pairs, 0.1 for XAU/USD,
  1 for indices). It is derived from the symbol by
  ``pip_size_for_symbol`` — callers never guess it.
- ``pip_value_per_lot`` is the account-currency value of one pip for
  one standard lot. It is derived from the symbol, the current price
  and (for crosses) the quote-to-account rate by
  ``pip_value_per_lot_for``. When it cannot be determined honestly —
  a cross without a rate, an index without an MT5 tick value — the
  derivation returns ``None`` and the result carries
  ``rate_needed=True`` instead of a guessed value.
- Lot sizes are rounded DOWN to the nearest 0.01 lots (see
  ``position_size_lots``): sizing must never exceed the intended risk.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

# Standard contract sizes (units per 1.0 lot).
FOREX_CONTRACT_SIZE = 100_000.0
XAU_CONTRACT_SIZE = 100.0  # 100 troy ounces per lot
XAG_CONTRACT_SIZE = 5_000.0  # 5,000 troy ounces per lot

# Indices have a pip size of 1 point but no standard contract size —
# the pip value depends on the broker, so it must come from the MT5
# tick value (see pip_value_per_lot_for). Symbols are matched after
# normalize_symbol(); MT5 suffixes such as ".pro" are stripped.
INDEX_SYMBOLS = frozenset(
    {
        "US30",
        "US500",
        "SPX500",
        "NAS100",
        "USTEC",
        "UK100",
        "GER40",
        "DE40",
        "FRA40",
        "JP225",
        "AUS200",
        "EU50",
        "HK50",
        "US2000",
        "SPX",
        "NDX",
        "DJI",
    }
)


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
    pip_size: float = 0.0001
    pip_value_per_lot: float | None = None
    rate_needed: bool = False
    rate_needed_reason: str | None = None
    vetoes: list[str] = field(default_factory=list)

    @property
    def approved(self) -> bool:
        return not self.vetoes


def pips_between(price_a: float, price_b: float, pip_size: float = 0.0001) -> float:
    """Distance between two prices, in pips. Always positive."""
    if pip_size <= 0:
        raise ValueError("pip_size must be positive")
    return round(abs(price_a - price_b) / pip_size, 2)


def normalize_symbol(symbol: str) -> str:
    """Uppercase, strip separators and any broker suffix (``US30.pro``).

    ``EUR/USD`` -> ``EURUSD``; ``eurusd`` -> ``EURUSD``.
    """
    cleaned = "".join(str(symbol).upper().split()).replace("/", "")
    return cleaned.split(".")[0]


def pip_size_for_symbol(symbol: str) -> float:
    """Pip size for an instrument, from its symbol alone.

    Most forex pairs 0.0001; JPY pairs 0.01; XAU/USD 0.1; indices 1.
    Unknown symbols fall back to 0.0001 (the forex default) — the pip
    size is a price-grid fact, not a value judgement.
    """
    s = normalize_symbol(symbol)
    if s in INDEX_SYMBOLS:
        return 1.0
    if s.startswith("XAU"):
        return 0.1
    if s.startswith("XAG"):
        return 0.01
    if s.endswith("JPY"):
        return 0.01
    return 0.0001


def _split_forex_symbol(normalized: str) -> tuple[str, str] | None:
    """Split a 6-letter symbol into (base, quote); None if not forex-like."""
    if len(normalized) == 6 and normalized.isalpha():
        return normalized[:3], normalized[3:]
    return None


def pip_value_per_lot_for(
    symbol: str,
    price: float | None = None,
    quote_rate: float | None = None,
    tick_value: float | None = None,
    tick_size: float | None = None,
    account_currency: str = "USD",
) -> float | None:
    """Account-currency value of one pip for one lot — or None.

    Returns ``None`` (never a guessed value) when the pip value cannot
    be determined honestly:

    - A cross (neither currency is the account currency) without
      ``quote_rate`` — the price of one unit of the quote currency in
      account currency.
    - An index without the MT5 tick value (indices have no standard
      contract size).
    - A symbol that cannot be parsed as a forex pair, metal or index.

    Derivation (account currency USD, contract 100,000 units per lot):

    - Quote is USD (EUR/USD, XAU/USD): ``pip_size x contract``.
    - Base is USD (USD/JPY, USD/CHF): ``pip_size x contract / price``
      — the USDxxx divide-by-price rule. ``price`` is the pair's own
      current price.
    - Cross (EUR/GBP, EUR/JPY): ``pip_size x contract x quote_rate``.
    - MT5 tick value (any instrument, when both ``tick_value`` and
      ``tick_size`` are given): ``tick_value x pip_size / tick_size``.
      The tick path wins over the symbol derivation because it is the
      broker's own figure.
    """
    if tick_value is not None and tick_size is not None:
        if tick_value <= 0:
            raise ValueError("tick_value must be positive")
        if tick_size <= 0:
            raise ValueError("tick_size must be positive")
        return tick_value * pip_size_for_symbol(symbol) / tick_size

    s = normalize_symbol(symbol)
    if s in INDEX_SYMBOLS:
        return None

    parts = _split_forex_symbol(s)
    if parts is None:
        return None
    base, quote = parts
    if base in ("XAU", "XAG"):
        contract = XAU_CONTRACT_SIZE if base == "XAU" else XAG_CONTRACT_SIZE
    else:
        contract = FOREX_CONTRACT_SIZE
    pip_size = pip_size_for_symbol(symbol)

    if quote == account_currency:
        return pip_size * contract
    if base == account_currency:
        if price is None:
            return None
        if price <= 0:
            raise ValueError("price must be positive")
        return pip_size * contract / price
    if quote_rate is None:
        return None
    if quote_rate <= 0:
        raise ValueError("quote_rate must be positive")
    return pip_size * contract * quote_rate


def rate_needed_reason_for(
    symbol: str,
    price: float | None = None,
    quote_rate: float | None = None,
    tick_value: float | None = None,
    tick_size: float | None = None,
) -> str:
    """Human-readable reason why the pip value could not be derived."""
    s = normalize_symbol(symbol)
    if s in INDEX_SYMBOLS:
        return (
            f"{symbol} is an index with no standard contract size — "
            "supply the MT5 tick value and tick size to size this trade"
        )
    parts = _split_forex_symbol(s)
    if parts is None:
        return (
            f"could not determine the pip value for {symbol!r} — supply "
            "pip_value_per_lot, or the MT5 tick value and tick size"
        )
    base, quote = parts
    if base == "USD" and price is None:
        return (
            f"{symbol} needs the current price to size it "
            "(pip value = pip size x 100,000 / price)"
        )
    if quote != "USD" and base != "USD" and quote_rate is None:
        return (
            f"{symbol} is a cross — supply the {quote}->USD rate "
            "(quote_rate) or the MT5 tick value and tick size"
        )
    return (
        "could not determine the pip value — supply pip_value_per_lot "
        "or the MT5 tick value and tick size"
    )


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

    The result is rounded DOWN to the nearest 0.01 lots, never up:
    sizing must never exceed the intended risk. The 1e-9 epsilon only
    repairs binary float error — e.g. 0.29 lots computed as
    28.999999999999996 after scaling by 100 — and is far smaller than
    0.01 lots, so it can never round a genuinely smaller size up.
    """
    if risk_pips <= 0:
        raise ValueError("risk_pips must be positive")
    if pip_value_per_lot <= 0:
        raise ValueError("pip_value_per_lot must be positive")
    raw = risk_amount_value / (risk_pips * pip_value_per_lot)
    return math.floor(raw * 100 + 1e-9) / 100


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
    pip_size: float | None = None,
    pip_value_per_lot: float | None = None,
    symbol: str | None = None,
    price: float | None = None,
    quote_rate: float | None = None,
    tick_value: float | None = None,
    tick_size: float | None = None,
) -> RiskResult:
    """Validate levels and compute every risk number for a proposed setup.

    Returns a RiskResult. If ``vetoes`` is non-empty the setup is
    rejected — the caller must not present it as a valid trade.

    Pip size / pip value resolution, in order:

    1. Explicit ``pip_size`` / ``pip_value_per_lot`` win when given
       (the manual path used by the other callers).
    2. Otherwise, when ``symbol`` is given, both are derived from the
       instrument (see ``pip_size_for_symbol`` and
       ``pip_value_per_lot_for``). ``price`` is the pair's current
       price (needed for USDxxx pairs); ``quote_rate`` is the price
       of one unit of the quote currency in account currency (needed
       for crosses); ``tick_value`` + ``tick_size`` are the broker's
       MT5 figures (needed for indices).
    3. Otherwise the historical defaults 0.0001 / $10.00 apply.

    When the symbol is given but the pip value cannot be derived
    honestly, the result carries ``rate_needed=True`` with a reason
    and ``position_size_lots`` 0.0 — the levels, R:R and risk amount
    are still computed, but no lot size is guessed. ``rate_needed``
    is not a veto: the setup may be valid, only the sizing is
    unknown.
    """
    direction = direction.upper()
    vetoes = validate_levels(direction, entry, stop_loss, take_profit)

    for name, value in (
        ("price", price),
        ("quote_rate", quote_rate),
        ("tick_value", tick_value),
        ("tick_size", tick_size),
    ):
        if value is not None and value <= 0:
            raise ValueError(f"{name} must be positive")
    if pip_size is not None and pip_size <= 0:
        raise ValueError("pip_size must be positive")
    if pip_value_per_lot is not None and pip_value_per_lot <= 0:
        raise ValueError("pip_value_per_lot must be positive")

    resolved_pip_size = (
        pip_size
        if pip_size is not None
        else (pip_size_for_symbol(symbol) if symbol else 0.0001)
    )
    resolved_pip_value = pip_value_per_lot
    rate_needed = False
    rate_needed_reason = None
    if resolved_pip_value is None:
        if symbol:
            resolved_pip_value = pip_value_per_lot_for(
                symbol,
                price=price,
                quote_rate=quote_rate,
                tick_value=tick_value,
                tick_size=tick_size,
            )
            if resolved_pip_value is None:
                rate_needed = True
                rate_needed_reason = rate_needed_reason_for(
                    symbol,
                    price=price,
                    quote_rate=quote_rate,
                    tick_value=tick_value,
                    tick_size=tick_size,
                )
        else:
            resolved_pip_value = 10.0

    risk_pips = pips_between(entry, stop_loss, resolved_pip_size)
    reward_pips = pips_between(entry, take_profit, resolved_pip_size)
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
        position_size_lots(amount, risk_pips, resolved_pip_value)
        if risk_pips > 0 and resolved_pip_value is not None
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
        pip_size=resolved_pip_size,
        pip_value_per_lot=resolved_pip_value,
        rate_needed=rate_needed,
        rate_needed_reason=rate_needed_reason,
        vetoes=vetoes,
    )

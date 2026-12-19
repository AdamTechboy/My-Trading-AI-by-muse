"""Trailing stop (Step 6): ONE deterministic rule, three callers.

The live monitor (``monitoring.py``), the backtest
(``backtest.py``) and scorecard resolution (``scorecard.py``) all
call :func:`trailed_stop` so they can never tell three different
stories about where the stop sits after TP1.

The rule, exactly:

1. Before TP1 the stop is the plan stop (the existing +1R
   breakeven rule in monitor/backtest is unchanged).
2. At TP1 the 50% partial is taken and the stop moves to
   **breakeven = entry exactly**. Spread/fees are NOT added:
   the monitor does not know the trader's actual fill costs, the
   partial already banked profit, and scorecard candles are
   mid-price — inventing a cost offset would make the three
   callers disagree. Documented, deliberate.
3. From the bar/tick AFTER TP1, the stop trails behind the most
   recent **confirmed lower-timeframe swing** — a swing low for
   a BUY, a swing high for a SELL — detected by the existing
   structure engine (``structure._confirmed_swings``, 2-bar
   lookback each side; a swing is only confirmed once the two
   bars after it have closed, so there is no lookahead and no
   second swing definition).
4. The trailed stop sits ``TRAILING_BUFFER_PIPS`` beyond the
   swing (below a swing low for BUY, above a swing high for
   SELL) — the same 2-pip buffer the backtest already puts
   beyond invalidation, so a wick that merely retests the swing
   does not stop the remainder out.
5. The stop only ever moves in the trade's favour. A candidate
   that would loosen it, or that sits on the wrong side of the
   latest close (it would exit immediately), is ignored.
6. No candles, or no confirmed swing yet: ``None`` — the caller
   keeps the last stop and says so. A swing is never fabricated.

MOVE_SL is an instruction to the human with an exact price.
Nothing here places, modifies or cancels an order (Decision D2).
"""

from __future__ import annotations

from dataclasses import dataclass

from feed import Candle
from structure import _confirmed_swings

# Pips beyond the swing the trailed stop sits. Named constant,
# same value as backtest.SL_BUFFER_PIPS (beyond invalidation).
TRAILING_BUFFER_PIPS = 2.0


@dataclass(frozen=True)
class TrailedStop:
    """A proposed new stop from the trailing rule."""

    stop: float
    swing_price: float
    swing_bar: int  # index into the candle series passed in


def trailed_stop(
    *,
    direction: str,
    current_stop: float,
    candles: list[Candle],
    pip_size: float,
    buffer_pips: float = TRAILING_BUFFER_PIPS,
) -> TrailedStop | None:
    """Next trailed stop from closed ``candles`` (oldest first).

    Returns ``None`` when there are no candles, no confirmed
    swing on the trade's side, or the candidate would not
    improve on ``current_stop``. Callers must only call this
    after the TP1 partial (stop already at breakeven or better);
    the improvement check enforces favour-only movement anyway.
    """
    if direction not in ("BUY", "SELL") or not candles or pip_size <= 0:
        return None
    highs, lows = _confirmed_swings(candles, len(candles) - 1)
    swings = lows if direction == "BUY" else highs
    if not swings:
        return None
    swing_bar, swing_price = swings[-1]
    buffer = buffer_pips * pip_size
    latest_close = candles[-1].close
    if direction == "BUY":
        candidate = swing_price - buffer
        # Favour-only, and never at/above the latest close (that
        # would be an immediate exit, not a trail).
        if candidate <= current_stop or candidate >= latest_close:
            return None
    else:
        candidate = swing_price + buffer
        if candidate >= current_stop or candidate <= latest_close:
            return None
    return TrailedStop(
        stop=round(candidate, 10),
        swing_price=swing_price,
        swing_bar=swing_bar,
    )


def format_price(value: float, instrument: str | None) -> str:
    """Price with the frontend formatter's precision.

    Mirrors ``frontend/lib/price-format.ts``: FX 5dp, JPY pairs
    3dp, metals/indices/crypto 2dp, magnitude fallback for
    unknown instruments, trailing zeros preserved. Backend
    instruction text (MOVE_SL) must match the levels grid the
    trader sees, so the two formatters implement one rule.
    """
    symbol = "".join(
        ch for ch in (instrument or "").upper() if ch.isalnum()
    )
    if symbol.startswith(("XAU", "XAG", "XPT", "XPD")):
        decimals = 2
    elif symbol.startswith(
        ("BTC", "ETH", "LTC", "XRP", "SOL", "ADA", "DOGE", "BNB", "DOT", "LINK")
    ):
        decimals = 5 if abs(value) < 1 else 4 if abs(value) < 10 else 2
    elif any(ch.isdigit() for ch in symbol):
        decimals = 2  # indices: US30, NAS100, GER40, ...
    elif len(symbol) >= 6 and symbol[:6].isalpha():
        decimals = 3 if "JPY" in symbol[:6] else 5
    elif abs(value) < 10:
        decimals = 5
    elif abs(value) < 1000:
        decimals = 3
    else:
        decimals = 2
    return f"{value:.{decimals}f}"

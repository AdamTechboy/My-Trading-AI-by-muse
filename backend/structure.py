"""Structure engine (Feature 8): deterministic market structure from
MT5 candles, sent to the AI as exact data.

The engine reads a candle series (oldest first — the same
:class:`feed.Candle` shape the MT5 bridge returns) and measures
structure with code, never with a model:

* fractal swing highs/lows (confirmed only once the lookback bars
  after them have closed);
* BOS / CHoCH by body close, with no look-ahead;
* liquidity sweeps (a wick beyond a prior swing level that closes
  back inside);
* displacement candles and the order blocks they leave behind;
* fair value gaps, with consequent encroachment (50%);
* equal highs / lows — liquidity pools not yet swept;
* the dealing range, with premium / discount;
* Fibonacci levels anchored to the swing that caused the latest
  BOS / displacement, using the rulebook formulas (wicks).

Causality
---------
Every decision at bar ``i`` uses only candles 0..``i``. A swing is
only confirmed once the lookback bars after it have closed, and no
later bar can rewrite an event that already happened. The test
suite proves it by truncating and appending the series.

Origin
------
The detection core (swings, sweeps, shifts, displacement, FVGs,
order blocks) is the Phase 6 backtest engine, extracted here so
there is exactly one implementation: ``backtest.py`` imports it
and its behaviour is unchanged. What this module adds on top of
the Phase 6 detector:

* **BOS / CHoCH classification.** Phase 6 recorded every close
  beyond a swing level as a "shift" with no trend. The engine
  classifies each first break of a level: with the trend it is a
  BOS (continuation); against the trend it is a CHoCH (the first
  body close against the trend) and the trend flips. The trend is
  driven only by breaks, never re-derived from the swing sequence
  (which would flap after a CHoCH). One event per level — later
  closes beyond the same level are not new breaks.
* **FVG consequent encroachment.** Each FVG carries its 50%
  line (CE). A close past the CE into the gap marks it
  ``ce_breached`` — invalidated as an entry zone, per the
  rulebook — while a close through the far edge removes it
  (filled). List membership is unchanged from Phase 6 (not fully
  filled), so the backtest's ``fair_value_gap`` condition sees
  exactly the same FVGs; only the status is new.
* **Order-block mitigation.** Each OB counts the bars that return
  into its zone (``touches``) and reports ``unmitigated`` until
  the first touch. The zone itself follows the rulebook now: the
  LAST OPPOSITE candle before the displacement (the last down
  candle before a strong move up), not the displacement candle
  itself as Phase 6 recorded it. No test pinned the old zone
  values, and the old definition contradicted the rulebook the
  AI is told — so the shared detector uses the rulebook
  definition. If no opposite candle exists before a displacement,
  the displacement candle itself is the zone (fallback).
* **Liquidity pools, dealing range, Fibonacci anchor.** Computed
  from the final state (see :func:`analyse_structure`).

What the engine does NOT do
----------------------------
* No risk numbers: the risk engine validates any trade the AI
  proposes from this structure. The engine only measures.
* No look-ahead, no guessing: a level the candles do not show is
  absent from the output, never invented.
* No live-market claims: the output names its candle source
  (``candle_origin``) — the caller states whether the candles
  came from the MT5 bridge, the feed, or a simulation.
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field

from feed import Candle
from rulebook import fib_levels_for_anchor

# Swing detection lookback (bars each side of the swing bar).
SWING_LOOKBACK = 2

# Maximum candles one analysis may carry (the detector recomputes
# swings from scratch per bar, so the cost is quadratic in the
# series length — 1000 bars stays well under a second).
MAX_STRUCTURE_CANDLES = 1000


@dataclass
class StructureState:
    """Detected market structure, updated bar by bar, causally."""

    swing_highs: list[tuple[int, float]] = field(default_factory=list)
    swing_lows: list[tuple[int, float]] = field(default_factory=list)
    # Active sweeps: (bar, level, direction) — a sweep of the lows is
    # a bullish setup candidate, a sweep of the highs a bearish one.
    sweeps: list[dict] = field(default_factory=list)
    # Last market structure shift: (bar, direction). Kept exactly
    # as Phase 6 recorded it — EVERY close beyond the most recent
    # swing level appends, so the backtest's
    # ``market_structure_shift`` condition sees the same events.
    shifts: list[dict] = field(default_factory=list)
    # Displacement bars: bar index -> True.
    displacement_bars: set[int] = field(default_factory=set)
    # Bullish FVGs: (gap_low, gap_high, bar) still open (not filled).
    # Each carries "ce" (the 50% consequent-encroachment line) and
    # "status": "open" (never closed past the CE) or "ce_breached"
    # (a close went past the CE into the gap — invalidated as an
    # entry zone, per the rulebook — but not yet fully filled).
    bull_fvgs: list[dict] = field(default_factory=list)
    bear_fvgs: list[dict] = field(default_factory=list)
    # Order-block zones from displacement candles: (low, high, bar).
    # "bar" is the OB candle itself (the last opposite candle
    # before the displacement); "source_bar" is the displacement
    # bar that created it. "touches" counts later bars that returned
    # into the zone; "status" is "unmitigated" until the first touch.
    bull_obs: list[dict] = field(default_factory=list)
    bear_obs: list[dict] = field(default_factory=list)
    # BOS / CHoCH events, first break of a level only:
    # {"kind": "BOS"|"CHoCH", "direction": "BUY"|"SELL",
    #  "level": float, "bar": int, "close": float}.
    structure_events: list[dict] = field(default_factory=list)
    # Trend, driven only by breaks: a CHoCH flips it, a BOS from
    # neutral sets it. "neutral" until the first break.
    trend: str = "neutral"
    # Last broken level per side — the dedup key for BOS/CHoCH.
    last_broken_high: float | None = None
    last_broken_low: float | None = None


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(statistics.median(values))


def _confirmed_swings(
    candles: list[Candle], upto: int
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Swing highs/lows confirmed using only candles 0..upto.

    A swing high at bar j needs j + SWING_LOOKBACK <= upto (the
    lookback bars after it must have closed) and a higher high than
    the lookback bars before it. Bars near the start use however
    many earlier bars exist. (Phase 6, unchanged.)
    """
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    for j in range(0, upto - SWING_LOOKBACK + 1):
        before_h = [candles[k].high for k in range(max(0, j - SWING_LOOKBACK), j)]
        after_h = [candles[k].high for k in range(j + 1, j + SWING_LOOKBACK + 1)]
        before_l = [candles[k].low for k in range(max(0, j - SWING_LOOKBACK), j)]
        after_l = [candles[k].low for k in range(j + 1, j + SWING_LOOKBACK + 1)]
        if before_h and candles[j].high <= max(before_h):
            pass
        elif after_h and candles[j].high < max(after_h):
            pass
        else:
            highs.append((j, candles[j].high))
        if before_l and candles[j].low >= min(before_l):
            pass
        elif after_l and candles[j].low > min(after_l):
            pass
        else:
            lows.append((j, candles[j].low))
    return highs, lows


def _last_opposite_candle(
    candles: list[Candle], upto: int, *, bullish: bool
) -> int | None:
    """Bar of the last opposite candle before ``upto``.

    For a bullish displacement, the last DOWN candle (close <
    open); for a bearish one, the last UP candle. That candle is
    the order block, per the rulebook. ``None`` when no opposite
    candle exists in the series so far.
    """
    for j in range(upto - 1, -1, -1):
        bar = candles[j]
        if bullish and bar.close < bar.open:
            return j
        if not bullish and bar.close > bar.open:
            return j
    return None


def _detect_bar(
    candles: list[Candle], i: int, state: StructureState
) -> None:
    """Update the structure state with bar ``i`` (bars 0..i only)."""
    bar = candles[i]
    highs, lows = _confirmed_swings(candles, i)
    state.swing_highs = highs
    state.swing_lows = lows

    # --- Liquidity sweeps -------------------------------------------
    # A sweep breaks a prior swing level with its wick and closes
    # back inside. The reference level is the most recent confirmed
    # swing low/high with an index strictly before this bar.
    prior_lows = [price for (j, price) in lows if j < i]
    prior_highs = [price for (j, price) in highs if j < i]
    if prior_lows:
        level = prior_lows[-1]
        if bar.low < level and bar.close > level:
            state.sweeps.append(
                {"bar": i, "level": level, "direction": "BUY"}
            )
    if prior_highs:
        level = prior_highs[-1]
        if bar.high > level and bar.close < level:
            state.sweeps.append(
                {"bar": i, "level": level, "direction": "SELL"}
            )
    # A sweep is dead once price closes beyond the swept level in
    # the wrong direction — the liquidity was real, the idea failed.
    state.sweeps = [
        s
        for s in state.sweeps
        if not (
            s["direction"] == "BUY" and bar.close < s["level"]
            or s["direction"] == "SELL" and bar.close > s["level"]
        )
    ]

    # --- Market structure shift + BOS / CHoCH -----------------------
    # A close beyond the most recent confirmed swing level. The
    # "shifts" list keeps the Phase 6 behaviour (every qualifying
    # close appends) so the backtest condition is unchanged; the
    # BOS/CHoCH classification below records only the FIRST break
    # of each level, with the trend.
    if prior_highs and bar.close > prior_highs[-1]:
        state.shifts.append({"bar": i, "direction": "BUY"})
        level = prior_highs[-1]
        if state.last_broken_high != level:
            state.last_broken_high = level
            if state.trend == "bearish":
                state.structure_events.append(
                    {
                        "kind": "CHoCH",
                        "direction": "BUY",
                        "level": level,
                        "bar": i,
                        "close": bar.close,
                    }
                )
                state.trend = "bullish"
            else:
                state.structure_events.append(
                    {
                        "kind": "BOS",
                        "direction": "BUY",
                        "level": level,
                        "bar": i,
                        "close": bar.close,
                    }
                )
                if state.trend == "neutral":
                    state.trend = "bullish"
    if prior_lows and bar.close < prior_lows[-1]:
        state.shifts.append({"bar": i, "direction": "SELL"})
        level = prior_lows[-1]
        if state.last_broken_low != level:
            state.last_broken_low = level
            if state.trend == "bullish":
                state.structure_events.append(
                    {
                        "kind": "CHoCH",
                        "direction": "SELL",
                        "level": level,
                        "bar": i,
                        "close": bar.close,
                    }
                )
                state.trend = "bearish"
            else:
                state.structure_events.append(
                    {
                        "kind": "BOS",
                        "direction": "SELL",
                        "level": level,
                        "bar": i,
                        "close": bar.close,
                    }
                )
                if state.trend == "neutral":
                    state.trend = "bearish"

    # --- Displacement + order blocks ----------------------------------
    # A strong impulsive candle: range at least 1.5x the median range
    # of the previous 10 bars, with a body of at least half the range.
    bar_range = bar.high - bar.low
    prev_ranges = [
        candles[k].high - candles[k].low
        for k in range(max(0, i - 10), i)
    ]
    body = abs(bar.close - bar.open)
    if (
        bar_range > 0
        and prev_ranges
        and bar_range >= 1.5 * _median(prev_ranges)
        and body >= 0.5 * bar_range
    ):
        state.displacement_bars.add(i)
        # The order block is the LAST OPPOSITE candle before the
        # displacement (rulebook), not the displacement candle
        # itself. Fall back to the displacement candle when no
        # opposite candle exists in the series so far.
        bullish = bar.close > bar.open
        ob_bar = _last_opposite_candle(
            candles, i, bullish=bullish
        )
        if ob_bar is None:
            ob_bar = i
        ob = candles[ob_bar]
        zone = {
            "low": ob.low,
            "high": ob.high,
            "bar": ob_bar,
            "source_bar": i,
            "touches": 0,
            "status": "unmitigated",
        }
        if bullish:
            state.bull_obs.append(zone)
        else:
            state.bear_obs.append(zone)

    # --- Order-block mitigation ---------------------------------------
    # A later bar that returns into the zone mitigates it. The
    # displacement bar itself never counts (source_bar < i).
    for ob in state.bull_obs:
        if ob["source_bar"] < i and bar.low <= ob["high"]:
            ob["touches"] += 1
            ob["status"] = "mitigated"
    for ob in state.bear_obs:
        if ob["source_bar"] < i and bar.high >= ob["low"]:
            ob["touches"] += 1
            ob["status"] = "mitigated"

    # --- Fair value gaps ---------------------------------------------
    # A bullish FVG opens when the bar after next gaps above the bar
    # before: low[i] > high[i-2]. It is confirmed at bar i and dies
    # when a close falls through its bottom. The consequent
    # encroachment (CE) is the 50% line: a close past the CE into
    # the gap invalidates the FVG as an entry zone (status
    # "ce_breached") without removing it — it is only removed
    # (filled) on a close through the far edge.
    if i >= 2 and candles[i].low > candles[i - 2].high:
        low = candles[i - 2].high
        high = candles[i].low
        state.bull_fvgs.append(
            {
                "low": low,
                "high": high,
                "ce": round((low + high) / 2, 5),
                "bar": i,
                "status": "open",
            }
        )
    if i >= 2 and candles[i].high < candles[i - 2].low:
        low = candles[i].high
        high = candles[i - 2].low
        state.bear_fvgs.append(
            {
                "low": low,
                "high": high,
                "ce": round((low + high) / 2, 5),
                "bar": i,
                "status": "open",
            }
        )
    for fvg in state.bull_fvgs:
        if bar.close < fvg["ce"]:
            fvg["status"] = "ce_breached"
    for fvg in state.bear_fvgs:
        if bar.close > fvg["ce"]:
            fvg["status"] = "ce_breached"
    state.bull_fvgs = [
        f for f in state.bull_fvgs if bar.close >= f["low"]
    ]
    state.bear_fvgs = [
        f for f in state.bear_fvgs if bar.close <= f["high"]
    ]


# ----------------------------------------------------------------------
# Liquidity pools, dealing range, Fibonacci anchor
# ----------------------------------------------------------------------


def _liquidity_pools(
    state: StructureState,
    candles: list[Candle],
    *,
    tolerance: float = 0.0,
) -> list[dict]:
    """Equal highs / lows as liquidity pools, with their status.

    Two or more confirmed swings at (nearly) the same price form a
    pool. A pool is ``unswept`` until price takes it: ``swept``
    when a later bar wicks beyond the level and closes back
    inside, ``broken`` when the last close is beyond the level
    (the liquidity was taken and the level failed). The scan only
    looks at bars after the pool formed — a pool cannot be swept
    before it exists.
    """
    pools: list[dict] = []
    last_close = candles[-1].close if candles else None
    for kind, swings in (
        ("equal_highs", state.swing_highs),
        ("equal_lows", state.swing_lows),
    ):
        groups: list[dict] = []
        for bar, price in swings:
            placed = False
            for group in groups:
                if abs(price - group["level"]) <= tolerance:
                    group["bars"].append(bar)
                    placed = True
                    break
            if not placed:
                groups.append({"level": price, "bars": [bar]})
        for group in groups:
            if len(group["bars"]) < 2:
                continue
            level = group["level"]
            formed_after = max(group["bars"])
            swept = False
            for bar in candles[formed_after + 1:]:
                if kind == "equal_highs":
                    if bar.high > level and bar.close < level:
                        swept = True
                        break
                else:
                    if bar.low < level and bar.close > level:
                        swept = True
                        break
            if last_close is not None and (
                (kind == "equal_highs" and last_close > level)
                or (kind == "equal_lows" and last_close < level)
            ):
                status = "broken"
            elif swept:
                status = "swept"
            else:
                status = "unswept"
            pools.append(
                {
                    "kind": kind,
                    "level": level,
                    "bars": list(group["bars"]),
                    "count": len(group["bars"]),
                    "status": status,
                }
            )
    return pools


def _dealing_range(
    state: StructureState, current_price: float
) -> dict | None:
    """The dealing range: last swing low to last swing high.

    The 50% line (equilibrium) splits it: the upper half is
    PREMIUM, the lower half DISCOUNT. ``None`` when no range
    exists yet (fewer than one swing each side, or high <= low).
    """
    if not state.swing_highs or not state.swing_lows:
        return None
    high_bar, high = state.swing_highs[-1]
    low_bar, low = state.swing_lows[-1]
    if high <= low:
        return None
    equilibrium = round((high + low) / 2, 5)
    if current_price > equilibrium:
        position = "premium"
    elif current_price < equilibrium:
        position = "discount"
    else:
        position = "equilibrium"
    return {
        "low": low,
        "high": high,
        "low_bar": low_bar,
        "high_bar": high_bar,
        "equilibrium": equilibrium,
        "current_price": current_price,
        "position": position,
    }


def _swing_bias(state: StructureState) -> str:
    """Bias from the swing sequence alone (HH/HL vs LH/LL).

    Bullish when the last two swing highs AND the last two swing
    lows are both rising; bearish when both are falling; neutral
    otherwise (including too few swings to judge). This is the
    slower, lagging reading — the break-driven ``trend`` in the
    state is the leading one.
    """
    if len(state.swing_highs) < 2 or len(state.swing_lows) < 2:
        return "neutral"
    highs_up = state.swing_highs[-1][1] > state.swing_highs[-2][1]
    lows_up = state.swing_lows[-1][1] > state.swing_lows[-2][1]
    highs_down = state.swing_highs[-1][1] < state.swing_highs[-2][1]
    lows_down = state.swing_lows[-1][1] < state.swing_lows[-2][1]
    if highs_up and lows_up:
        return "bullish"
    if highs_down and lows_down:
        return "bearish"
    return "neutral"


def _fib_anchor(
    state: StructureState, candles: list[Candle]
) -> dict | None:
    """The Fibonacci anchor swing: {"from", "to", "note"} or None.

    The anchor comes from the most recent of the latest BOS and
    the latest displacement bar (a BOS on the same bar wins the
    tie — it is the structure break the displacement caused).
    For a bullish BOS breaking swing high H (at bar j), the leg
    runs from the most recent confirmed swing low before j up to
    H. For a bearish BOS, the mirror. Without a BOS, the
    displacement bar's own extreme is the leg's far end and the
    most recent confirmed swing before it is the near end. All
    prices are wick extremes (swing highs/lows are candle
    high/lows), per the rulebook. ``from``/``to`` follow the
    rulebook draw direction: LOW to HIGH for an uptrend, HIGH to
    LOW for a downtrend — ``fib_levels_for_anchor`` reads the
    direction off the anchor itself.
    """
    latest_bos: dict | None = None
    for event in reversed(state.structure_events):
        if event["kind"] == "BOS":
            latest_bos = event
            break
    latest_disp: int | None = (
        max(state.displacement_bars) if state.displacement_bars else None
    )
    anchor: dict | None = None
    if latest_bos is not None and (
        latest_disp is None or latest_bos["bar"] >= latest_disp
    ):
        level = latest_bos["level"]
        if latest_bos["direction"] == "BUY":
            swing_bars = [
                j for (j, price) in state.swing_highs if price == level
            ]
            if swing_bars:
                swing_bar = swing_bars[-1]
                lows_before = [
                    (j, price)
                    for (j, price) in state.swing_lows
                    if j < swing_bar
                ]
                if lows_before:
                    low_bar, low = lows_before[-1]
                    anchor = {
                        "from": low,
                        "to": level,
                        "note": (
                            f"BOS at bar {latest_bos['bar']} breaking "
                            f"swing high {level} (bar {swing_bar}); "
                            f"leg from swing low {low} "
                            f"(bar {low_bar})"
                        ),
                    }
        else:
            swing_bars = [
                j for (j, price) in state.swing_lows if price == level
            ]
            if swing_bars:
                swing_bar = swing_bars[-1]
                highs_before = [
                    (j, price)
                    for (j, price) in state.swing_highs
                    if j < swing_bar
                ]
                if highs_before:
                    high_bar, high = highs_before[-1]
                    anchor = {
                        "from": high,
                        "to": level,
                        "note": (
                            f"BOS at bar {latest_bos['bar']} breaking "
                            f"swing low {level} (bar {swing_bar}); "
                            f"leg from swing high {high} "
                            f"(bar {high_bar})"
                        ),
                    }
    if anchor is None and latest_disp is not None:
        d = latest_disp
        bar = candles[d]
        if bar.close > bar.open:
            lows_before = [
                (j, price)
                for (j, price) in state.swing_lows
                if j < d
            ]
            if lows_before:
                low_bar, low = lows_before[-1]
                anchor = {
                    "from": low,
                    "to": bar.high,
                    "note": (
                        f"displacement at bar {d}; leg from swing "
                        f"low {low} (bar {low_bar}) to "
                        f"displacement high {bar.high}"
                    ),
                }
        else:
            highs_before = [
                (j, price)
                for (j, price) in state.swing_highs
                if j < d
            ]
            if highs_before:
                high_bar, high = highs_before[-1]
                anchor = {
                    "from": high,
                    "to": bar.low,
                    "note": (
                        f"displacement at bar {d}; leg from swing "
                        f"high {high} (bar {high_bar}) to "
                        f"displacement low {bar.low}"
                    ),
                }
    return anchor


# ----------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------


def compute_atr(candles: list[Candle], period: int = 14) -> float | None:
    """Average True Range over the last ``period`` bars (Step 4).

    Deterministic, measured from the candles only — this is the ATR
    the multi-model ensemble uses for its level-agreement tolerance
    (0.25 x ATR), so the tolerance scale comes from market data
    (MT5 bridge or OANDA feed candles), never from a model. True
    range per bar is max(high-low, |high-prev close|,
    |low-prev close|); the ATR is the simple mean of the last
    ``period`` true ranges (fewer when the series is shorter).
    ``None`` when there are no candles to measure.
    """
    if not candles or period < 1:
        return None
    true_ranges: list[float] = []
    for i, bar in enumerate(candles):
        if i == 0:
            true_ranges.append(bar.high - bar.low)
        else:
            prev_close = candles[i - 1].close
            true_ranges.append(
                max(
                    bar.high - bar.low,
                    abs(bar.high - prev_close),
                    abs(bar.low - prev_close),
                )
            )
    window = true_ranges[-period:]
    if not window:
        return None
    return sum(window) / len(window)


def analyse_structure(
    candles: list[Candle],
    *,
    symbol: str = "",
    timeframe: str = "",
    liquidity_tolerance: float = 0.0,
) -> dict:
    """Measure market structure over ``candles`` (oldest first).

    Returns a JSON-able dict: swings, BOS/CHoCH events, sweeps,
    displacement bars, unfilled FVGs (with CE + status), order
    blocks (with touches + status), liquidity pools (with
    status), the dealing range with premium/discount, the
    Fibonacci levels anchored to the latest BOS/displacement
    swing, and the bias. Every price is measured from the
    candles — nothing is guessed.

    Raises:
        ValueError: fewer than 3 candles (no structure can form),
            or a negative liquidity tolerance.
    """
    if len(candles) < 3:
        raise ValueError(
            "structure analysis needs at least 3 candles, "
            f"got {len(candles)}"
        )
    if liquidity_tolerance < 0:
        raise ValueError(
            "liquidity tolerance must be >= 0, "
            f"got {liquidity_tolerance}"
        )
    state = StructureState()
    for i in range(len(candles)):
        _detect_bar(candles, i, state)

    current_price = candles[-1].close
    dealing_range = _dealing_range(state, current_price)
    anchor = _fib_anchor(state, candles)
    fib = None
    if anchor is not None:
        try:
            fib = fib_levels_for_anchor(anchor["from"], anchor["to"])
        except ValueError:
            fib = None
        else:
            fib["anchor"] = anchor
    pools = _liquidity_pools(
        state, candles, tolerance=liquidity_tolerance
    )
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "candle_count": len(candles),
        "candles_start": candles[0].time,
        "candles_end": candles[-1].time,
        # Exact candles measured (Phase R6 chart overlays): the
        # chart draws these bars and nothing else — prices come
        # from the engine's input, never model pixel guesses.
        # Additive field; volume only when the source carried it.
        "candles": [
            {
                "time": candle.time,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                **(
                    {"volume": candle.volume}
                    if candle.volume is not None
                    else {}
                ),
            }
            for candle in candles
        ],
        "current_price": current_price,
        # Measured candle range (Phase R4 level validation).
        "candle_high": max(c.high for c in candles),
        "candle_low": min(c.low for c in candles),
        # ATR(14) measured from these candles (Step 4 ensemble
        # tolerance scale). Additive field.
        "atr_14": compute_atr(candles, 14),
        "bias": state.trend,
        "swing_bias": _swing_bias(state),
        "swings": {
            "highs": [
                {"bar": j, "time": candles[j].time, "price": price}
                for (j, price) in state.swing_highs
            ],
            "lows": [
                {"bar": j, "time": candles[j].time, "price": price}
                for (j, price) in state.swing_lows
            ],
        },
        "bos_choch": [
            {
                "kind": event["kind"],
                "direction": event["direction"],
                "level": event["level"],
                "bar": event["bar"],
                "time": candles[event["bar"]].time,
                "close": event["close"],
            }
            for event in state.structure_events
        ],
        "sweeps": [
            {
                "bar": sweep["bar"],
                "time": candles[sweep["bar"]].time,
                "level": sweep["level"],
                "direction": sweep["direction"],
            }
            for sweep in state.sweeps
        ],
        "displacement_bars": sorted(state.displacement_bars),
        "fair_value_gaps": [
            {
                "direction": "bullish",
                "low": fvg["low"],
                "high": fvg["high"],
                "ce": fvg["ce"],
                "bar": fvg["bar"],
                "time": candles[fvg["bar"]].time,
                "status": fvg["status"],
            }
            for fvg in state.bull_fvgs
        ]
        + [
            {
                "direction": "bearish",
                "low": fvg["low"],
                "high": fvg["high"],
                "ce": fvg["ce"],
                "bar": fvg["bar"],
                "time": candles[fvg["bar"]].time,
                "status": fvg["status"],
            }
            for fvg in state.bear_fvgs
        ],
        "order_blocks": [
            {
                "direction": "bullish",
                "low": ob["low"],
                "high": ob["high"],
                "bar": ob["bar"],
                "time": candles[ob["bar"]].time,
                "source_bar": ob["source_bar"],
                "touches": ob["touches"],
                "status": ob["status"],
            }
            for ob in state.bull_obs
        ]
        + [
            {
                "direction": "bearish",
                "low": ob["low"],
                "high": ob["high"],
                "bar": ob["bar"],
                "time": candles[ob["bar"]].time,
                "source_bar": ob["source_bar"],
                "touches": ob["touches"],
                "status": ob["status"],
            }
            for ob in state.bear_obs
        ],
        "liquidity_pools": pools,
        "dealing_range": dealing_range,
        "fibonacci": fib,
    }


def candles_from_dicts(items: object) -> list[Candle]:
    """Validate raw candle dicts into :class:`feed.Candle` objects.

    Each item needs ``time`` (string) and finite ``open`` / ``high``
    / ``low`` / ``close`` numbers, with a sane OHLC shape (high is
    the extreme, low is the extreme). Anything else is a
    ``ValueError`` — a malformed candle is never silently repaired
    into structure. This is the same field shape the MT5 bridge
    returns (``frontend/lib/mt5-bridge.ts`` ``MT5Candle``).
    """
    if not isinstance(items, list):
        raise ValueError("candles must be a list of candle objects")
    candles: list[Candle] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"candle {index} is not an object")
        time = item.get("time")
        if not isinstance(time, str) or not time:
            raise ValueError(f"candle {index} has no readable 'time'")
        values: dict[str, float] = {}
        for field_name in ("open", "high", "low", "close"):
            value = item.get(field_name)
            if isinstance(value, bool) or not isinstance(
                value, (int, float)
            ):
                raise ValueError(
                    f"candle {index} has no readable "
                    f"'{field_name}' number"
                )
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(
                    f"candle {index} has a non-finite "
                    f"'{field_name}'"
                )
            values[field_name] = number
        if values["high"] < values["low"]:
            raise ValueError(
                f"candle {index} has high below low "
                f"({values['high']} < {values['low']})"
            )
        if values["high"] < max(values["open"], values["close"]):
            raise ValueError(
                f"candle {index} has high below the open/close"
            )
        if values["low"] > min(values["open"], values["close"]):
            raise ValueError(
                f"candle {index} has low above the open/close"
            )
        candles.append(
            Candle(
                time=time,
                open=values["open"],
                high=values["high"],
                low=values["low"],
                close=values["close"],
            )
        )
    return candles


def _price(value: float) -> str:
    """Format a price for the prompt: 5 decimals, trailing zeros cut.

    The engine itself keeps exact floats (the rulebook forbids
    rounding inside the engine); the prompt only needs a price the
    model can read and draw, and 5 decimals is the market
    convention for FX. A value like 1.0883369999999999 reads
    "1.08834", not a wall of float noise.
    """
    return f"{value:.5f}".rstrip("0").rstrip(".")


def format_structure_for_prompt(result: dict) -> str:
    """Render the engine result as a compact, factual prompt block.

    Every number in the block comes from the engine — the model is
    told the measured bias, the dealing range, the last break, the
    open zones and the fib levels, so it reasons from exact data
    instead of guessing prices off the chart. An empty result
    renders as "" (the caller then omits the block entirely).
    """
    if not result:
        return ""
    lines = ["MEASURED MARKET STRUCTURE (exact data from candles — "
             "use these numbers, do not estimate prices):"]
    lines.append(f"Bias: {result['bias']}.")
    swing_bias = result.get("swing_bias")
    if swing_bias and swing_bias != "neutral":
        lines.append(f"Swing bias (lagging): {swing_bias}.")
    dealing = result.get("dealing_range")
    if dealing:
        lines.append(
            f"Dealing range {_price(dealing['low'])}–"
            f"{_price(dealing['high'])} (equilibrium "
            f"{_price(dealing['equilibrium'])}), current price "
            f"{_price(dealing['current_price'])} is "
            f"{dealing['position']}."
        )
    events = result.get("bos_choch", [])
    if events:
        last = events[-1]
        lines.append(
            f"Last break: {last['kind']} {last['direction']} at "
            f"{_price(last['level'])} (bar {last['bar']})."
        )
    sweeps = result.get("sweeps", [])
    if sweeps:
        lines.append(
            "Liquidity sweeps: "
            + "; ".join(
                f"{s['direction']} sweep at {_price(s['level'])} "
                f"(bar {s['bar']})"
                for s in sweeps
            )
            + "."
        )
    fvgs = result.get("fair_value_gaps", [])
    open_fvgs = [f for f in fvgs if f["status"] == "open"]
    if open_fvgs:
        lines.append(
            "Unfilled FVGs (valid entry zones): "
            + "; ".join(
                f"{f['direction']} {_price(f['low'])}–"
                f"{_price(f['high'])} (CE {_price(f['ce'])}, "
                f"bar {f['bar']})"
                for f in open_fvgs
            )
            + "."
        )
    breached = [f for f in fvgs if f["status"] == "ce_breached"]
    if breached:
        lines.append(
            "FVGs past consequent encroachment (invalidated as "
            "entry zones): "
            + "; ".join(
                f"{f['direction']} {_price(f['low'])}–"
                f"{_price(f['high'])} (bar {f['bar']})"
                for f in breached
            )
            + "."
        )
    obs = [
        o for o in result.get("order_blocks", [])
        if o["status"] == "unmitigated"
    ]
    if obs:
        lines.append(
            "Unmitigated order blocks: "
            + "; ".join(
                f"{o['direction']} {_price(o['low'])}–"
                f"{_price(o['high'])} (bar {o['bar']}, "
                f"source bar {o['source_bar']})"
                for o in obs
            )
            + "."
        )
    pools = [
        p for p in result.get("liquidity_pools", [])
        if p["status"] == "unswept"
    ]
    if pools:
        lines.append(
            "Unswept liquidity: "
            + "; ".join(
                f"{p['kind'].replace('_', ' ')} at "
                f"{_price(p['level'])} (bars "
                f"{', '.join(str(b) for b in p['bars'])})"
                for p in pools
            )
            + "."
        )
    fib = result.get("fibonacci")
    if fib:
        lines.append(
            f"Fibonacci ({fib['direction']}, anchored "
            f"{_price(fib['low'])}–{_price(fib['high'])}): "
            + "; ".join(
                f"{key} at {_price(value)}"
                for key, value in fib["retracements"].items()
            )
            + f"; golden pocket {_price(fib['golden_pocket'][0])}–"
            f"{_price(fib['golden_pocket'][1])}."
        )
        lines.append(
            "Extensions: "
            + "; ".join(
                f"{key} at {_price(value)}"
                for key, value in fib["extensions"].items()
            )
            + "."
        )
    lines.append(
        "Use this structure as the ground truth: a setup against "
        "the measured bias is NO TRADE. An entry needs confluence "
        "with a listed FVG, order block or fib level — a fib level "
        "alone is never an entry."
    )
    return "\n".join(lines)


def parse_candles_json(raw: str | None) -> dict | None:
    """Parse an optional candles JSON payload for analysis calls.

    The payload is ``{"symbol": ..., "timeframe": ...,
    "candles": [...]}`` — the same candle shape the MT5 bridge
    returns. ``None`` / empty string means no candles were sent
    (no structure block). Anything malformed is a ``ValueError``.
    """
    if raw is None or not str(raw).strip():
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(
            "candles_json is not valid JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise ValueError("candles_json must be a JSON object")
    raw_candles = payload.get("candles")
    if raw_candles is None:
        raise ValueError("candles_json has no 'candles' list")
    candles = candles_from_dicts(raw_candles)
    symbol = payload.get("symbol", "")
    timeframe = payload.get("timeframe", "")
    if symbol is not None and not isinstance(symbol, str):
        raise ValueError("candles_json 'symbol' must be a string")
    if timeframe is not None and not isinstance(timeframe, str):
        raise ValueError("candles_json 'timeframe' must be a string")
    return {
        "symbol": symbol or "",
        "timeframe": timeframe or "",
        "candles": candles,
    }

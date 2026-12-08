"""Backtest engine (Phase 6): deterministic, no lookahead.

A saved plan is replayed bar by bar over historical candles. Every
decision at bar ``i`` uses only candles 0..i — a signal never sees a
future candle, and the fill is at the NEXT bar's open (the price the
trader could actually have got). Nothing here invents a fill.

How it works
------------
1. **Structure detection** (deterministic code, not a model):
   swing highs/lows over a 2-bar lookback, liquidity sweeps (a wick
   beyond a prior swing level that closes back inside), market
   structure shifts (a close beyond the most recent swing level),
   displacement (a strong impulsive candle), fair value gaps, and
   order-block retests. A swing is only confirmed once the lookback
   bars after it have closed — detection is causal by construction.
2. **Signal**: on each bar, the plan's entry conditions are evaluated
   against the detected structure. When every condition is true for
   one direction, the engine proposes a setup: invalidation = the
   swept swing level, stop loss = invalidation ± a 2-pip buffer,
   entry = the NEXT bar's open. The take profit is set at the plan's
   minimum risk-to-reward from the filled entry — the backtest tests
   the plan's rules, not a discretionary target.
3. **Validation**: the proposed levels go through
   ``risk_engine.calculate_trade`` under the plan's minimum RR and
   maximum account risk. A veto means no trade on that bar, and the
   veto is recorded on the signal so the trader can see why.
4. **Management** follows the Phase 3 rules exactly as the live
   monitoring loop applies them (``monitoring._advance_managing``):
   breakeven at +1R, a 50% partial at TP1 (which moves the stop loss
   to entry), exit at the stop loss, at TP2 (not used here — the
   backtest has one target), or on a close beyond invalidation.
   One difference, documented: the loop checks triggers against the
   tick price (a close); the backtest checks them against each bar's
   high/low (a wick through the stop really does stop you out), and
   invalidation against the close.
5. **One trade at a time.** While a trade is open, new signals are
   ignored. A trade still open at the last candle is closed at the
   last close, reason ``"end_of_data"``.

R accounting: the full position risks 1R. A 50% partial at TP1
realises 0.5 × the TP1 risk-to-reward; the remainder is scored with
``monitoring.outcome_in_r`` against the original stop loss, then
halved. A stop-loss exit with no partial is exactly -1.0R; a
breakeven exit is 0.0R.

What the backtest does NOT do
-----------------------------
* No lookahead: truncating the candle list never changes the trades
  that already happened (tested).
* No live-performance claims: backtest trades are stored separately
  from the journal and are NEVER counted in GET /performance. The
  run record says so, and the frontend labels the results as
  backtest results — past performance is not a promise.
* No daily-trade-limit enforcement: the limit is a live-session
  rule (it counts the trader's day, not one historical replay).
  A backtest counts every signal the plan produces.
* No slippage or commission model: fills are at the next bar's open
  exactly. Real fills may be worse; the run record says so.

Every risk number comes from ``risk_engine.calculate_trade``.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from feed import Candle
from models import TradingPlan
from monitoring import outcome_in_r
from performance import compute_metrics
from risk_engine import calculate_trade

# Conditions the engine knows how to detect from candles. Any other
# condition key in a plan is reported as unevaluated — it can never
# trigger a trade, and the run says so instead of silently ignoring
# the trader's rule.
KNOWN_CONDITIONS = frozenset(
    {
        "liquidity_sweep",
        "market_structure_shift",
        "displacement",
        "fair_value_gap",
        "order_block",
        "order_block_retest",
    }
)

# A sweep only counts while it is fresh: older than this many bars,
# the setup has gone stale and the sweep no longer triggers a trade.
SWEEP_FRESH_BARS = 20

# Swing detection lookback (bars each side of the swing bar).
SWING_LOOKBACK = 2

# Stop loss sits this many pips beyond the invalidation level.
SL_BUFFER_PIPS = 2.0

# Share of the position closed at TP1 (Phase 3 default).
PARTIAL_PERCENT = 50.0

BACKTEST_NOTE = (
    "Backtest results describe the tested history only — past "
    "performance is not a promise of future results. Fills are at "
    "the next bar's open with no slippage or commission modelled. "
    "Backtest trades are never counted in live performance."
)


@dataclass
class StructureState:
    """Detected market structure, updated bar by bar, causally."""

    swing_highs: list[tuple[int, float]] = field(default_factory=list)
    swing_lows: list[tuple[int, float]] = field(default_factory=list)
    # Active sweeps: (bar, level, direction) — a sweep of the lows is
    # a bullish setup candidate, a sweep of the highs a bearish one.
    sweeps: list[dict] = field(default_factory=list)
    # Last market structure shift: (bar, direction).
    shifts: list[dict] = field(default_factory=list)
    # Displacement bars: bar index -> True.
    displacement_bars: set[int] = field(default_factory=set)
    # Bullish FVGs: (gap_low, gap_high, bar) still open (not filled).
    bull_fvgs: list[dict] = field(default_factory=list)
    bear_fvgs: list[dict] = field(default_factory=list)
    # Order-block zones from displacement candles: (low, high, bar).
    bull_obs: list[dict] = field(default_factory=list)
    bear_obs: list[dict] = field(default_factory=list)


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
    many earlier bars exist.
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

    # --- Market structure shift -------------------------------------
    # A close beyond the most recent confirmed swing level.
    if prior_highs and bar.close > prior_highs[-1]:
        state.shifts.append({"bar": i, "direction": "BUY"})
    if prior_lows and bar.close < prior_lows[-1]:
        state.shifts.append({"bar": i, "direction": "SELL"})

    # --- Displacement ------------------------------------------------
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
        # The displacement candle is the order block: its range is
        # the zone price may return to.
        if bar.close > bar.open:
            state.bull_obs.append(
                {"low": bar.low, "high": bar.high, "bar": i}
            )
        else:
            state.bear_obs.append(
                {"low": bar.low, "high": bar.high, "bar": i}
            )

    # --- Fair value gaps ---------------------------------------------
    # A bullish FVG opens when the bar after next gaps above the bar
    # before: low[i] > high[i-2]. It is confirmed at bar i and dies
    # when a close falls through its bottom.
    if i >= 2 and candles[i].low > candles[i - 2].high:
        state.bull_fvgs.append(
            {
                "low": candles[i - 2].high,
                "high": candles[i].low,
                "bar": i,
            }
        )
    if i >= 2 and candles[i].high < candles[i - 2].low:
        state.bear_fvgs.append(
            {
                "low": candles[i].high,
                "high": candles[i - 2].low,
                "bar": i,
            }
        )
    state.bull_fvgs = [
        f for f in state.bull_fvgs if bar.close >= f["low"]
    ]
    state.bear_fvgs = [
        f for f in state.bear_fvgs if bar.close <= f["high"]
    ]


def _fresh_sweep(state: StructureState, direction: str, bar: int) -> dict | None:
    """The most recent unfired sweep for ``direction``, if fresh."""
    for sweep in reversed(state.sweeps):
        if sweep["direction"] != direction:
            continue
        if bar - sweep["bar"] <= SWEEP_FRESH_BARS:
            return sweep
    return None


def _evaluate_condition(
    key: str,
    direction: str,
    bar: int,
    state: StructureState,
) -> tuple[bool, str]:
    """Evaluate one plan condition key for a direction at this bar.

    Returns (passed, evidence). Unknown keys never pass — the run
    reports them as unevaluated instead of silently ignoring the
    trader's rule.
    """
    if key == "liquidity_sweep":
        sweep = _fresh_sweep(state, direction, bar)
        if sweep is None:
            return False, "no liquidity sweep in the last "
            f"{SWEEP_FRESH_BARS} bars"
        return True, (
            f"liquidity swept at bar {sweep['bar']} "
            f"(level {sweep['level']})"
        )
    if key == "market_structure_shift":
        shifts = [
            s for s in state.shifts if s["direction"] == direction
        ]
        if not shifts:
            return False, "no market structure shift yet"
        return True, f"market structure shifted at bar {shifts[-1]['bar']}"
    if key == "displacement":
        bars = sorted(state.displacement_bars)
        if not bars:
            return False, "no displacement candle yet"
        return True, f"displacement candle at bar {bars[-1]}"
    if key == "fair_value_gap":
        fvgs = (
            state.bull_fvgs if direction == "BUY" else state.bear_fvgs
        )
        if not fvgs:
            return False, "no open fair value gap"
        gap = fvgs[-1]
        return True, (
            f"open fair value gap {gap['low']}–{gap['high']} "
            f"from bar {gap['bar']}"
        )
    if key in ("order_block", "order_block_retest"):
        obs = state.bull_obs if direction == "BUY" else state.bear_obs
        if not obs:
            return False, "no order block from a displacement candle yet"
        zone = obs[-1]
        return True, (
            f"order block {zone['low']}–{zone['high']} "
            f"from bar {zone['bar']}"
        )
    return False, (
        f"condition '{key}' is not detectable by the backtest "
        "engine — it can never trigger a trade"
    )


def _evaluate_plan_conditions(
    plan: TradingPlan,
    direction: str,
    bar: int,
    state: StructureState,
) -> tuple[list[dict], list[str]]:
    """Check every entry condition for one direction.

    Returns (checklist, unevaluated_keys). Excluded conditions are
    checked separately by the caller.
    """
    checklist: list[dict] = []
    unevaluated: list[str] = []
    for key in plan.entry_conditions:
        passed, evidence = _evaluate_condition(key, direction, bar, state)
        checklist.append(
            {"rule": key, "passed": passed, "evidence": evidence}
        )
        if key not in KNOWN_CONDITIONS:
            unevaluated.append(key)
    return checklist, unevaluated


def _excluded_hit(
    plan: TradingPlan, direction: str, bar: int, state: StructureState
) -> list[str]:
    """Excluded conditions that are present right now (veto)."""
    hits: list[str] = []
    for key in plan.excluded_conditions:
        passed, _ = _evaluate_condition(key, direction, bar, state)
        if passed:
            hits.append(f"excluded condition present: {key}")
    return hits


@dataclass
class _OpenTrade:
    """A trade entered in the backtest, being managed bar by bar."""

    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    invalidation: float
    risk_pips: float
    risk_reward_ratio: float
    risk_amount: float
    position_size_lots: float
    entry_bar: int
    entry_time: str
    signal_bar: int
    conditions: list[dict]
    partial_taken: bool = False
    partial_price: float | None = None
    breakeven_moved: bool = False
    current_stop_loss: float = 0.0

    def __post_init__(self) -> None:
        if self.current_stop_loss == 0.0:
            self.current_stop_loss = self.stop_loss


def _manage_bar(
    trade: _OpenTrade,
    bar: Candle,
    bar_index: int,
    pip_size: float,
) -> tuple[str | None, float | None]:
    """Apply the Phase 3 management rules to one bar.

    Returns (exit_reason, exit_price) when the trade exits on this
    bar, else (None, None). Trigger order mirrors the live loop:
    stop loss, invalidation (close), partial at TP1, breakeven at
    +1R, otherwise hold. Triggers use the bar's high/low; the
    invalidation exit uses the close.
    """
    sign = 1 if trade.direction == "BUY" else -1
    sl = trade.current_stop_loss

    # Stop loss hit (wick through it counts — it really stops you out).
    if (trade.direction == "BUY" and bar.low <= sl) or (
        trade.direction == "SELL" and bar.high >= sl
    ):
        return "stop_loss", sl

    # A close beyond invalidation ends the setup's premise.
    if (trade.direction == "BUY" and bar.close <= trade.invalidation) or (
        trade.direction == "SELL" and bar.close >= trade.invalidation
    ):
        return "invalidation", bar.close

    # First target: take the partial, move the stop loss to breakeven.
    tp1_hit = (trade.direction == "BUY" and bar.high >= trade.take_profit) or (
        trade.direction == "SELL" and bar.low <= trade.take_profit
    )
    if tp1_hit and not trade.partial_taken:
        trade.partial_taken = True
        trade.partial_price = trade.take_profit
        trade.breakeven_moved = True
        trade.current_stop_loss = trade.entry
        return None, None

    # Breakeven trigger: +1R in the trade's favour.
    breakeven_trigger = trade.entry + sign * trade.risk_pips * pip_size
    be_hit = (trade.direction == "BUY" and bar.high >= breakeven_trigger) or (
        trade.direction == "SELL" and bar.low <= breakeven_trigger
    )
    if be_hit and not trade.breakeven_moved:
        trade.breakeven_moved = True
        trade.current_stop_loss = trade.entry
        return None, None

    return None, None


def _close_trade(
    trade: _OpenTrade,
    exit_bar: int,
    exit_time: str,
    exit_reason: str,
    exit_price: float,
    pip_size: float,
) -> dict:
    """Score a finished trade and return its record.

    R accounting: the full position risks 1R. A 50% partial at TP1
    realises 0.5 × the TP1 risk-to-reward; the remainder is scored
    with the engine's outcome-in-R against the original stop loss,
    then halved.
    """
    partial_r = 0.0
    if trade.partial_taken:
        partial_r = round(0.5 * trade.risk_reward_ratio, 2)
    remainder_r = outcome_in_r(
        trade.direction,
        trade.entry,
        trade.stop_loss,
        exit_price,
        pip_size,
    )
    if trade.partial_taken:
        remainder_r = round(0.5 * remainder_r, 2)
    outcome_r = round(partial_r + remainder_r, 2)
    return {
        "entry_bar": trade.entry_bar,
        "entry_time": trade.entry_time,
        "signal_bar": trade.signal_bar,
        "exit_bar": exit_bar,
        "exit_time": exit_time,
        "direction": trade.direction,
        "entry": trade.entry,
        "stop_loss": trade.stop_loss,
        "take_profit": trade.take_profit,
        "invalidation": trade.invalidation,
        "risk_pips": trade.risk_pips,
        "risk_reward_ratio": trade.risk_reward_ratio,
        "risk_amount": trade.risk_amount,
        "position_size_lots": trade.position_size_lots,
        "partial_taken": trade.partial_taken,
        "partial_price": trade.partial_price,
        "partial_r": partial_r,
        "exit_price": exit_price,
        "exit_reason": exit_reason,
        "outcome_r": outcome_r,
        "conditions": trade.conditions,
    }


def run_backtest(
    plan: TradingPlan,
    candles: list[Candle],
    *,
    instrument: str,
    timeframe: str,
    candle_source: str,
    candle_origin: str,
    account_balance: float = 10000.0,
    risk_percent: float = 1.0,
    pip_size: float = 0.0001,
    pip_value_per_lot: float = 10.0,
) -> dict:
    """Replay ``plan`` over ``candles`` (oldest first) and return the
    backtest record (without id/created_at — the caller adds those).

    Deterministic: same plan, same candles, same result. No candle
    is ever read before its bar arrives.
    """
    state = StructureState()
    trades: list[dict] = []
    signals: list[dict] = []
    unevaluated: list[str] = []
    pending: dict | None = None
    open_trade: _OpenTrade | None = None

    for i, bar in enumerate(candles):
        # --- A pending fill from the previous bar's signal ---------
        if pending is not None:
            fill = pending
            pending = None
            signal = fill["signal"]
            entry = bar.open
            sl = fill["stop_loss"]
            risk_pips = round(abs(entry - sl) / pip_size, 2)
            if risk_pips <= 0:
                signal["outcome"] = "skipped"
                signal["reasons"] = [
                    "no risk distance at the fill price "
                    f"(entry {entry}, stop loss {sl})"
                ]
            else:
                tp = round(
                    entry
                    + fill["sign"] * plan.minimum_rr * risk_pips * pip_size,
                    5,
                )
                result = calculate_trade(
                    direction=fill["direction"],
                    entry=entry,
                    stop_loss=sl,
                    take_profit=tp,
                    account_balance=account_balance,
                    risk_percent=risk_percent,
                    min_rr=plan.minimum_rr,
                    max_risk_percent=plan.max_account_risk_percent,
                    pip_size=pip_size,
                    pip_value_per_lot=pip_value_per_lot,
                )
                if not result.approved:
                    signal["outcome"] = "vetoed"
                    signal["reasons"] = list(result.vetoes)
                else:
                    signal["outcome"] = "taken"
                    signal["reasons"] = []
                    open_trade = _OpenTrade(
                        direction=fill["direction"],
                        entry=entry,
                        stop_loss=sl,
                        take_profit=tp,
                        invalidation=fill["invalidation"],
                        risk_pips=result.risk_pips,
                        risk_reward_ratio=result.risk_reward_ratio,
                        risk_amount=result.risk_amount,
                        position_size_lots=result.position_size_lots,
                        entry_bar=i,
                        entry_time=bar.time,
                        signal_bar=fill["signal"]["bar"],
                        conditions=fill["signal"]["conditions"],
                    )

        # --- Manage the open trade on this bar ----------------------
        if open_trade is not None:
            reason, exit_price = _manage_bar(
                open_trade, bar, i, pip_size
            )
            if reason is not None and exit_price is not None:
                trades.append(
                    _close_trade(
                        open_trade, i, bar.time, reason, exit_price, pip_size
                    )
                )
                open_trade = None
            # While a trade is open, new signals are ignored.
            _detect_bar(candles, i, state)
            continue

        # --- Detect structure and look for a signal -----------------
        _detect_bar(candles, i, state)
        for direction in ("BUY", "SELL"):
            checklist, unknown = _evaluate_plan_conditions(
                plan, direction, i, state
            )
            for key in unknown:
                if key not in unevaluated:
                    unevaluated.append(key)
            if not all(item["passed"] for item in checklist):
                continue
            excluded = _excluded_hit(plan, direction, i, state)
            if excluded:
                signals.append(
                    {
                        "bar": i,
                        "time": bar.time,
                        "direction": direction,
                        "conditions": checklist,
                        "outcome": "blocked",
                        "reasons": excluded,
                    }
                )
                continue
            sweep = _fresh_sweep(state, direction, i)
            if sweep is None:
                # Conditions passed without a sweep — cannot place a
                # stop loss beyond an invalidation level we never saw.
                signals.append(
                    {
                        "bar": i,
                        "time": bar.time,
                        "direction": direction,
                        "conditions": checklist,
                        "outcome": "skipped",
                        "reasons": [
                            "no liquidity sweep to anchor the "
                            "invalidation level"
                        ],
                    }
                )
                continue
            sign = 1 if direction == "BUY" else -1
            invalidation = sweep["level"]
            stop_loss = round(
                invalidation - sign * SL_BUFFER_PIPS * pip_size, 5
            )
            # The signal is recorded now, at the bar it fired on,
            # with outcome "pending" — its fill is decided by the
            # next bar's open, and a run that ends before that bar
            # still shows the signal that fired. The fill step above
            # updates this same dict in place.
            signal = {
                "bar": i,
                "time": bar.time,
                "direction": direction,
                "conditions": checklist,
                "outcome": "pending",
                "reasons": [],
            }
            signals.append(signal)
            pending = {
                "direction": direction,
                "sign": sign,
                "invalidation": invalidation,
                "stop_loss": stop_loss,
                "signal": signal,
            }
            break  # one signal per bar; the other direction waits

    # --- Trade still open at the last candle ------------------------
    if open_trade is not None:
        last = candles[-1]
        trades.append(
            _close_trade(
                open_trade,
                len(candles) - 1,
                last.time,
                "end_of_data",
                last.close,
                pip_size,
            )
        )

    metrics = compute_metrics(
        [
            {
                "outcome_r": t["outcome_r"],
                # Trade order, not wall-clock time: the metric
                # function sorts by this field, and candle time
                # labels ("simulated-tick-9" vs "simulated-tick-10")
                # do not sort lexicographically. The bar index does.
                "created_at": f"bar-{t['exit_bar']:06d}",
                "id": f"backtest-trade-{n}",
                "strategy_name": plan.name,
                "instrument": instrument,
            }
            for n, t in enumerate(trades)
        ]
    )
    return {
        "strategy_id": plan.id,
        "strategy_name": plan.name,
        "instrument": instrument,
        "timeframe": timeframe,
        "candle_source": candle_source,
        "candle_origin": candle_origin,
        "candle_count": len(candles),
        "candles_start": candles[0].time if candles else None,
        "candles_end": candles[-1].time if candles else None,
        "trades": trades,
        "signals": signals,
        "metrics": metrics,
        "unevaluated_conditions": unevaluated,
        "note": BACKTEST_NOTE,
    }

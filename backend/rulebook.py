"""Strategy rulebook (Feature 4): operational rules, injected into the
analysis prompt for the strategies the active plan selects.

The rulebook is data, not branches: each entry is the operational
rule text for one strategy, written so the model can apply it to a
chart — structure first, then confirmation, then invalidation.
Only the strategies the plan selects are injected (see
:func:`build_rulebook_section`); the trader's own entry-rules text
always overrides the generic rules (see :func:`build_rulebook_section`
and the ``TRADER'S OWN ENTRY RULES`` block it emits).

The Fibonacci levels are computed here, never by the model: the
model gives a swing anchor (``from`` / ``to`` — see
:class:`analysis.FibAnchor`) and :func:`fib_levels_for_anchor`
computes the retracement and extension levels with the two
formulas the rulebook states:

* uptrend level = high - (high - low) x ratio
* downtrend level = low + (high - low) x ratio

No risk number is computed here. The model proposes levels; only
the deterministic risk engine in ``risk_engine.py`` validates them.
"""

from __future__ import annotations

from typing import Literal

# ----------------------------------------------------------------------
# Fibonacci constants (Feature 4 — correct drawing)
#
# Retracements are measured back against the impulse leg; extensions
# are measured beyond the swing extreme, in the trend direction,
# which is why their ratios are negative under the two formulas
# above (a negative ratio moves the level past the far end).
# ----------------------------------------------------------------------

#: Retracement ratios, in the order the model should check them.
FIB_RETRACEMENT_RATIOS: tuple[float, ...] = (
    0.382,
    0.5,
    0.618,
    0.705,
    0.786,
)

#: The golden pocket — the premium retracement entry zone.
GOLDEN_POCKET: tuple[float, float] = (0.618, 0.65)

#: Extension ratios (targets beyond the swing extreme).
FIB_EXTENSION_RATIOS: tuple[float, ...] = (-0.27, -0.618, -1.0, -1.618)

#: The order rulebook sections are injected, regardless of the order
#: the plan lists them in: structure first, then confirmation tools.
RULEBOOK_ORDER: tuple[str, ...] = (
    "ict",
    "smc",
    "price_action",
    "supply_demand",
    "fibonacci",
    "wyckoff",
    "trend_following",
)

#: Human-readable names for the rulebook keys (used in prompt headers).
RULEBOOK_NAMES: dict[str, str] = {
    "ict": "ICT (Inner Circle Trader)",
    "smc": "SMC (Smart Money Concepts)",
    "price_action": "Price action",
    "supply_demand": "Supply and demand",
    "fibonacci": "Fibonacci",
    "wyckoff": "Wyckoff",
    "trend_following": "Trend following",
}


# ----------------------------------------------------------------------
# The rulebook itself
#
# Each entry is operational rule text — what to look for, what counts
# as confirmation, and what kills the setup. The model reads these
# as instructions, not as background reading.
# ----------------------------------------------------------------------

_ICT_RULES = """ICT — OPERATIONAL RULES
- TOP-DOWN BIAS FROM DRAW ON LIQUIDITY: read the daily/4H structure first. Bias is bullish when the higher timeframe is drawing price toward buy-side liquidity (above the highs); bearish when it is drawing toward sell-side liquidity (below the lows). A lower-timeframe setup against the higher-timeframe draw on liquidity is NO TRADE.
- PREMIUM / DISCOUNT: the dealing range runs from the last swing low to the last swing high. Its 50% line (equilibrium) splits it: the upper half is PREMIUM, the lower half is DISCOUNT. When bullish, buy ONLY in discount; when bearish, sell ONLY in premium. A long in premium or a short in discount is not a setup — it is a wait.
- FAIR VALUE GAP (FVG): a 3-candle imbalance — the gap between candle 1's high and candle 3's low (bullish) or candle 1's low and candle 3's high (bearish). Consequent encroachment (CE) is the 50% line of the FVG: if price closes beyond the CE into the gap, the FVG is invalidated as an entry zone. An FVG that has been fully filled is spent.
- ORDER BLOCK (OB): the last opposite candle before the displacement that breaks structure — the last down candle before a strong move up (bullish OB), the last up candle before a strong move down (bearish OB). Entries are taken on a retrace/tap of the OB, not in the middle of the move. If price never returns to the OB, there is no entry — do not chase.
- BREAKER: an order block that failed — price closed through it and it flipped role. A failed bullish OB becomes a bearish breaker (resistance); a failed bearish OB becomes a bullish breaker (support). Trade the retest of the breaker in its new role, with the same confirmation as an OB.
- LIQUIDITY SWEEP: price wicks through a liquidity pool (equal highs/lows, a swing high/low, a session high/low) and closes back on the other side. The sweep itself is NOT an entry — it is the first half of the setup.
- MARKET STRUCTURE SHIFT (MSS) WITH DISPLACEMENT: after the sweep, price must break structure against the prior direction WITH displacement — a strong impulsive move with large-bodied candles and FVGs left behind. A weak, overlapping break is not displacement, and without displacement there is no MSS.
- OTE (OPTIMAL TRADE ENTRY): the 62%-79% retracement zone of the dealing range / impulse leg. The entry retrace should land in the OTE zone overlapping an FVG or OB — that confluence is the entry.
- ENTRY MODEL, IN ORDER: (1) sweep of the liquidity pool, (2) displacement + MSS, (3) retrace into the FVG/OB (OTE zone). All three, in that order. If any step is missing, the status is WAIT.
- STOP LOSS: beyond the swing the sweep took out (the sweep extreme) — the invalidation point. Never inside it, never at an arbitrary pip count.
- TAKE PROFIT: at the opposing liquidity pool (the next equal high/low or swing point in the direction of the trade), or the next higher-timeframe level.
- KILLZONES (New York time): London 02:00-05:00, New York AM 07:00-10:00, silver bullets 03:00-04:00, 10:00-11:00, 14:00-15:00. Setups inside a killzone carry more weight; a setup outside one is weaker — say so in the warnings. Only when the plan lists a killzone as an entry condition is a setup outside it vetoed.
- NO SWEEP / NO DISPLACEMENT / NO MSS = WAIT. Never call ENTER on a setup missing any of the three."""

_SMC_RULES = """SMC — OPERATIONAL RULES
- BOS (BREAK OF STRUCTURE): a candle BODY close beyond the last swing high/low WITH the trend. A BOS is continuation — it confirms the trend is intact. A wick-only break is NOT a BOS: it is a liquidity grab.
- CHoCH (CHANGE OF CHARACTER): the FIRST body close against the trend. A CHoCH is a potential reversal — it is the SMC equivalent of the ICT market structure shift. Like a BOS, it must be a body close; wick-only breaks are liquidity grabs.
- INTERNAL VS SWING STRUCTURE: internal structure is the minor breaks inside one swing leg; swing structure is the higher/lower highs and lows that set the bias. Trade off swing structure; use internal structure only for timing the entry inside a point of interest.
- STRONG / WEAK HIGHS AND LOWS: a high/low that caused a BOS is STRONG (protected — price is unlikely to take it out without a fight); a high/low that failed to cause a BOS is WEAK (it is the liquidity the market will likely sweep next). Expect sweeps of weak levels; do not treat a weak level as protection.
- VALID POINT OF INTEREST (POI): a supply/demand zone or order block counts as a POI only if ALL of these hold: (a) it caused a BOS or CHoCH when price left it, (b) it left an imbalance (FVG) behind, (c) it is unmitigated (price has not returned to it since), (d) it sits in the correct premium/discount half for the direction. A POI failing any one of these is not a POI — it is just a level.
- WAIT FOR INDUCEMENT: before the real move, price often makes a small liquidity grab (inducement) into or just past the POI. Do not enter on the inducement itself — wait for price to return to the POI after it.
- LTF CHoCH INSIDE THE POI: entry needs a lower-timeframe CHoCH inside the POI — the first body close against the move into the zone. Without that CHoCH, the zone is unconfirmed and the status is WAIT.
- ENTRY: on the retest/mitigation of the POI (order block, or breaker block — a failed OB that flipped role), after the LTF CHoCH. STOP LOSS beyond the liquidity grab extreme (the invalidation point). TARGET the opposing liquidity or the next supply/demand zone."""

_PRICE_ACTION_RULES = """PRICE ACTION — OPERATIONAL RULES
- TREND: higher highs and higher lows = bullish; lower highs and lower lows = bearish. Trade with the higher-timeframe trend. A lower-timeframe setup against the higher-timeframe trend is NO TRADE.
- SUPPORT / RESISTANCE FLIPS: a level that breaks and is retested from the other side flips role — broken resistance becomes support, broken support becomes resistance. The retest must hold (a close back on the correct side); a close back through the level means the flip failed.
- CONFIRMATION CANDLES AT A LEVEL: an engulfing candle, a pin bar, or an inside-bar break counts as confirmation ONLY when the candle closes beyond the level. A wick touching the level with a close back inside is not confirmation — it is a rejection wick.
- FALSE BREAK = SWEEP: a break of a level that closes back inside the range is a failed break (a liquidity sweep). Do not chase the break; trade the reversal only after a confirmation candle closes back inside.
- NO TRADE IN THE MIDDLE OF A RANGE: entries belong at the edges of a range, with confirmation. A setup in the middle of a range has no edge and no invalidation — the status is WAIT.
- INVALIDATION: beyond the swing that defines the setup (the last swing low for a long, the last swing high for a short). The stop loss goes beyond it — never inside it."""

_SUPPLY_DEMAND_RULES = """SUPPLY AND DEMAND — OPERATIONAL RULES
- A ZONE IS VALID ONLY IF THE MOVE AWAY WAS STRONG: price must have left the zone with displacement (large-bodied candles, an FVG left behind). A weak, overlapping drift away from a level is not a zone — it is noise.
- FRESH / UNMITIGATED ZONES ONLY: a zone price has never returned to is fresh and tradable. A zone tested once is weakened; a zone tested twice is spent. Never enter on a spent zone.
- ENTRY: on the FIRST tap of a fresh zone, in the higher-timeframe direction, with a lower-timeframe confirmation (CHoCH or a confirmation candle closing in the trade direction). No confirmation, no entry — WAIT.
- FLIP ZONES: a supply zone broken by a BOS flips to demand (and a demand zone broken by a BOS flips to supply) — but only after the BOS closes through it. A wick through a zone is a sweep, not a flip.
- INVALIDATION: beyond the far edge of the zone (the edge furthest from current price). The stop loss goes beyond it. If that stop loss fails the plan's minimum risk-to-reward, the setup is vetoed — do not move the stop closer."""

_FIBONACCI_RULES = """FIBONACCI — OPERATIONAL RULES (CORRECT DRAWING)
- DRAWING DIRECTION: in an uptrend draw from the swing LOW to the swing HIGH; in a downtrend draw from the swing HIGH to the swing LOW. Never draw the other way round.
- ANCHOR: anchor to the swing that caused the latest BOS / displacement — the impulse leg, not a range and not a guess. Use the WICKS (the extreme of the swing candle), not the candle bodies.
- RETRACEMENT LEVELS: 0.382, 0.5, 0.618, 0.705, 0.786. The GOLDEN POCKET is 0.618-0.65 — the premium retracement entry zone.
- EXTENSION / TARGET LEVELS: -0.27, -0.618, -1.0, -1.618 — targets beyond the swing extreme, in the trend direction.
- FORMULAS (the backend computes the levels from your anchors — you give the anchor swing, never the level prices): uptrend level = high - (high - low) x ratio; downtrend level = low + (high - low) x ratio.
- A FIB LEVEL ALONE IS NEVER AN ENTRY: a retracement level needs confluence — an order block, an FVG, or a support/resistance level at the same price. Price sitting on 0.618 with nothing else there is WAIT.
- FIB NEVER MOVES INVALIDATION: a Fibonacci level does not move the invalidation point or the stop loss. If the stop loss implied by the structure fails the minimum risk-to-reward, the setup is vetoed even if price is sitting exactly on 0.618.
- GIVE ANCHORS, NOT LEVELS: in `fib_anchors`, give the swing each retracement is drawn on as `from` / `to` prices (LOW to HIGH for an uptrend, HIGH to LOW for a downtrend) with a note naming the swing. The backend computes the retracement and extension prices from your anchor. Never invent a level price."""

_WYCKOFF_RULES = """WYCKOFF — OPERATIONAL RULES
- PHASES: accumulation (A-E) then markup; distribution (A-E) then markdown. Trade the markup/markdown — never trade inside the trading range without a confirmed phase change.
- SPRING (ACCUMULATION): price sweeps below the range support and closes back inside the range. A spring is the first sign accumulation is ending — it is NOT an entry by itself.
- UPTHRUST (DISTRIBUTION): the mirror of the spring — price sweeps above range resistance and closes back inside. Same rule: not an entry by itself.
- SOS / SOW (SIGN OF STRENGTH / WEAKNESS): a strong move through the range boundary with expanding range and strong closes — SOS up through resistance (markup beginning), SOW down through support (markdown beginning). A weak, overlapping break is not an SOS/SOW.
- LPS (LAST POINT OF SUPPORT): after an SOS, the retest of the broken resistance (now support) — that retest is the entry. STOP LOSS below the LPS low. LPSY (last point of supply) mirrors it after an SOW.
- TEST AFTER THE SPRING: after a spring, a successful test (price returns toward the spring low and holds, closing back up) confirms accumulation. A test that closes below the spring low invalidates the idea.
- RANGE-BOUND = WAIT: inside the trading range with no spring/upthrust and no SOS/SOW, there is no setup — the status is WAIT."""

_TREND_FOLLOWING_RULES = """TREND FOLLOWING — OPERATIONAL RULES
- TRADE IN THE HIGHER-TIMEFRAME TREND ONLY: higher highs/higher lows (bullish) or lower highs/lower lows (bearish) on the higher timeframe. A counter-trend setup is not a setup unless the higher timeframe itself confirms the reversal.
- TREND CONFIRMATION: the trend is confirmed by structure (HH/HL or LH/LL) AND price holding on the correct side of the higher-timeframe moving averages (above a rising average in an uptrend, below a falling one in a downtrend). Structure alone without the averages is a weaker trend — say so in the warnings.
- ENTRIES ON PULLBACKS: enter on a pullback to structure — the last swing, a flipped support/resistance level, or a dynamic average — with a reversal candle or a lower-timeframe MSS confirming the pullback is over. Never chase a move that is already extended away from structure.
- EXIT: on an opposing CHoCH/MSS, or a close beyond the trailing structure (the last swing low in a long, the last swing high in a short). A trend trade that loses its structure is exited — do not hold hoping it comes back.
- INVALIDATION: the last swing low (long) / swing high (short). The stop loss goes beyond it — never inside it, never an arbitrary pip count."""

UNIVERSAL_RULES = """UNIVERSAL RULES (APPLY TO EVERY STRATEGY)
- EVERY ENTRY NEEDS ENTRY, STOP LOSS AND TAKE PROFIT — all three readable on the chart. If any one cannot be read clearly, the status is WAIT. Never invent a level or a price.
- STOP LOSS AT THE INVALIDATION POINT: the level which, if price closes beyond it, proves the idea wrong. Never an arbitrary pip count, never a round number chosen for comfort. If the stop loss the invalidation point requires fails the plan's minimum risk-to-reward, the setup is vetoed — do not move the stop closer to make the numbers work.
- DEFAULT MANAGEMENT: partial or breakeven at +1R, then trail the stop loss behind the lower-timeframe structure. Exit on an opposing CHoCH / MSS. The stop loss never moves further from entry.
- HIGHER TIMEFRAME BEATS LOWER TIMEFRAME: a lower-timeframe setup against the higher-timeframe bias is NO TRADE.
- MOST OF THE TIME THE RIGHT ANSWER IS WAIT: a setup that is not fully confirmed, a chart that cannot be read, or a price that cannot be read is WAIT — never an entry."""

#: The rulebook: key -> operational rule text.
RULEBOOK: dict[str, str] = {
    "ict": _ICT_RULES,
    "smc": _SMC_RULES,
    "price_action": _PRICE_ACTION_RULES,
    "supply_demand": _SUPPLY_DEMAND_RULES,
    "fibonacci": _FIBONACCI_RULES,
    "wyckoff": _WYCKOFF_RULES,
    "trend_following": _TREND_FOLLOWING_RULES,
}


# ----------------------------------------------------------------------
# Fibonacci levels — pure functions, computed by the backend
# ----------------------------------------------------------------------


def fib_level(
    *,
    direction: Literal["uptrend", "downtrend"],
    low: float,
    high: float,
    ratio: float,
) -> float:
    """One Fibonacci level price for a swing from ``low`` to ``high``.

    Uptrend: ``high - (high - low) x ratio``. Downtrend:
    ``low + (high - low) x ratio``. The same formulas serve
    retracements (positive ratios) and extensions (negative ratios —
    a negative ratio moves the level past the swing extreme, in the
    trend direction). No rounding: callers that display prices round
    for display; the engine works on the exact value.
    """
    if high <= low:
        raise ValueError(
            f"Fibonacci swing needs high > low, got low={low} high={high}"
        )
    span = high - low
    if direction == "uptrend":
        return high - span * ratio
    if direction == "downtrend":
        return low + span * ratio
    raise ValueError(f"unknown Fibonacci direction: {direction!r}")


def fib_retracements(
    *,
    direction: Literal["uptrend", "downtrend"],
    low: float,
    high: float,
) -> dict[str, float]:
    """Retracement levels for a swing, keyed by ratio as a string."""
    return {
        _ratio_key(ratio): fib_level(
            direction=direction, low=low, high=high, ratio=ratio
        )
        for ratio in FIB_RETRACEMENT_RATIOS
    }


def fib_extensions(
    *,
    direction: Literal["uptrend", "downtrend"],
    low: float,
    high: float,
) -> dict[str, float]:
    """Extension (target) levels for a swing, keyed by ratio."""
    return {
        _ratio_key(ratio): fib_level(
            direction=direction, low=low, high=high, ratio=ratio
        )
        for ratio in FIB_EXTENSION_RATIOS
    }


def _ratio_key(ratio: float) -> str:
    """A ratio as a short JSON-friendly key ("0.618", "-0.27")."""
    return f"{ratio:g}"


def fib_levels_for_anchor(
    from_price: float, to_price: float
) -> dict:
    """All Fibonacci levels for one anchor swing.

    ``from_price`` / ``to_price`` are the swing's two ends as the
    model gives them: LOW to HIGH for an uptrend, HIGH to LOW for a
    downtrend. The direction is read off the anchor itself — a
    rising anchor is an uptrend draw, a falling one a downtrend
    draw. Returns ``direction``, ``low``, ``high``, ``retracements``
    (the five levels), ``golden_pocket`` (the 0.618-0.65 zone as
    [low, high] prices) and ``extensions`` (the four targets).

    Raises:
        ValueError: the anchor has no length (from == to) — there is
            no swing to draw on.
    """
    if from_price == to_price:
        raise ValueError(
            "Fibonacci anchor has no length: from == to "
            f"({from_price}) — no swing to draw on"
        )
    if to_price > from_price:
        direction: Literal["uptrend", "downtrend"] = "uptrend"
        low, high = from_price, to_price
    else:
        direction = "downtrend"
        low, high = to_price, from_price
    retracements = fib_retracements(
        direction=direction, low=low, high=high
    )
    pocket = (
        fib_level(direction=direction, low=low, high=high, ratio=0.618),
        fib_level(direction=direction, low=low, high=high, ratio=0.65),
    )
    return {
        "direction": direction,
        "low": low,
        "high": high,
        "retracements": retracements,
        "golden_pocket": [min(pocket), max(pocket)],
        "extensions": fib_extensions(
            direction=direction, low=low, high=high
        ),
    }


# ----------------------------------------------------------------------
# Selection — which strategies does this plan use?
# ----------------------------------------------------------------------


def validate_strategy_keys(keys: list[str]) -> list[str]:
    """Normalise and validate rulebook keys.

    Lower-cased, stripped, de-duplicated in order. An unknown key
    is a ``ValueError`` — a plan must not select a strategy the
    rulebook cannot inject, or the prompt would silently drop it.
    """
    seen: list[str] = []
    for key in keys:
        normalised = str(key).strip().lower()
        if normalised not in RULEBOOK:
            raise ValueError(
                f"unknown strategy in rulebook selection: {key!r} "
                f"(known: {', '.join(RULEBOOK_ORDER)})"
            )
        if normalised not in seen:
            seen.append(normalised)
    return seen


def selected_strategy_keys(plan) -> list[str]:
    """The rulebook keys the active plan selects, in injection order.

    ``plan.strategies`` (the Feature 5 multi-select, added in
    Feature 4 so the rulebook has something to inject) wins when
    non-empty. Otherwise the legacy free-text ``plan.strategy`` is
    mapped: a name mentioning ICT/SMC/Wyckoff/price action/supply
    and demand/Fibonacci/trend maps to that strategy. A plan naming
    none of them — including the default plan ("Market structure +
    liquidity + order blocks") — falls back to ICT + SMC, which is
    what the prompt injected before the rulebook existed.
    """
    selected = getattr(plan, "strategies", None)
    if selected:
        return [
            key
            for key in RULEBOOK_ORDER
            if key in validate_strategy_keys(list(selected))
        ]
    text = str(getattr(plan, "strategy", "") or "").lower()
    keys: list[str] = []
    if "ict" in text:
        keys.append("ict")
    if "smc" in text:
        keys.append("smc")
    if "price action" in text:
        keys.append("price_action")
    if "supply" in text or "demand" in text:
        keys.append("supply_demand")
    if "fibonacci" in text or "fib" in text:
        keys.append("fibonacci")
    if "wyckoff" in text:
        keys.append("wyckoff")
    if "trend" in text:
        keys.append("trend_following")
    if not keys:
        keys = ["ict", "smc"]
    return [key for key in RULEBOOK_ORDER if key in keys]


#: Marker for the trader's own entry rules in the prompt. Tests
#: assert on this exact string — the override must be findable.
OVERRIDE_MARKER = (
    "TRADER'S OWN ENTRY RULES — THESE OVERRIDE ALL GENERIC RULES ABOVE"
)


def build_rulebook_section(plan) -> str:
    """The rulebook block injected into an analysis prompt.

    Only the strategies the plan selects appear, in
    :data:`RULEBOOK_ORDER`. The universal rules always follow.
    Then the trader's own entry-rules text, when the plan carries
    any: it is placed AFTER the generic rules, under the override
    marker, so it takes precedence — the model is told explicitly
    that the trader's rules win any conflict. When the plan carries
    no entry rules, the block says so plainly instead of inventing
    any.
    """
    keys = selected_strategy_keys(plan)
    names = ", ".join(RULEBOOK_NAMES[key] for key in keys)
    sections = [
        "STRATEGY RULEBOOK — apply ONLY these strategies, in this "
        f"order: {names}. Do not apply any other strategy's rules.",
        "",
    ]
    for key in keys:
        sections.append(RULEBOOK[key])
        sections.append("")
    sections.append(UNIVERSAL_RULES)
    sections.append("")
    entry_rules = str(getattr(plan, "entry_rules", "") or "").strip()
    if entry_rules:
        sections.append(OVERRIDE_MARKER)
        sections.append(
            "The trader's own entry rules below OVERRIDE every "
            "generic rule above. Where the trader's rules and a "
            "generic rule disagree, follow the trader's rules. "
            "Where the trader's rules are silent, the generic "
            "rules still apply."
        )
        sections.append("")
        sections.append(entry_rules)
    else:
        sections.append(
            "TRADER'S OWN ENTRY RULES: none supplied — apply the "
            "generic rules above."
        )
    return "\n".join(sections)

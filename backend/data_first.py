"""Data-first analysis (Phase R4): deterministic facts outrank vision.

Order of truth, enforced in code for every analysis entry point
(screenshot, multi-timeframe, session frame, server worker):

1. Candles + structure-engine facts (this module's fact layer).
2. News + risk facts (calendar state, kill switch, daily loss,
   cost cap — recorded in the fact layer, enforced by guards).
3. AI chart reading (vision), validated against (1) here.
4. Second-model agreement (ensemble, downgrade-only, unchanged).
5. Hard guards (final veto, unchanged).

The vision model may never contradict or override engine facts.
A material conflict downgrades ENTER/GET_READY to WAIT and the
response carries both readings (``data_first.engine_reading`` vs
``data_first.ai_reading``) so the UI can show them side by side.

With no candle source the analysis is screenshot-only: lower
reliability, a visible banner flag, and a stricter confirmation
checklist must pass before ENTER stands.

Calibration (why some differences are non-blocking): the system
must not WAIT on everything. Lagging swing bias, premium/discount
position, a support/resistance level the lower-timeframe candles
do not show (it may be a higher-timeframe level), entry confluence
distance, and candle age without a screenshot timestamp to compare
against (weekends/holidays make wall-clock age meaningless) are
recorded as notes, not conflicts. Direction against measured bias,
claimed structure the engine does not see, levels far outside the
measured candle range, unreadable levels, symbol/timeframe
mismatch, and candles stale against the screenshot timestamp are
material: the model is contradicting measured data.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

# Level-agreement tolerance, as a multiple of ATR(14). Reuses the
# ensemble's 0.25 x ATR scale (analysis.ENSEMBLE_ATR_TOLERANCE_MULTIPLE)
# so "close to an engine level" means the same thing everywhere.
LEVEL_TOLERANCE_ATR_MULTIPLE = 0.25
# An ENTER (trade on now) whose entry sits further than this from
# the last closed price is not an entry at current price.
ENTRY_DISTANCE_ATR_MULTIPLE = 1.0
# Proposed levels may extend beyond the measured candle range,
# but not by more than this. Targets legitimately sit beyond the
# range (a 1:2 target is twice the stop distance away), so they
# get the wider extension; entry/stop must stay near measured data.
RANGE_EXTENSION_ATR_MULTIPLE = 3.0
TARGET_EXTENSION_ATR_MULTIPLE = 6.0
# Candles are stale against the screenshot when the last closed
# candle opened more than this many timeframe intervals before it.
STALE_INTERVALS = 2

_TIMEFRAME_MINUTES = {
    "1M": 1, "M1": 1, "5M": 5, "M5": 5, "15M": 15, "M15": 15,
    "30M": 30, "M30": 30, "1H": 60, "H1": 60, "4H": 240, "H4": 240,
    "1D": 1440, "D1": 1440, "1W": 10080, "W1": 10080,
}


def _norm_timeframe(value: str | None) -> str:
    text = (value or "").strip().upper()
    minutes = _TIMEFRAME_MINUTES.get(text)
    return f"{minutes}m" if minutes else text.lower()


def _norm_symbol(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def _parse_time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    # OANDA nanosecond timestamps: trim fractional seconds to 6.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


def build_fact_layer(
    structure: dict | None,
    *,
    source: str | None,
    news: dict | None = None,
    risk_facts: dict | None = None,
    reference_time: object = None,
) -> dict:
    """Typed deterministic facts from closed candles (order 1 + 2).

    ``structure`` is ``structure.analyse_structure`` output or None
    (screenshot-only). ``reference_time`` is the screenshot/frame
    timestamp freshness is judged against, when known.
    """
    risk = dict(risk_facts or {})
    if not structure:
        return {
            "mode": "screenshot_only",
            "reliability": "lower",
            "banner": "Screenshot-only — lower reliability",
            "source": None,
            "symbol": None,
            "timeframe": None,
            "candle_count": 0,
            "candles_start": None,
            "candles_end": None,
            "freshness": "no_candles",
            "current_price": None,
            "atr_14": None,
            "bias": None,
            "news": news,
            "risk": risk,
        }
    reference = _parse_time(reference_time)
    candles_end = _parse_time(structure.get("candles_end"))
    timeframe = structure.get("timeframe") or ""
    minutes = _TIMEFRAME_MINUTES.get(timeframe.strip().upper())
    freshness = "unknown"
    age_seconds = None
    if reference is not None and candles_end is not None:
        age_seconds = (reference - candles_end).total_seconds()
        if minutes and age_seconds > STALE_INTERVALS * minutes * 60:
            freshness = "stale"
        elif age_seconds < -((minutes or 15) * 60):
            freshness = "ahead_of_screenshot"
        else:
            freshness = "fresh"
    events = structure.get("bos_choch") or []
    dealing = structure.get("dealing_range") or {}
    swings = structure.get("swings") or {}
    return {
        "mode": "data_backed",
        "reliability": "data_backed",
        "banner": None,
        "source": source or structure.get("source"),
        "symbol": structure.get("symbol") or None,
        "timeframe": timeframe or None,
        "candle_count": structure.get("candle_count") or 0,
        "candles_start": structure.get("candles_start"),
        "candles_end": structure.get("candles_end"),
        "freshness": freshness,
        "candle_age_seconds": age_seconds,
        "current_price": _finite(structure.get("current_price")),
        "atr_14": _finite(structure.get("atr_14")),
        "bias": structure.get("bias"),
        "swing_bias": structure.get("swing_bias"),
        "last_break": events[-1] if events else None,
        "dealing_range": dealing or None,
        "position": dealing.get("position") if dealing else None,
        "candle_high": _finite(structure.get("candle_high")),
        "candle_low": _finite(structure.get("candle_low")),
        "swing_highs": swings.get("highs") or [],
        "swing_lows": swings.get("lows") or [],
        "fair_value_gaps": structure.get("fair_value_gaps") or [],
        "order_blocks": structure.get("order_blocks") or [],
        "liquidity_pools": structure.get("liquidity_pools") or [],
        "sweeps": structure.get("sweeps") or [],
        "bos_choch": events,
        "fibonacci": structure.get("fibonacci"),
        "timeframe_structures": structure.get("timeframe_structures"),
        "news": news,
        "risk": risk,
    }


def _engine_reading(facts: dict) -> dict:
    last = facts.get("last_break") or {}
    return {
        "source": facts.get("source"),
        "symbol": facts.get("symbol"),
        "timeframe": facts.get("timeframe"),
        "candle_count": facts.get("candle_count"),
        "candles_end": facts.get("candles_end"),
        "freshness": facts.get("freshness"),
        "current_price": facts.get("current_price"),
        "atr_14": facts.get("atr_14"),
        "bias": facts.get("bias"),
        "swing_bias": facts.get("swing_bias"),
        "last_break": (
            f"{last.get('kind')} {last.get('direction')} at "
            f"{last.get('level')}"
            if last else None
        ),
        "position": facts.get("position"),
        "open_fvgs": sum(
            1 for f in facts.get("fair_value_gaps", [])
            if f.get("status") == "open"
        ),
        "unmitigated_order_blocks": sum(
            1 for o in facts.get("order_blocks", [])
            if o.get("status") == "unmitigated"
        ),
        "sweeps": len(facts.get("sweeps", [])),
    }


def _ai_reading(structured) -> dict:
    trade = structured.trade
    return {
        "status": structured.status,
        "symbol": structured.symbol,
        "timeframe": structured.timeframe,
        "direction": structured.direction,
        "narrative": structured.narrative,
        "entry": trade.entry if trade else None,
        "stop_loss": trade.stop_loss if trade else None,
        "take_profits": list(trade.take_profits) if trade else [],
        "fact_disagreements": list(
            getattr(structured, "fact_disagreements", []) or []
        ),
    }


_CLAIM_PATTERNS = (
    ("bos", re.compile(r"\b(bos|break of structure|broke structure)\b", re.I)),
    ("choch", re.compile(
        r"\b(choch|change of character|mss|market structure shift)\b", re.I)),
    ("fvg", re.compile(r"\b(fvg|fair value gap)\b", re.I)),
    ("order_block", re.compile(r"\border block\b", re.I)),
    ("sweep", re.compile(r"\b(sweep|swept|liquidity grab)\b", re.I)),
)
_NEGATION = re.compile(r"\b(no|not|without|never|absent|missing)\b", re.I)


def _claimed(structured) -> set[str]:
    """Structure features the AI affirmatively claims to see."""
    texts = [structured.narrative or ""]
    for item in structured.checklist:
        if item.passed:
            texts.append(f"{item.rule} {item.evidence}")
    claimed: set[str] = set()
    for text in texts:
        for sentence in re.split(r"[.;\n]", text):
            if _NEGATION.search(sentence):
                continue
            for name, pattern in _CLAIM_PATTERNS:
                if pattern.search(sentence):
                    claimed.add(name)
    # Checklist rule keys are claims too (e.g. liquidity_sweep passed).
    for item in structured.checklist:
        if not item.passed:
            continue
        rule = item.rule.lower()
        if "sweep" in rule:
            claimed.add("sweep")
        if "structure_shift" in rule or "mss" in rule or "choch" in rule:
            claimed.add("choch")
        if "bos" in rule or "break_of_structure" in rule:
            claimed.add("bos")
        if "fvg" in rule or "fair_value" in rule:
            claimed.add("fvg")
        if "order_block" in rule:
            claimed.add("order_block")
    for level in structured.levels_to_draw:
        if level.kind == "order_block":
            claimed.add("order_block")
        if level.kind == "fair_value_gap":
            claimed.add("fvg")
    return claimed


def _engine_has(facts: dict, claim: str) -> bool:
    if claim == "bos":
        return any(e.get("kind") == "BOS" for e in facts["bos_choch"])
    if claim == "choch":
        # An MSS/CHoCH claim is satisfied by any measured structure
        # break: the engine labels the first against-trend break
        # CHoCH and continuation breaks BOS, and a shift into a new
        # trend shows as either. No break at all = not seen.
        return bool(facts["bos_choch"])
    if claim == "fvg":
        return bool(facts["fair_value_gaps"])
    if claim == "order_block":
        return bool(facts["order_blocks"])
    if claim == "sweep":
        return bool(facts["sweeps"])
    return True


def validate_against_facts(structured, facts: dict) -> dict:
    """Validate the AI reading against engine facts (order 3 vs 1).

    Returns conflicts (material), notes (non-blocking) and both
    readings. Only entry proposals (ENTER_*/GET_READY) can be
    blocked; WAIT/NO_SETUP/management readings are recorded, never
    upgraded, and conflicts are still reported for the UI.
    """
    conflicts: list[dict] = []
    notes: list[dict] = []

    def conflict(code, message, engine, ai):
        conflicts.append({
            "code": code, "material": True, "message": message,
            "engine": engine, "ai": ai,
        })

    def note(code, message):
        notes.append({"code": code, "material": False, "message": message})

    if facts["mode"] != "data_backed":
        return {
            "conflicts": [], "notes": [],
            "engine_reading": _engine_reading(facts),
            "ai_reading": _ai_reading(structured),
        }

    direction = {
        "ENTER_BUY": "BUY", "ENTER_SELL": "SELL",
    }.get(structured.status, structured.direction)
    atr = facts.get("atr_14")
    tolerance = (
        LEVEL_TOLERANCE_ATR_MULTIPLE * atr if atr else None
    )

    # Symbol / timeframe: facts for another chart prove nothing.
    if facts.get("symbol") and _norm_symbol(structured.symbol) != (
        _norm_symbol(facts["symbol"])
    ):
        conflict(
            "symbol_mismatch",
            f"AI read {structured.symbol} but measured candles are "
            f"{facts['symbol']}",
            facts["symbol"], structured.symbol,
        )
    if facts.get("timeframe") and _norm_timeframe(
        structured.timeframe
    ) != _norm_timeframe(facts["timeframe"]):
        conflict(
            "timeframe_mismatch",
            f"AI read {structured.timeframe} but measured candles are "
            f"{facts['timeframe']}",
            facts["timeframe"], structured.timeframe,
        )

    # Freshness against the screenshot timestamp.
    if facts.get("freshness") == "stale":
        conflict(
            "stale_candles",
            f"last closed candle {facts['candles_end']} is stale "
            f"against the screenshot ({facts['timeframe']} candles)",
            facts["candles_end"], structured.timeframe,
        )
    elif facts.get("freshness") == "ahead_of_screenshot":
        conflict(
            "candles_ahead_of_screenshot",
            "measured candles end after the screenshot timestamp — "
            "the screenshot and candles are not the same moment",
            facts["candles_end"], structured.timeframe,
        )

    # Direction vs measured bias.
    bias = (facts.get("bias") or "neutral").lower()
    if direction == "BUY" and bias == "bearish":
        conflict(
            "direction_vs_bias",
            "AI proposes BUY but measured structure bias is bearish",
            "bearish", "BUY",
        )
    if direction == "SELL" and bias == "bullish":
        conflict(
            "direction_vs_bias",
            "AI proposes SELL but measured structure bias is bullish",
            "bullish", "SELL",
        )
    if direction in ("BUY", "SELL") and bias == "neutral":
        note(
            "neutral_bias",
            "measured bias is neutral — no measured trend either way",
        )
    swing_bias = (facts.get("swing_bias") or "neutral").lower()
    if (
        direction == "BUY" and swing_bias == "bearish"
    ) or (direction == "SELL" and swing_bias == "bullish"):
        note(
            "swing_bias_lagging",
            f"lagging swing bias is {swing_bias} against the "
            f"{direction} proposal (break-driven bias leads)",
        )
    position = facts.get("position")
    if direction == "BUY" and position == "premium":
        note("premium_buy", "BUY proposed in premium of the dealing range")
    if direction == "SELL" and position == "discount":
        note("discount_sell", "SELL proposed in discount of the dealing range")

    # Claimed structure the engine does not see.
    for claim in sorted(_claimed(structured)):
        if not _engine_has(facts, claim):
            conflict(
                f"claimed_{claim}_not_measured",
                f"AI claims {claim.replace('_', ' ')} but the "
                "structure engine measures none in the closed candles",
                f"no {claim.replace('_', ' ')} measured",
                f"claims {claim.replace('_', ' ')}",
            )

    # Levels: unreadable, far from price, outside measured range.
    trade = structured.trade
    if structured.status in ("ENTER_BUY", "ENTER_SELL"):
        levels = {
            "entry": trade.entry if trade else None,
            "stop_loss": trade.stop_loss if trade else None,
            "take_profit": (
                trade.take_profits[0]
                if trade and trade.take_profits else None
            ),
        }
        for name, value in levels.items():
            if _finite(value) is None:
                conflict(
                    "unreadable_level",
                    f"AI proposes {structured.status} without a "
                    f"readable {name.replace('_', ' ')} level",
                    "level required", f"{name} missing",
                )
        entry = _finite(levels["entry"])
        current = facts.get("current_price")
        if entry is not None and current is not None and atr:
            distance = abs(entry - current)
            if distance > ENTRY_DISTANCE_ATR_MULTIPLE * atr:
                conflict(
                    "entry_far_from_price",
                    f"entry {entry} is {distance:.5f} from last "
                    f"closed price {current} (over "
                    f"{ENTRY_DISTANCE_ATR_MULTIPLE} x ATR) — not an "
                    "entry at current price",
                    current, entry,
                )
        high, low = facts.get("candle_high"), facts.get("candle_low")
        if high is not None and low is not None and atr:
            for name, value in levels.items():
                extension = (
                    TARGET_EXTENSION_ATR_MULTIPLE
                    if name == "take_profit"
                    else RANGE_EXTENSION_ATR_MULTIPLE
                ) * atr
                number = _finite(value)
                if number is None:
                    continue
                if number > high + extension or number < low - extension:
                    conflict(
                        "level_outside_candle_range",
                        f"{name.replace('_', ' ')} {number} is far "
                        f"outside the measured candle range "
                        f"{low}–{high}",
                        f"{low}–{high}", number,
                    )

    # Drawn zones must match measured zones within tolerance.
    if tolerance is not None:
        zones = {
            "order_block": facts["order_blocks"],
            "fair_value_gap": facts["fair_value_gaps"],
        }
        for level in structured.levels_to_draw:
            measured = zones.get(level.kind)
            if measured is None:
                if level.kind in ("support", "resistance"):
                    anchors = [
                        s["price"] for s in (
                            facts["swing_highs"] + facts["swing_lows"]
                        )
                    ] + [
                        p["level"] for p in facts["liquidity_pools"]
                    ]
                    if anchors and min(
                        abs(level.price - a) for a in anchors
                    ) > tolerance:
                        note(
                            "sr_level_not_measured",
                            f"{level.kind} {level.price} is not near a "
                            "measured swing/liquidity level on this "
                            "timeframe (may be a higher-timeframe level)",
                        )
                continue
            if not any(
                z["low"] - tolerance <= level.price <= z["high"] + tolerance
                for z in measured
            ):
                conflict(
                    f"claimed_{level.kind}_level_not_measured",
                    f"AI draws {level.kind.replace('_', ' ')} at "
                    f"{level.price} but no measured "
                    f"{level.kind.replace('_', ' ')} is within "
                    f"{LEVEL_TOLERANCE_ATR_MULTIPLE} x ATR of it",
                    "no measured zone there", level.price,
                )

    # The model reporting its own disagreement is a conflict signal:
    # it saw something the facts do not support.
    for item in getattr(structured, "fact_disagreements", []) or []:
        if str(item).strip():
            conflict(
                "model_reported_disagreement",
                f"AI reports disagreement with measured facts: {item}",
                "measured facts stand", str(item),
            )

    return {
        "conflicts": conflicts,
        "notes": notes,
        "engine_reading": _engine_reading(facts),
        "ai_reading": _ai_reading(structured),
    }


def screenshot_only_checklist(structured, plan) -> dict:
    """Stricter confirmation checklist for screenshot-only mode.

    ENTER stands only when every item passes: all plan entry
    conditions passed with evidence, no excluded condition present,
    complete levels including invalidation, nothing left in
    waiting_for, no warnings, and any reported timeframe bias
    aligned with the direction. Missing items are named.
    """
    direction = {
        "ENTER_BUY": "BUY", "ENTER_SELL": "SELL",
    }.get(structured.status, structured.direction)
    by_rule = {item.rule: item for item in structured.checklist}
    items: list[dict] = []

    def item(name, passed, detail=""):
        items.append({"item": name, "passed": bool(passed), "detail": detail})

    for condition in plan.entry_conditions:
        found = by_rule.get(condition)
        item(
            f"entry condition: {condition}",
            found is not None and found.passed
            and bool((found.evidence or "").strip()),
            "" if found is not None and found.passed
            and (found.evidence or "").strip()
            else "not passed with evidence on the screenshot",
        )
    for excluded in plan.excluded_conditions:
        found = by_rule.get(excluded)
        item(
            f"excluded condition absent: {excluded}",
            not (found is not None and found.passed),
            "excluded condition present" if found is not None
            and found.passed else "",
        )
    trade = structured.trade
    complete = bool(
        trade and _finite(trade.entry) is not None
        and _finite(trade.stop_loss) is not None
        and trade.take_profits
        and _finite(trade.take_profits[0]) is not None
        and _finite(trade.invalidation) is not None
    )
    item(
        "complete readable levels (entry, stop, target, invalidation)",
        complete,
        "" if complete else "a level is missing or unreadable",
    )
    item(
        "nothing left waiting for",
        not structured.waiting_for,
        "; ".join(structured.waiting_for),
    )
    item(
        "no warnings on the read",
        not structured.warnings,
        "; ".join(structured.warnings),
    )
    biases = [
        (b.bias or "").strip().lower()
        for b in structured.timeframe_bias
    ]
    aligned = all(
        ("bull" in b and direction == "BUY")
        or ("bear" in b and direction == "SELL")
        or ("bull" not in b and "bear" not in b)
        for b in biases
    )
    item(
        "reported timeframe bias aligned",
        aligned,
        "" if aligned else f"bias {biases} fights {direction}",
    )
    missing = [i["item"] for i in items if not i["passed"]]
    return {
        "items": items,
        "passed": not missing,
        "missing": missing,
    }

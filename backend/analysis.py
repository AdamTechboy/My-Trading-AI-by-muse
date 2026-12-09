"""Chart analysis (Phase 2): prompt, parsing, and rule evaluation.

The flow is:

1. :func:`build_vision_prompt` turns the trader's **active plan** into
   a prompt, so the model checks the trader's rules — not generic
   signals — using the ICT/SMC concepts in ``docs/STRATEGIES.md``.
2. The vision provider returns a JSON object, parsed strictly by
   :func:`parse_vision_reading`. Malformed output is a
   :class:`VisionParseError`, never a guessed verdict.
3. :func:`evaluate_reading` checks the model's checklist against the
   plan's entry conditions. Anything incomplete is NO TRADE.
4. The caller then passes proposed levels to the deterministic risk
   engine (``risk_engine.calculate_trade``) with the plan's minimum RR
   and maximum risk enforced. The engine's veto always wins.

No risk number is computed here. The model proposes levels; only the
engine validates them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from vision import VisionParseError

from models import TradingPlan
from risk_engine import calculate_trade


# ----------------------------------------------------------------------
# The model's structured output
# ----------------------------------------------------------------------


class VisionChecklistItem(BaseModel):
    """One rule the model checked on the chart."""

    rule: str
    passed: bool
    evidence: str = ""


class VisionZone(BaseModel):
    """A zone the model identified on the chart."""

    kind: str  # demand | supply | support | resistance | order_block | fair_value_gap
    label: str = ""
    price_low: float | None = None
    price_high: float | None = None


class VisionTimeframeBias(BaseModel):
    """The model's bias for one timeframe in a multi-timeframe read.

    ``bias`` is the model's own word for that timeframe's direction;
    it is reported verbatim, never computed here. The checklist and
    the deterministic engine still decide the verdict — a bias alone
    is never a trade.
    """

    timeframe: str
    bias: str = ""
    reason: str = ""


class VisionReading(BaseModel):
    """The model's structured reading of one chart screenshot."""

    instrument: str
    timeframe: str
    market_structure: str = ""
    zones: list[VisionZone] = Field(default_factory=list)
    checklist: list[VisionChecklistItem] = Field(default_factory=list)
    direction: Literal["BUY", "SELL", "NONE"]
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    confidence_note: str = ""
    # Per-timeframe bias, one entry per timeframe the model was
    # shown (Feature 2). Empty for a single-image read, where there
    # is only one timeframe to judge.
    timeframe_bias: list[VisionTimeframeBias] = Field(default_factory=list)


# ----------------------------------------------------------------------
# Prompt
# ----------------------------------------------------------------------

_OUTPUT_SCHEMA = """{
  "instrument": "e.g. EUR/USD",
  "timeframe": "e.g. 15M",
  "market_structure": "one sentence: trend and structure",
  "zones": [{"kind": "demand|supply|support|resistance|order_block|fair_value_gap", "label": "...", "price_low": 1.08, "price_high": 1.085}],
  "checklist": [{"rule": "<entry condition key>", "passed": true, "evidence": "what you saw on the chart"}],
  "direction": "BUY|SELL|NONE",
  "entry": 1.085,
  "stop_loss": 1.083,
  "take_profit": 1.089,
  "confidence_note": "one sentence on what is clear and what is uncertain"
}"""


def build_vision_prompt(plan: TradingPlan) -> str:
    """Build the chart-reading prompt from the trader's active plan.

    The model is told to check this plan's rules, one by one, using
    the ICT/SMC concepts from ``docs/STRATEGIES.md`` — and to return
    strict JSON only.
    """
    excluded = (
        ", ".join(plan.excluded_conditions)
        if plan.excluded_conditions
        else "none"
    )
    return f"""You are an expert chart reader for a personal trading assistant. You read ONE trading chart screenshot and check it against the trader's saved trading plan. You do NOT issue generic signals. You check the plan's rules, one by one.

TRADING PLAN
- Strategy: {plan.strategy}
- Style: {plan.trading_style.value} | Market: {plan.market.value} | Timeframes (higher first): {", ".join(plan.timeframes)}
- Entry conditions (ALL must be true for a trade): {", ".join(plan.entry_conditions)}
- Excluded conditions (any one true vetoes the setup): {excluded}
- Stop-loss rule: {plan.stop_loss_rule.value}
- Minimum risk-to-reward: 1:{plan.minimum_rr}
- Maximum account risk: {plan.max_account_risk_percent}%

WHAT TO CHECK (ICT / SMC concepts)
- Higher-timeframe bias: market structure direction, premium vs discount.
- Liquidity: pools above/below swing highs/lows, equal highs/lows.
- Liquidity sweep: price took the liquidity, then closed back.
- Market structure shift (MSS) / change of character (CHoCH): the first break of structure against the prior direction after a sweep.
- Displacement: a strong impulsive move with large-bodied candles and fair value gaps left behind. Weak overlapping moves are not displacement.
- Entry zone: retest/tap of the order block or fair value gap created by the displacement. If price never returns, there is no entry — do not chase.
- Invalidation: the level which, if price closes beyond it, proves the idea wrong. The stop loss goes beyond it.
- Fibonacci (confluence only): the 0.618-0.65 golden pocket may add confluence with an order block or fair value gap. It never creates a setup by itself and never moves the invalidation point.

RULES FOR YOUR ANSWER
- Return STRICT JSON ONLY — no markdown, no commentary, no text outside the JSON object.
- Give one checklist item per entry condition, using the condition key exactly as listed above for "rule". Add further checklist items only for the checks above.
- "direction" is "NONE" unless EVERY entry condition is true and the stop loss can sit beyond the invalidation point.
- Give entry, stop_loss and take_profit ONLY when direction is "BUY" or "SELL". Read the prices from the chart axes. If a level cannot be read clearly, direction must be "NONE" — never guess a price.
- Never invent a level, a price, or a condition you cannot see.

OUTPUT JSON (exact keys):
{_OUTPUT_SCHEMA}"""


# ----------------------------------------------------------------------
# Multi-timeframe prompt (Feature 2)
# ----------------------------------------------------------------------


@dataclass
class MultiTimeframeFrame:
    """One chart in a multi-timeframe call.

    ``timeframe`` is the chart's timeframe; ``age_seconds`` is how
    old the snapshot is (0 for the live frame); ``live`` marks the
    frame the trader's screen is showing right now — the entry
    timeframe the levels are read from.
    """

    timeframe: str
    age_seconds: float = 0.0
    live: bool = False


def frame_label(frame: MultiTimeframeFrame) -> str:
    """The label sent with one image so the model can tell it apart.

    "D1 — captured 45s ago" for a snapshot, "M15 — live frame" for
    the screen the trader is sharing right now.
    """
    if frame.live:
        return f"{frame.timeframe} — live frame"
    return (
        f"{frame.timeframe} — captured "
        f"{int(round(max(0.0, frame.age_seconds)))}s ago"
    )


_MULTI_OUTPUT_SCHEMA = """{
  "instrument": "e.g. EUR/USD",
  "timeframe": "the LIVE (entry) timeframe, e.g. 15M",
  "market_structure": "one sentence: trend and structure",
  "timeframe_bias": [{"timeframe": "D1", "bias": "bullish|bearish|neutral", "reason": "one short sentence per timeframe, in the order given"}],
  "zones": [{"kind": "demand|supply|support|resistance|order_block|fair_value_gap", "label": "...", "price_low": 1.08, "price_high": 1.085}],
  "checklist": [{"rule": "<entry condition key>", "passed": true, "evidence": "what you saw on the chart"}],
  "direction": "BUY|SELL|NONE",
  "entry": 1.085,
  "stop_loss": 1.083,
  "take_profit": 1.089,
  "confidence_note": "one sentence on what is clear and what is uncertain"
}"""


def build_multitimeframe_prompt(
    plan: TradingPlan, frames: list[MultiTimeframeFrame]
) -> str:
    """Build the top-down chart-reading prompt for several frames.

    ``frames`` must already be in the plan's timeframe order
    (highest first) — the caller sorts them; this function trusts
    that order and tells the model to read in exactly that order.
    The highest timeframe is read first and wins conflicts: a
    lower-timeframe setup against the higher-timeframe bias is not
    a trade. Each snapshot's age is stated, so a stale higher
    timeframe cannot silently outrank a fresh live frame — if a
    snapshot is too old to trust, the model must say so in its
    confidence note and, when in doubt, direction is "NONE".
    """
    frame_lines = "\n".join(
        f"- {frame_label(frame)}" for frame in frames
    )
    excluded = (
        ", ".join(plan.excluded_conditions)
        if plan.excluded_conditions
        else "none"
    )
    return f"""You are an expert chart reader for a personal trading assistant. You read SEVERAL charts of the same instrument, one per timeframe, top-down — highest timeframe first — and check them against the trader's saved trading plan. You do NOT issue generic signals. You check the plan's rules, one by one.

TRADING PLAN
- Strategy: {plan.strategy}
- Style: {plan.trading_style.value} | Market: {plan.market.value} | Timeframes (higher first): {", ".join(plan.timeframes)}
- Entry conditions (ALL must be true for a trade): {", ".join(plan.entry_conditions)}
- Excluded conditions (any one true vetoes the setup): {excluded}
- Stop-loss rule: {plan.stop_loss_rule.value}
- Minimum risk-to-reward: 1:{plan.minimum_rr}
- Maximum account risk: {plan.max_account_risk_percent}%

CHARTS, IN THE ORDER TO READ THEM (highest timeframe first):
{frame_lines}

TOP-DOWN RULES
- Read the charts in the order given, highest timeframe first. Give one "timeframe_bias" entry per chart, in that same order, with a short reason.
- The higher timeframe wins conflicts. If the higher timeframe is bearish and a lower timeframe looks bullish, the bias is bearish and a BUY is not a trade — unless every entry condition is still true on the higher timeframe as well. A lower-timeframe setup against the higher-timeframe bias is NO TRADE.
- Each snapshot's age is stated in its label. A snapshot is a picture of the past: if it is old enough that the structure may have changed, say so in "confidence_note" and do not treat it as current. When in doubt because a timeframe is stale, direction is "NONE".
- The entry, stop loss and take profit are read from the LIVE frame (the entry timeframe). The higher timeframes give bias and invalidation context only — never read entry levels off a higher timeframe.

WHAT TO CHECK (ICT / SMC concepts)
- Higher-timeframe bias: market structure direction, premium vs discount.
- Liquidity: pools above/below swing highs/lows, equal highs/lows.
- Liquidity sweep: price took the liquidity, then closed back.
- Market structure shift (MSS) / change of character (CHoCH): the first break of structure against the prior direction after a sweep.
- Displacement: a strong impulsive move with large-bodied candles and fair value gaps left behind. Weak overlapping moves are not displacement.
- Entry zone: retest/tap of the order block or fair value gap created by the displacement. If price never returns, there is no entry — do not chase.
- Invalidation: the level which, if price closes beyond it, proves the idea wrong. The stop loss goes beyond it.
- Fibonacci (confluence only): the 0.618-0.65 golden pocket may add confluence with an order block or fair value gap. It never creates a setup by itself and never moves the invalidation point.

RULES FOR YOUR ANSWER
- Return STRICT JSON ONLY — no markdown, no commentary, no text outside the JSON object.
- Give one checklist item per entry condition, using the condition key exactly as listed above for "rule". Add further checklist items only for the checks above.
- "direction" is "NONE" unless EVERY entry condition is true and the stop loss can sit beyond the invalidation point.
- Give entry, stop_loss and take_profit ONLY when direction is "BUY" or "SELL". Read the prices from the LIVE frame's axes. If a level cannot be read clearly, direction must be "NONE" — never guess a price.
- Never invent a level, a price, or a condition you cannot see.

OUTPUT JSON (exact keys):
{_MULTI_OUTPUT_SCHEMA}"""


# ----------------------------------------------------------------------
# Parsing
# ----------------------------------------------------------------------


def parse_vision_reading(raw: dict) -> VisionReading:
    """Validate the provider's parsed JSON as a VisionReading.

    Raises:
        VisionParseError: the object does not match the schema.
    """
    try:
        return VisionReading.model_validate(raw)
    except Exception as exc:
        raise VisionParseError(
            "vision model returned JSON that does not match the "
            f"required reading schema: {exc}"
        ) from exc


def parse_vision_text(text: str) -> VisionReading:
    """Parse a raw model reply (string) into a VisionReading.

    Kept for callers that already hold the model's text; the provider
    normally parses JSON itself.
    """
    try:
        parsed = json.loads(text.strip())
    except json.JSONDecodeError as exc:
        raise VisionParseError(
            "vision model returned output that is not valid JSON"
        ) from exc
    if not isinstance(parsed, dict):
        raise VisionParseError("vision model returned JSON that is not an object")
    return parse_vision_reading(parsed)


# ----------------------------------------------------------------------
# Rule evaluation
# ----------------------------------------------------------------------


def evaluate_reading(
    reading: VisionReading, plan: TradingPlan
) -> tuple[str, list[str]]:
    """Check the model's checklist against the plan's entry conditions.

    Returns ``(verdict, reasons)`` where verdict is "BUY", "SELL" or
    "NO TRADE". Reasons itemise every failed or missing rule. The
    engine's veto is applied afterwards by the caller — this function
    only judges the rules the model could see.
    """
    reasons: list[str] = []
    by_rule = {item.rule: item for item in reading.checklist}

    if reading.direction == "NONE":
        failed = [
            item for item in reading.checklist if not item.passed
        ]
        for item in failed:
            reasons.append(
                f"rule not met: {item.rule}"
                + (f" — {item.evidence}" if item.evidence else "")
            )
        if not failed:
            reasons.append(
                "the model found no tradable setup on this chart"
            )
        return "NO TRADE", reasons

    for condition in plan.entry_conditions:
        item = by_rule.get(condition)
        if item is None:
            reasons.append(f"no evidence for required condition: {condition}")
        elif not item.passed:
            reasons.append(
                f"rule not met: {condition}"
                + (f" — {item.evidence}" if item.evidence else "")
            )

    for excluded in plan.excluded_conditions:
        item = by_rule.get(excluded)
        if item is not None and item.passed:
            reasons.append(f"excluded condition present: {excluded}")

    if reasons:
        return "NO TRADE", reasons
    return reading.direction, []


# ----------------------------------------------------------------------
# Verdict + engine validation (shared by both analysis endpoints)
# ----------------------------------------------------------------------


def finalise_reading(
    reading: VisionReading,
    plan: TradingPlan,
    *,
    account_balance: float = 10000.0,
    risk_percent: float = 1.0,
    pip_size: float = 0.0001,
    pip_value_per_lot: float = 10.0,
) -> dict:
    """Turn a parsed reading into the final verdict and engine numbers.

    Shared by the single-image and multi-timeframe endpoints so both
    enforce exactly the same rules: the checklist decides the
    direction, then the deterministic risk engine validates the
    proposed levels under the plan's minimum RR and maximum risk.
    The engine's veto always wins — a vetoed setup returns
    ``levels: None`` and ``risk: None`` and is never presented as a
    valid trade. Returns ``verdict``, ``reasons``, ``levels``,
    ``risk`` and ``vetoes``. No risk number is computed anywhere
    else in this module.
    """
    verdict, reasons = evaluate_reading(reading, plan)
    levels: dict | None = None
    risk_numbers: dict | None = None
    vetoes: list[str] = []
    if verdict in ("BUY", "SELL"):
        direction = verdict
        if (
            reading.entry is None
            or reading.stop_loss is None
            or reading.take_profit is None
        ):
            reasons.append(
                f"the model proposed {direction} but did not give "
                "complete entry, stop loss and take profit levels"
            )
            verdict = "NO TRADE"
        else:
            result = calculate_trade(
                direction=direction,
                entry=reading.entry,
                stop_loss=reading.stop_loss,
                take_profit=reading.take_profit,
                account_balance=account_balance,
                risk_percent=risk_percent,
                min_rr=plan.minimum_rr,
                max_risk_percent=plan.max_account_risk_percent,
                pip_size=pip_size,
                pip_value_per_lot=pip_value_per_lot,
            )
            vetoes = list(result.vetoes)
            if not result.approved:
                # The engine's veto always wins over the model's proposal.
                verdict = "NO TRADE"
                reasons.extend(result.vetoes)
            else:
                levels = {
                    "entry": result.entry,
                    "stop_loss": result.stop_loss,
                    "take_profit": result.take_profit,
                }
                risk_numbers = {
                    "risk_pips": result.risk_pips,
                    "reward_pips": result.reward_pips,
                    "risk_reward_ratio": result.risk_reward_ratio,
                    "risk_amount": result.risk_amount,
                    "position_size_lots": result.position_size_lots,
                }
    return {
        "verdict": verdict,
        "reasons": reasons,
        "levels": levels,
        "risk": risk_numbers,
        "vetoes": vetoes,
    }

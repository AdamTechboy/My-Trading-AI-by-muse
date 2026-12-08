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
from typing import Literal

from pydantic import BaseModel, Field
from vision import VisionParseError

from models import TradingPlan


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

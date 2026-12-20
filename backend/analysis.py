"""Chart analysis (Phase 2, structured call in Feature 3): prompt,
parsing, and rule evaluation.

The flow is:

1. The prompt builders turn the trader's **active plan** into a
   prompt, so the model checks the trader's rules — not generic
   signals — using the strategy rulebook in ``rulebook.py``: only
   the strategies the plan selects are injected, and the trader's
   own entry-rules text overrides the generic rules (see
   ``docs/STRATEGIES.md``). The model answers with ONE forced tool
   call (:data:`STRUCTURED_ANALYSIS_TOOL`): a co-pilot status,
   per-timeframe bias, checklist, levels, a trade proposal, one
   spoken instruction, confidence and ``next_check_seconds``.
2. The tool-call arguments are parsed strictly by
   :func:`parse_structured_analysis`. Malformed output is a
   :class:`VisionParseError`, never a guessed verdict.
3. :func:`finalise_structured` converts the structured answer to the
   legacy reading, runs the per-rule checklist
   (:func:`evaluate_reading`) and the deterministic risk engine —
   then applies the hard guards (:func:`apply_hard_guards`): an
   ENTER call is downgraded to WAIT when the engine vetoes it, the
   higher timeframe fights it, levels are missing, or a daily limit
   is reached (STOP TRADING while a trade is open). The engine's
   veto always wins.

No risk number is computed here. The model proposes levels; only the
engine validates them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from vision import VisionParseError

from data_first import (
    build_fact_layer,
    screenshot_only_checklist,
    validate_against_facts,
)
from models import TradingPlan
from news_calendar import NewsGuardResult
from risk_engine import calculate_trade
from rulebook import build_rulebook_section, fib_levels_for_anchor


# ----------------------------------------------------------------------
# The model's structured output (Feature 3)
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
# The co-pilot's structured tool-call output (Feature 3)
#
# The model MUST answer with one call to the ``trading_analysis``
# tool below — never plain text. Every field is validated strictly
# (``extra="forbid"``): an unknown field, a bad enum value, a
# confidence outside 0–100 or a missing required key is a
# VisionParseError, which the endpoint turns into HTTP 502. A
# malformed answer is never a guessed verdict.
# ----------------------------------------------------------------------

#: The statuses the co-pilot may report. ENTER_* are the only ones
#: that can become a trade; everything else is waiting or managing.
ANALYSIS_STATUSES = (
    "NO_SETUP",
    "WAIT",
    "GET_READY",
    "ENTER_BUY",
    "ENTER_SELL",
    "HOLD",
    "MOVE_SL",
    "TAKE_PARTIAL",
    "EXIT",
    "STOP_TRADING",
)

#: Statuses that propose a new entry.
LAGOS_TZ = ZoneInfo("Africa/Lagos")

ENTRY_STATUSES = ("ENTER_BUY", "ENTER_SELL")

#: Statuses that manage an open trade (never a new entry).
MANAGEMENT_STATUSES = ("HOLD", "MOVE_SL", "TAKE_PARTIAL", "EXIT")


class LevelToDraw(BaseModel):
    """One level the trader should draw on the chart.

    ``kind`` names what the level is — e.g. support, resistance,
    order_block, fair_value_gap, demand, supply, entry, stop_loss,
    take_profit, invalidation. The AI gives prices to draw; it
    cannot draw on the chart itself.
    """

    model_config = ConfigDict(extra="forbid")

    label: str
    price: float
    kind: str


class FibAnchor(BaseModel):
    """The swing a Fibonacci retracement is drawn on.

    ``from`` / ``to`` are the swing's two ends (JSON keys ``"from"``
    and ``"to"`` — the Python attributes are ``from_`` / ``to_``
    because ``from`` is a keyword). Either end may be null when the
    model could only read one. ``note`` says which swing it is and
    why it anchors the fib.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: float | None = Field(default=None, alias="from")
    to_: float | None = Field(default=None, alias="to")
    note: str = ""


class TradeProposal(BaseModel):
    """The trade the model proposes, if it proposes one at all.

    ``None`` (the whole object) means no trade is proposed. A
    proposal with missing levels is not a trade — the hard guards
    downgrade it to WAIT rather than guessing the missing level.
    ``take_profits`` is the full target list (TP1 first); the
    deterministic engine validates TP1.
    """

    model_config = ConfigDict(extra="forbid")

    entry: float | None = None
    stop_loss: float | None = None
    take_profits: list[float] = Field(default_factory=list)
    invalidation: float | None = None


class StructuredAnalysis(BaseModel):
    """One forced tool-call answer from the co-pilot.

    ``status`` is the instruction; ``direction`` must agree with it
    (ENTER_BUY is BUY, ENTER_SELL is SELL, NO_SETUP / WAIT /
    GET_READY are NONE — enforced by the validator below).
    Management statuses carry the open trade's direction, or NONE.
    ``next_check_seconds`` is the model's own re-check interval;
    the backend clamps it to 5–900 (see
    :func:`clamp_next_check_seconds`) — it is never trusted raw.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal[
        "NO_SETUP",
        "WAIT",
        "GET_READY",
        "ENTER_BUY",
        "ENTER_SELL",
        "HOLD",
        "MOVE_SL",
        "TAKE_PARTIAL",
        "EXIT",
        "STOP_TRADING",
    ]
    symbol: str
    direction: Literal["BUY", "SELL", "NONE"]
    # The timeframe the model read (single image) or the live frame
    # (multi-timeframe — the endpoint overrides it with the live
    # timeframe). Non-empty: a reading that cannot say which chart
    # it read is not a reading.
    timeframe: str = Field(min_length=1)
    timeframe_bias: list[VisionTimeframeBias] = Field(default_factory=list)
    narrative: str = ""
    waiting_for: list[str] = Field(default_factory=list)
    checklist: list[VisionChecklistItem] = Field(default_factory=list)
    levels_to_draw: list[LevelToDraw] = Field(default_factory=list)
    fib_anchors: list[FibAnchor] = Field(default_factory=list)
    trade: TradeProposal | None = None
    management: str = ""
    # ONE short spoken instruction sentence — the trader hears this.
    spoken_instruction: str = Field(min_length=1)
    confidence: int = Field(ge=0, le=100)
    next_check_seconds: int | None = None
    warnings: list[str] = Field(default_factory=list)
    # Phase R4: explicit disagreement with the measured engine
    # facts in the prompt. Additive; absent in older answers.
    fact_disagreements: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _status_direction_consistent(self) -> "StructuredAnalysis":
        """The status and the direction must agree.

        An ENTER call with the wrong direction (or none) is a
        malformed answer, not a trade — it fails parsing (502)
        instead of reaching the guards.
        """
        if self.status == "ENTER_BUY" and self.direction != "BUY":
            raise ValueError(
                "status ENTER_BUY requires direction BUY, "
                f"got {self.direction!r}"
            )
        if self.status == "ENTER_SELL" and self.direction != "SELL":
            raise ValueError(
                "status ENTER_SELL requires direction SELL, "
                f"got {self.direction!r}"
            )
        if self.status in ("NO_SETUP", "WAIT", "GET_READY") and (
            self.direction != "NONE"
        ):
            raise ValueError(
                f"status {self.status} requires direction NONE, "
                f"got {self.direction!r}"
            )
        return self


def _tool_object(
    properties: dict, required: list[str]
) -> dict:
    """One strict JSON-schema object for the tool definition."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


#: The forced function call the vision provider must make. The
#: parameters mirror :class:`StructuredAnalysis` field for field —
#: the test suite asserts they stay in sync. ``trade`` is required
#: but nullable: the model must send ``"trade": null`` when it
#: proposes no trade, so a missing trade is an explicit statement,
#: not an omission.
STRUCTURED_ANALYSIS_TOOL = {
    "type": "function",
    "function": {
        "name": "trading_analysis",
        "description": (
            "Report the co-pilot's analysis of the chart(s) just "
            "shown: status, per-timeframe bias, checklist, levels "
            "to draw, Fibonacci anchors, a trade proposal if any, "
            "one spoken instruction, confidence and when to check "
            "again. Call this once and only once."
        ),
        "parameters": _tool_object(
            {
                "status": {
                    "type": "string",
                    "enum": list(ANALYSIS_STATUSES),
                },
                "symbol": {"type": "string"},
                "direction": {
                    "type": "string",
                    "enum": ["BUY", "SELL", "NONE"],
                },
                "timeframe": {"type": "string"},
                "timeframe_bias": {
                    "type": "array",
                    "items": _tool_object(
                        {
                            "timeframe": {"type": "string"},
                            "bias": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        ["timeframe", "bias", "reason"],
                    ),
                },
                "narrative": {"type": "string"},
                "waiting_for": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "checklist": {
                    "type": "array",
                    "items": _tool_object(
                        {
                            "rule": {"type": "string"},
                            "passed": {"type": "boolean"},
                            "evidence": {"type": "string"},
                        },
                        ["rule", "passed"],
                    ),
                },
                "levels_to_draw": {
                    "type": "array",
                    "items": _tool_object(
                        {
                            "label": {"type": "string"},
                            "price": {"type": "number"},
                            "kind": {"type": "string"},
                        },
                        ["label", "price", "kind"],
                    ),
                },
                "fib_anchors": {
                    "type": "array",
                    "items": _tool_object(
                        {
                            "from": {"type": ["number", "null"]},
                            "to": {"type": ["number", "null"]},
                            "note": {"type": "string"},
                        },
                        ["from", "to"],
                    ),
                },
                "trade": {
                    **_tool_object(
                        {
                            "entry": {"type": ["number", "null"]},
                            "stop_loss": {"type": ["number", "null"]},
                            "take_profits": {
                                "type": "array",
                                "items": {"type": "number"},
                            },
                            "invalidation": {"type": ["number", "null"]},
                        },
                        [],
                    ),
                    # Nullable: the model sends "trade": null when it
                    # proposes no trade. (Set after the spread: the
                    # helper's "type": "object" would win otherwise.)
                    "type": ["object", "null"],
                },
                "management": {"type": "string"},
                "spoken_instruction": {"type": "string"},
                "confidence": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 100,
                },
                "next_check_seconds": {
                    "type": ["integer", "null"],
                },
                "warnings": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "fact_disagreements": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            [
                "status",
                "symbol",
                "direction",
                "timeframe",
                "timeframe_bias",
                "narrative",
                "waiting_for",
                "checklist",
                "levels_to_draw",
                "fib_anchors",
                "trade",
                "management",
                "spoken_instruction",
                "confidence",
                "next_check_seconds",
                "warnings",
                "fact_disagreements",
            ],
        ),
    },
}


def clamp_next_check_seconds(value: int | None) -> int | None:
    """Clamp the model's re-check interval to the allowed 5–900s.

    Below 5 becomes 5, above 900 becomes 900. ``None`` stays
    ``None`` (the model gave no interval — the monitor falls back
    to its 20s/8s floors). Mirrors
    ``frontend/lib/screen-monitor.ts`` ``clampNextCheckSeconds``.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    return min(900, max(5, seconds))


def format_history_context(
    previous_instructions: list[dict],
    open_trade: dict | None,
) -> str:
    """Render the previous-instructions + open-trade block for a prompt.

    ``previous_instructions`` are the last 5 instruction entries,
    oldest first, each with ``instruction``, ``state`` and ``rule``.
    Returns "" when there is no history and no open trade — the
    caller omits the section entirely then.
    """
    if not previous_instructions and not open_trade:
        return ""
    lines = [
        "PREVIOUS INSTRUCTIONS (most recent last — stay consistent "
        "with them; do not flip-flop to a different status without "
        "a clear reason visible on the chart):"
    ]
    for entry in previous_instructions:
        lines.append(
            f"- [{entry.get('state', '')}] "
            f"{entry.get('instruction', '')} "
            f"(rule: {entry.get('rule', '')})"
        )
    if open_trade:
        lines.append(
            "OPEN TRADE: "
            f"{open_trade.get('direction', '?')} "
            f"entry {open_trade.get('entry', '?')}, "
            f"stop loss {open_trade.get('stop_loss', '?')}, "
            f"take profit {open_trade.get('take_profit', '?')}"
            + (
                f", invalidation "
                f"{open_trade.get('invalidation', '?')}"
                if open_trade.get("invalidation") is not None
                else ""
            )
            + ". Manage it — HOLD, MOVE_SL, TAKE_PARTIAL or EXIT. "
            "Never propose a second entry while it is open."
        )
    else:
        lines.append("OPEN TRADE: none — no trade is currently open.")
    return "\n".join(lines)


def day_totals(
    entries: list[dict],
    strategy_name: str,
    *,
    today: date | None = None,
) -> tuple[int, float]:
    """(closed trades today, net R today) for one strategy.

    From journal entries: only ``status == "closed"`` entries whose
    ``closed_at`` (falling back to ``created_at``) falls on today,
    matching ``strategy_name`` exactly. Net R is the sum of
    ``outcome_r`` — a losing day nets negative. This is what the
    hard guards compare against the plan's daily limits.

    The day boundary is **Africa/Lagos** (Step 6): the trader's
    day, not UTC's. A trade closed at 23:30 UTC is 00:30 Lagos
    the next day and counts tomorrow. Naive timestamps are read
    as UTC (that is how the journal writes them).
    """
    day = today or datetime.now(LAGOS_TZ).date()
    trades = 0
    net_r = 0.0
    for entry in entries:
        if entry.get("strategy_name") != strategy_name:
            continue
        if entry.get("status") != "closed":
            continue
        stamp = entry.get("closed_at") or entry.get("created_at") or ""
        try:
            when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when.astimezone(LAGOS_TZ).date() != day:
            continue
        trades += 1
        outcome = entry.get("outcome_r")
        if isinstance(outcome, (int, float)) and not isinstance(
            outcome, bool
        ):
            net_r += float(outcome)
    return trades, round(net_r, 2)

def daily_loss_status(
    plan: TradingPlan, daily_net_r: float
) -> dict:
    """Daily loss limit verdict (Step 6), deterministic.

    The limit is the plan's existing ``max_daily_loss_r``
    (default 2.0R, trader-configured on the plan editor — never
    silently invented here). Breached when today's net realised
    R (Africa/Lagos day, closed journal trades) is at or beyond
    ``-max_daily_loss_r``: exactly at the limit blocks.
    """
    breached = daily_net_r <= -plan.max_daily_loss_r
    return {
        "breached": breached,
        "daily_net_r": daily_net_r,
        "max_daily_loss_r": plan.max_daily_loss_r,
        "reason": (
            f"daily loss limit reached: net {daily_net_r:+.2f}R "
            f"today vs -{plan.max_daily_loss_r}R limit "
            "(Africa/Lagos day) — no new entries today"
            if breached else None
        ),
    }


# ----------------------------------------------------------------------
# Prompt
# ----------------------------------------------------------------------

_STRUCTURED_RULES = """ANSWER WITH ONE TOOL CALL
- Call the `trading_analysis` tool exactly once with the fields below. Do not return plain text, markdown or commentary.
- `status` is the instruction, in this order of preference:
  - NO_SETUP — no setup is forming at all.
  - WAIT — a setup is forming but is not fully confirmed, a level cannot be read clearly, or the chart is unreadable. Never invent a price.
  - GET_READY — every entry condition is true and the levels are readable, but the entry has not triggered yet (price has not reached the entry zone).
  - ENTER_BUY / ENTER_SELL — every entry condition is true, the levels are readable, and the trade is on now. `trade` must carry entry, stop loss, at least one take profit and the invalidation level.
  - HOLD / MOVE_SL / TAKE_PARTIAL / EXIT — ONLY when an open trade is listed above. Manage that trade: `trade` carries its current or updated levels (entry = the open entry, stop_loss = the stop loss you now recommend, take_profits = the remaining targets).
  - STOP_TRADING — the day is done (daily limits reached, or nothing left worth trading). Never propose an entry with this status.
- `direction` must agree with `status`: ENTER_BUY is BUY, ENTER_SELL is SELL, NO_SETUP / WAIT / GET_READY are NONE. Management statuses carry the open trade's direction, or NONE.
- `timeframe_bias`: one entry per chart shown, in the order given, with a short reason.
- `checklist`: one item per entry condition, using the condition key exactly as listed above for "rule". Add further checklist items only for the checks above.
- `levels_to_draw`: every level the trader should draw, each with a label, a price and a kind (support, resistance, order_block, fair_value_gap, demand, supply, entry, stop_loss, take_profit, invalidation). You give prices to draw — you cannot draw on the chart.
- `fib_anchors`: the swing each Fibonacci retracement is drawn on, as `from` / `to` prices and a note naming the swing. Give the ANCHOR only — the backend computes the retracement and extension levels from it, so never compute or invent level prices yourself. `from` is the swing's start, `to` its end: LOW to HIGH for an uptrend draw, HIGH to LOW for a downtrend draw, anchored to the swing that caused the latest BOS/displacement, using the wick extremes. Empty when no fib applies.
- `trade`: the proposed trade, or null when no trade is proposed. Give entry, stop_loss and take_profit ONLY when the status is ENTER_BUY or ENTER_SELL (or the updated levels for a management status). Read the prices from the chart axes. If a level cannot be read clearly, the status must be WAIT — never guess a price.
- `management`: what to do with an open trade, in plain words. Empty when no trade is open.
- `spoken_instruction`: ONE short sentence the trader hears, e.g. "Wait — the sweep has not happened yet." or "Buy EUR/USD now at 1.08500, stop 1.08300, target 1.08900."
- `confidence`: 0–100 — how sure you are of the status, given what is actually visible. It is NOT a win probability: never state a predicted win rate, success percentage or probability that a trade will win, in any field. Measured accuracy comes only from the app's scorecard of past calls.
- `next_check_seconds`: how many seconds until the next check (5–900). Short (5–30) while waiting for a trigger or managing a trade; longer (60–900) when nothing is happening.
- `warnings`: anything uncertain, unreadable or risky about this read. Empty when there is nothing to warn about.
- MEASURED FACTS ARE GROUND TRUTH (Phase R4): when a measured-structure block is present, those engine facts outrank your chart reading. Never contradict or override them, never invent a level that is in neither the facts nor the image, and report any disagreement between what you see and the measured facts explicitly in `fact_disagreements` (empty when you agree). A reported disagreement, or a proposal against the measured bias, becomes WAIT in the backend.
- When no measured structure block is present you are in screenshot-only mode (lower reliability): every entry condition must pass with evidence, levels including invalidation must be readable, and any warning or unmet condition means WAIT or GET_READY, never ENTER.
- `waiting_for`: the concrete events still needed before an entry (empty when entering or managing).
- Never invent a level, a price, or a condition you cannot see."""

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


def _plan_block(plan: TradingPlan) -> str:
    """The plan, as the model sees it — identical in both prompts."""
    excluded = (
        ", ".join(plan.excluded_conditions)
        if plan.excluded_conditions
        else "none"
    )
    return f"""TRADING PLAN
- Strategy: {plan.strategy}
- Style: {plan.trading_style.value} | Market: {plan.market.value} | Timeframes (higher first): {", ".join(plan.timeframes)}
- Entry conditions (ALL must be true for a trade): {", ".join(plan.entry_conditions)}
- Excluded conditions (any one true vetoes the setup): {excluded}
- Stop-loss rule: {plan.stop_loss_rule.value}
- Minimum risk-to-reward: 1:{plan.minimum_rr}
- Maximum account risk: {plan.max_account_risk_percent}%
- Maximum trades per day: {plan.max_trades_per_day}
- Maximum daily loss: {plan.max_daily_loss_r}R (net, closed trades)"""


def build_vision_prompt(
    plan: TradingPlan, *, history_text: str = "", structure_text: str = ""
) -> str:
    """Build the chart-reading prompt from the trader's active plan.

    The model is told to check this plan's rules, one by one, using
    the strategy rulebook (``rulebook.py`` — only the strategies the
    plan selects, plus the trader's own entry rules as an override)
    — and to answer with exactly one ``trading_analysis`` tool call.
    ``history_text`` (from :func:`format_history_context`) carries the
    previous 5 instructions and any open trade, so the model stays
    consistent instead of flip-flopping; empty when there is no history.
    ``structure_text`` (from :func:`structure.format_structure_for_prompt`)
    carries the measured market structure from MT5 candles as exact
    data; empty when no candles were supplied with the call.
    """
    history = f"\n\n{history_text}" if history_text else ""
    structure = (
        f"\n\n{structure_text}" if structure_text else
        "\n\nSCREENSHOT-ONLY MODE: no measured candle data is "
        "available for this read — lower reliability. The stricter "
        "confirmation checklist applies."
    )
    return f"""You are an expert chart reader for a personal trading assistant. You read ONE trading chart screenshot and check it against the trader's saved trading plan. You do NOT issue generic signals. You check the plan's rules, one by one.

{_plan_block(plan)}
{history}
{structure}

{build_rulebook_section(plan)}

{_STRUCTURED_RULES}"""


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


def build_multitimeframe_prompt(
    plan: TradingPlan,
    frames: list[MultiTimeframeFrame],
    *,
    history_text: str = "",
    structure_text: str = "",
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
    warnings and, when in doubt, the status is WAIT. The answer is
    one ``trading_analysis`` tool call, as in the single-image
    prompt; ``history_text`` carries the previous 5 instructions
    and any open trade. ``structure_text`` (from
    :func:`structure.format_structure_for_prompt`) carries the
    measured market structure from MT5 candles as exact data;
    empty when no candles were supplied with the call.
    """
    frame_lines = "\n".join(
        f"- {frame_label(frame)}" for frame in frames
    )
    history = f"\n\n{history_text}" if history_text else ""
    structure = (
        f"\n\n{structure_text}" if structure_text else
        "\n\nSCREENSHOT-ONLY MODE: no measured candle data is "
        "available for this read — lower reliability. The stricter "
        "confirmation checklist applies."
    )
    return f"""You are an expert chart reader for a personal trading assistant. You read SEVERAL charts of the same instrument, one per timeframe, top-down — highest timeframe first — and check them against the trader's saved trading plan. You do NOT issue generic signals. You check the plan's rules, one by one.

{_plan_block(plan)}
{history}
{structure}

CHARTS, IN THE ORDER TO READ THEM (highest timeframe first):
{frame_lines}

TOP-DOWN RULES
- Read the charts in the order given, highest timeframe first. Give one "timeframe_bias" entry per chart, in that same order, with a short reason.
- The higher timeframe wins conflicts. If the higher timeframe is bearish and a lower timeframe looks bullish, the bias is bearish and a BUY is not a trade — unless every entry condition is still true on the higher timeframe as well. A lower-timeframe setup against the higher-timeframe bias is NO TRADE.
- Each snapshot's age is stated in its label. A snapshot is a picture of the past: if it is old enough that the structure may have changed, say so in "warnings" and do not treat it as current. When in doubt because a timeframe is stale, the status is WAIT.
- The entry, stop loss and take profit are read from the LIVE frame (the entry timeframe). The higher timeframes give bias and invalidation context only — never read entry levels off a higher timeframe.

{build_rulebook_section(plan)}

{_STRUCTURED_RULES}"""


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


def parse_structured_analysis(raw: dict) -> StructuredAnalysis:
    """Validate the tool-call arguments as a StructuredAnalysis.

    Strict: unknown fields, bad enum values, a status/direction
    mismatch, a confidence outside 0–100 or a missing required key
    all raise :class:`VisionParseError` — the endpoint turns that
    into HTTP 502. A malformed answer is never a guessed verdict.
    """
    if not isinstance(raw, dict):
        raise VisionParseError(
            "vision model returned structured output that is not an object"
        )
    try:
        return StructuredAnalysis.model_validate(raw)
    except Exception as exc:
        raise VisionParseError(
            "vision model returned structured output that does not "
            f"match the required analysis schema: {exc}"
        ) from exc


# ----------------------------------------------------------------------
# Hard guards (Feature 3, brief rule 2)
#
# These run after EVERY AI answer and override it. They are the
# backend enforcement the multi-timeframe prompt only asked the
# model for in Feature 2: a lower-timeframe setup against the
# higher-timeframe bias is NO TRADE, and an ENTER call is
# downgraded to WAIT whenever the engine vetoes it, levels are
# missing, or a daily limit is reached — STOP TRADING while a
# trade is open. The engine's veto always wins.
# ----------------------------------------------------------------------

_ZONE_KINDS = frozenset(
    {
        "demand",
        "supply",
        "support",
        "resistance",
        "order_block",
        "fair_value_gap",
    }
)


def _normalise_bias(bias: str | None) -> str:
    """Reduce the model's free-form bias word to one of four values."""
    text = (bias or "").strip().lower()
    if "conflict" in text:
        return "conflicting"
    if "bear" in text:
        return "bearish"
    if "bull" in text:
        return "bullish"
    return "neutral"


def _htf_conflicts(
    direction: str, highest_bias: str | None
) -> bool:
    """True when the highest timeframe's bias fights the direction."""
    bias = _normalise_bias(highest_bias)
    if bias == "conflicting":
        return True
    if bias == "bearish" and direction == "BUY":
        return True
    if bias == "bullish" and direction == "SELL":
        return True
    return False


def _highest_bias(
    structured: StructuredAnalysis, plan: TradingPlan
) -> str | None:
    """The bias of the highest timeframe in the plan's order.

    The prompt asks for one bias entry per timeframe in plan order,
    so the highest timeframe is the entry for ``plan.timeframes[0]``;
    fall back to the first entry when the model did not label it.
    """
    if not structured.timeframe_bias:
        return None
    for item in structured.timeframe_bias:
        if item.timeframe == plan.timeframes[0]:
            return item.bias
    return structured.timeframe_bias[0].bias


def apply_hard_guards(
    *,
    status: str,
    direction: str,
    engine_approved: bool,
    highest_bias: str | None,
    trades_today: int,
    daily_net_r: float,
    plan: TradingPlan,
    open_trade: dict | None,
    news: NewsGuardResult | None = None,
    kill_switch_reason: str | None = None,
) -> tuple[str, list[str]]:
    """Override the model's status wherever a guard fires.

    Returns ``(status, guard_reasons)``. ``engine_approved`` is
    False when the checklist or the risk engine refused the setup
    (missing levels, failed rule, wrong-side SL/TP, RR below the
    plan minimum). Daily limits come from the caller's counts:
    ``trades_today`` against ``plan.max_trades_per_day`` and
    ``daily_net_r`` against ``plan.max_daily_loss_r``.

    Precedence: a daily limit with an open trade wins as
    STOP_TRADING (the trade is managed, no new entry); any other
    fired guard downgrades an ENTER call to WAIT. Management
    statuses with no open trade are incoherent — WAIT. A status
    the guards do not touch comes back unchanged.

    News guard (Step 3): ``news`` is the deterministic calendar
    verdict for the instrument. A blocked result (blackout, or
    calendar data unavailable — fail closed) downgrades ENTER
    to WAIT with the event named; with an open trade it adds a
    warning only, never a forced exit. It composes with the
    other guards and only ever downgrades — a WAIT is never
    upgraded. ``news=None`` means the caller did not evaluate
    the calendar (unit tests of the other guards); production
    callers in main.py always evaluate it.
    """
    reasons: list[str] = []
    final = status

    # Kill switch (Step 6): blocks ENTER and GET_READY outright as
    # STOP_TRADING. Management statuses for an open trade are
    # untouched — the switch never abandons a live position.
    if kill_switch_reason and status in (*ENTRY_STATUSES, "GET_READY"):
        reasons.append(f"guard: {kill_switch_reason}")
        final = "STOP_TRADING"

    if direction in ("BUY", "SELL") and _htf_conflicts(
        direction, highest_bias
    ):
        reasons.append(
            "guard: higher timeframe bias "
            f"({highest_bias}) conflicts with a {direction} setup "
            "— the higher timeframe wins"
        )

    if not engine_approved and status in ENTRY_STATUSES:
        reasons.append(
            f"guard: {status} downgraded to WAIT — the setup was "
            "not approved (checklist or risk engine veto)"
        )

    trade_limit = trades_today >= plan.max_trades_per_day
    loss_limit = daily_net_r <= -plan.max_daily_loss_r
    if trade_limit or loss_limit:
        detail = (
            f"daily limit reached ({trades_today}/"
            f"{plan.max_trades_per_day} trades"
            + (
                f", net {daily_net_r:+.2f}R vs "
                f"-{plan.max_daily_loss_r}R limit"
                if loss_limit
                else ""
            )
            + ")"
        )
        if open_trade is not None:
            if status not in ("EXIT", "NO_SETUP"):
                reasons.append(
                    f"guard: {detail} — managing the open trade "
                    "only, no new entries"
                )
                final = "STOP_TRADING"
        elif status in (*ENTRY_STATUSES, "GET_READY"):
            # GET_READY is downgraded too (documented Step 6): at
            # the daily limit there is nothing to get ready for.
            reasons.append(f"guard: {detail} — no new entries today")
            if final != "STOP_TRADING":
                final = "WAIT"

    if news is not None and news.blocked:
        if open_trade is not None:
            if news.warning:
                reasons.append(f"guard: {news.warning}")
        elif status in ENTRY_STATUSES:
            reasons.append(
                f"guard: {status} downgraded to WAIT — "
                f"{news.block_reason()}"
            )
            if final in ENTRY_STATUSES:
                final = "WAIT"
        elif status == "GET_READY":
            # Not an entry: keep GET_READY, name the blackout so
            # the trader knows entry will be blocked.
            reasons.append(f"guard: {news.block_reason()}")

    if final in MANAGEMENT_STATUSES and open_trade is None:
        reasons.append(
            f"guard: {final} with no open trade — nothing to manage"
        )
        final = "WAIT"

    if reasons and final == status and status in ENTRY_STATUSES:
        # (final == status excludes the kill-switch STOP_TRADING)
        # A guard fired (HTF conflict) but nothing above moved the
        # status yet: an ENTER call against the higher timeframe is
        # WAIT, not an entry.
        final = "WAIT"

    return final, reasons


def compute_fib_levels(
    anchors: list[FibAnchor],
) -> list[dict]:
    """Compute Fibonacci levels from the model's anchors — backend-side.

    The model gives only the anchor swing (``from`` / ``to``); the
    levels are computed here with the rulebook formulas, never
    invented by the model. An anchor with a missing end is skipped
    (the model could only read one end — not enough to draw on); a
    zero-length anchor is skipped too. Each computed entry carries
    the anchor's note so the trader can see which swing it is.
    """
    computed: list[dict] = []
    for anchor in anchors:
        if anchor.from_ is None or anchor.to_ is None:
            continue
        try:
            levels = fib_levels_for_anchor(anchor.from_, anchor.to_)
        except ValueError:
            continue
        levels["note"] = anchor.note
        computed.append(levels)
    return computed


def finalise_structured(
    structured: StructuredAnalysis,
    plan: TradingPlan,
    *,
    account_balance: float = 10000.0,
    risk_percent: float = 1.0,
    pip_size: float = 0.0001,
    pip_value_per_lot: float = 10.0,
    trades_today: int = 0,
    daily_net_r: float = 0.0,
    open_trade: dict | None = None,
    news: NewsGuardResult | None = None,
    kill_switch_reason: str | None = None,
    structure_result: dict | None = None,
    structure_source: str | None = None,
    reference_time: object = None,
    cost_cap_usd: float | None = None,
) -> dict:
    """Turn a structured answer into the final verdict and numbers.

    Phase R4 data-first: ``structure_result`` (measured closed
    candles) is order-of-truth (1); news/risk facts are (2); the
    AI reading (3) is validated against the facts in
    ``data_first`` and a material conflict downgrades
    ENTER/GET_READY to WAIT with both readings returned. No
    structure means screenshot-only mode: lower reliability and
    the stricter confirmation checklist. Ensemble (4) runs in the
    caller after this; hard guards (5) below remain final veto.

    Shared by the single-image and multi-timeframe endpoints so both
    enforce exactly the same rules. The structured answer is first
    converted to the legacy reading — ENTER_BUY/ENTER_SELL become
    BUY/SELL, everything else becomes direction NONE — and run
    through the checklist plus the deterministic engine
    (:func:`finalise_reading`). Then the hard guards override the
    status. The engine's veto always wins: a vetoed setup returns
    ``verdict: "NO TRADE"``, ``levels: None``, ``risk: None`` and
    is never presented as a valid trade. Fibonacci levels are
    computed from the answer's anchors by :func:`compute_fib_levels`
    — the model gives the swing, the backend gives the prices.

    Returns ``status`` (after guards), ``verdict`` (BUY/SELL only
    for a surviving ENTER call, else NO TRADE), ``reasons``,
    ``levels``, ``risk``, ``vetoes``, ``next_check_seconds``
    (clamped 5–900), ``fib_levels`` (backend-computed from the
    anchors) and the converted ``reading`` for the caller to record
    and respond with.
    """
    direction = {
        "ENTER_BUY": "BUY",
        "ENTER_SELL": "SELL",
    }.get(structured.status, "NONE")
    trade = structured.trade
    reading = VisionReading(
        instrument=structured.symbol,
        timeframe=structured.timeframe,
        market_structure=structured.narrative,
        zones=[
            VisionZone(
                kind=item.kind,
                label=item.label,
                price_low=item.price,
                price_high=item.price,
            )
            for item in structured.levels_to_draw
            if item.kind in _ZONE_KINDS
        ],
        checklist=structured.checklist,
        direction=direction,  # type: ignore[arg-type]
        entry=trade.entry if trade else None,
        stop_loss=trade.stop_loss if trade else None,
        take_profit=(
            trade.take_profits[0]
            if trade and trade.take_profits
            else None
        ),
        confidence_note=structured.narrative,
        timeframe_bias=structured.timeframe_bias,
    )
    final = finalise_reading(
        reading,
        plan,
        account_balance=account_balance,
        risk_percent=risk_percent,
        pip_size=pip_size,
        pip_value_per_lot=pip_value_per_lot,
    )
    engine_approved = (
        final["verdict"] in ("BUY", "SELL")
        and final["levels"] is not None
    )
    status, guard_reasons = apply_hard_guards(
        status=structured.status,
        direction=direction,
        engine_approved=engine_approved,
        highest_bias=_highest_bias(structured, plan),
        trades_today=trades_today,
        daily_net_r=daily_net_r,
        plan=plan,
        open_trade=open_trade,
        news=news,
        kill_switch_reason=kill_switch_reason,
    )
    # Reasons are status-aware: the legacy checklist reasons
    # describe why there is no *new* entry, which is noise when the
    # answer is a management instruction or "get ready".
    if status in (*MANAGEMENT_STATUSES, "EXIT"):
        reasons = list(guard_reasons)
    elif status == "STOP_TRADING":
        reasons = list(guard_reasons) or [
            "STOP TRADING called by the analysis"
        ]
    elif status == "GET_READY":
        reasons = [
            f"waiting for: {item}" for item in structured.waiting_for
        ] + guard_reasons
        if not reasons:
            reasons = list(final["reasons"])
    else:
        reasons = list(final["reasons"]) + guard_reasons
    # Phase R4: validate the AI reading against measured facts.
    facts = build_fact_layer(
        structure_result,
        source=structure_source,
        news=news.to_dict() if news is not None else None,
        risk_facts={
            "kill_switch": kill_switch_reason,
            "trades_today": trades_today,
            "daily_net_r": daily_net_r,
            "max_daily_loss_r": plan.max_daily_loss_r,
            "ai_daily_cost_cap_usd": cost_cap_usd,
        },
        reference_time=reference_time,
    )
    validation = validate_against_facts(structured, facts)
    conflicts = validation["conflicts"]
    screenshot_checklist = None
    data_first_reasons: list[str] = []
    if facts["mode"] == "screenshot_only":
        screenshot_checklist = screenshot_only_checklist(structured, plan)
        if status in ENTRY_STATUSES and not screenshot_checklist["passed"]:
            soft = {
                "nothing left waiting for",
                "no warnings on the read",
                "reported timeframe bias aligned",
            }
            missing = screenshot_checklist["missing"]
            status = (
                "GET_READY" if set(missing) <= soft else "WAIT"
            )
            data_first_reasons.append(
                "screenshot-only stricter checklist not passed — "
                "missing: " + "; ".join(missing)
            )
    elif conflicts and status in (*ENTRY_STATUSES, "GET_READY"):
        status = "WAIT"
        data_first_reasons.extend(
            f"data-first conflict: {c['message']}" for c in conflicts
        )
    elif conflicts and status in MANAGEMENT_STATUSES:
        # Never abandon an open trade over a reading conflict;
        # surface it as a warning on the management instruction.
        data_first_reasons.extend(
            f"data-first warning: {c['message']}" for c in conflicts
        )
    if data_first_reasons:
        reasons = data_first_reasons + [
            r for r in reasons if r not in data_first_reasons
        ]
    data_first = {
        "mode": facts["mode"],
        "reliability": facts["reliability"],
        "banner": facts["banner"],
        "order_of_truth": [
            "candles_structure_facts",
            "news_risk_facts",
            "ai_chart_reading",
            "second_model_agreement",
            "guards",
        ],
        "facts": {
            key: facts.get(key)
            for key in (
                "source", "symbol", "timeframe", "candle_count",
                "candles_start", "candles_end", "freshness",
                "candle_age_seconds", "current_price", "atr_14",
                "bias", "swing_bias", "position", "news", "risk",
            )
        },
        "conflicts": conflicts,
        "notes": validation["notes"],
        "engine_reading": validation["engine_reading"],
        "ai_reading": validation["ai_reading"],
        "screenshot_checklist": screenshot_checklist,
    }
    verdict = (
        final["verdict"]
        if status in ENTRY_STATUSES and engine_approved
        else "NO TRADE"
    )
    return {
        "status": status,
        "verdict": verdict,
        "direction": direction,
        "reasons": reasons,
        "levels": final["levels"] if verdict in ("BUY", "SELL") else None,
        "risk": final["risk"] if verdict in ("BUY", "SELL") else None,
        "vetoes": final["vetoes"],
        "next_check_seconds": clamp_next_check_seconds(
            structured.next_check_seconds
        ),
        "fib_levels": compute_fib_levels(structured.fib_anchors),
        "news": news.to_dict() if news is not None else None,
        "data_first": data_first,
        "reading": reading,
    }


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


# ----------------------------------------------------------------------
# Multi-model second opinion (Step 4)
#
# When a second provider is configured, an ENTER call only stands
# when BOTH models agree: same direction, and entry / stop / target
# within tolerance (default 0.25 x ATR). The ATR is measured
# deterministically from candles by the structure engine
# (structure.analyse_structure -> atr_14, from MT5 bridge or OANDA
# feed candles) — never AI-invented. When no candles were available
# (screenshots only) the documented deterministic fallback tolerance
# is 0.25 x the primary proposal's risk distance |entry - stop|.
# Disagreement, a missing level, or the second model proposing no
# entry all downgrade to WAIT ("models disagree"); the ensemble
# only ever downgrades — deterministic guards, the engine veto and
# the news guard override both models, and agreement can never
# upgrade a guard-blocked WAIT to ENTER (the caller runs the guards
# first and only asks the second model when the guarded status is
# still ENTER_* or GET_READY).
# ----------------------------------------------------------------------

#: Default level-agreement tolerance, as a multiple of ATR.
ENSEMBLE_ATR_TOLERANCE_MULTIPLE = 0.25


def _proposal_levels(
    structured: StructuredAnalysis,
) -> dict[str, float | None]:
    trade = structured.trade
    return {
        "entry": trade.entry if trade else None,
        "stop_loss": trade.stop_loss if trade else None,
        "take_profit": (
            trade.take_profits[0]
            if trade and trade.take_profits
            else None
        ),
    }


def ensemble_tolerance(
    primary: StructuredAnalysis,
    atr: float | None,
) -> tuple[float | None, str]:
    """(tolerance, basis) for level agreement.

    Basis ``atr``: 0.25 x ATR measured from structure/feed candles.
    Basis ``risk_distance_fallback``: no ATR available, so 0.25 x
    the primary |entry - stop| risk distance. ``(None, "none")``
    when neither exists (primary gave no usable levels) — levels
    then cannot be shown to agree.
    """
    if atr is not None and atr > 0:
        return ENSEMBLE_ATR_TOLERANCE_MULTIPLE * atr, "atr"
    levels = _proposal_levels(primary)
    entry, stop = levels["entry"], levels["stop_loss"]
    if entry is not None and stop is not None and entry != stop:
        return (
            ENSEMBLE_ATR_TOLERANCE_MULTIPLE * abs(entry - stop),
            "risk_distance_fallback",
        )
    return None, "none"


def compare_second_opinion(
    primary: StructuredAnalysis,
    second: StructuredAnalysis,
    *,
    atr: float | None = None,
) -> dict:
    """Compare the second model's reading against the primary's.

    Returns ``{agreed, reason, tolerance, tolerance_basis, atr,
    primary: {...}, second: {...}}``. ``agreed`` is True only when
    the primary's ENTER (or GET_READY) is confirmed:

    * ENTER_*: second must propose the same ENTER direction with
      entry/stop/target each within tolerance of the primary's.
    * GET_READY: second must also see a forming setup (GET_READY,
      or ENTER in a direction the levels confirm within tolerance
      when both gave levels) — it never upgrades GET_READY to
      ENTER; the primary's status stands.
    """
    tolerance, basis = ensemble_tolerance(primary, atr)
    primary_levels = _proposal_levels(primary)
    second_levels = _proposal_levels(second)
    result = {
        "agreed": False,
        "reason": "",
        "tolerance": tolerance,
        "tolerance_basis": basis,
        "atr": atr,
        "primary": {
            "status": primary.status,
            "direction": primary.direction,
            "levels": primary_levels,
        },
        "second": {
            "status": second.status,
            "direction": second.direction,
            "levels": second_levels,
        },
    }

    def disagree(detail: str) -> dict:
        result["reason"] = f"models disagree — {detail}"
        return result

    if primary.status in ENTRY_STATUSES:
        if second.status != primary.status:
            return disagree(
                f"primary proposed {primary.status}, second model "
                f"said {second.status}"
            )
        if second.direction != primary.direction:
            return disagree(
                f"primary direction {primary.direction}, second "
                f"model direction {second.direction}"
            )
        if tolerance is None:
            return disagree(
                "no ATR and no usable primary levels, so level "
                "agreement cannot be shown"
            )
        for field_name in ("entry", "stop_loss", "take_profit"):
            first = primary_levels[field_name]
            other = second_levels[field_name]
            if first is None or other is None:
                return disagree(
                    f"{field_name} missing from one model's proposal"
                )
            if abs(first - other) > tolerance:
                return disagree(
                    f"{field_name} differs by {abs(first - other):.5f}, "
                    f"more than the tolerance {tolerance:.5f} "
                    f"({basis})"
                )
        result["agreed"] = True
        result["reason"] = (
            "both models agree on direction and levels within "
            f"tolerance {tolerance:.5f} ({basis})"
        )
        return result

    if primary.status == "GET_READY":
        if second.status == "GET_READY":
            result["agreed"] = True
            result["reason"] = "both models say GET_READY"
            return result
        if second.status in ENTRY_STATUSES:
            # Confirmation the setup is real, but the primary has
            # not triggered: GET_READY stands, never upgraded.
            result["agreed"] = True
            result["reason"] = (
                f"second model proposed {second.status} while the "
                "primary is GET_READY — GET_READY stands, the "
                "ensemble never upgrades"
            )
            return result
        return disagree(
            f"primary proposed GET_READY, second model said "
            f"{second.status}"
        )

    # Caller only asks for a second opinion on ENTER/GET_READY;
    # anything else is not confirmable here.
    return disagree(
        f"primary status {primary.status} is not an entry proposal"
    )

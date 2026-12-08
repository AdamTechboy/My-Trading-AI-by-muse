"""Grounded voice command handler (Phase 5).

The assistant's reply to a voice turn comes from this module — not
from a free-form model, and never invented. Every reply is built
from live state: the linked monitoring session, its plan, and the
linked trade plan. The transcript is matched against the known
commands in ``docs/VOICE.md``:

* "what are you seeing?" — bias, key levels, loop state
* "why no trade?" — the current veto reason(s), in plain language
* "what are you waiting for?" — the missing condition(s)
* "explain the setup" — the per-rule checklist
* "pause monitoring" / "resume monitoring" — loop control
* "log this trade" / "mark exit" — journal actions

Unknown speech gets a plain "I didn't understand that" — never an
invented answer.

SAFETY RULE, enforced here before anything else: the assistant must
NEVER accept a voice command that increases risk ("widen my stop",
"double my size", "enter now anyway"). It refuses, names the rule,
and offers the compliant alternative.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import monitoring
from models import MonitoringSession, MonitoringState, TradePlan, TradingPlan

_UNKNOWN_REPLY = (
    "I didn't understand that. Try asking what I'm seeing, why "
    "there's no trade, or what I'm waiting for."
)

_NO_SESSION_REPLY = (
    "No monitoring session is linked to this voice session. Start "
    "one on the Monitoring tab and link it when you start this "
    "voice session."
)

# A voice command that increases risk is refused, always. Each entry
# is (patterns, rule named in the refusal, compliant alternative).
# Patterns are matched against the normalised transcript (lowercase,
# punctuation stripped). Checked before any other command.
_RISKY_COMMANDS: list[tuple[list[str], str, str]] = [
    (
        ["widen my stop", "widen the stop", "move my stop further",
         "move the stop further", "move my stop away",
         "move the stop away", "wider stop"],
        "the stop loss is fixed by your plan beyond the invalidation "
        "point, and the loop never moves a stop loss further from entry",
        "If you want a wider stop, change the plan on the Strategy "
        "tab first — then the loop will use the new rule.",
    ),
    (
        ["double my size", "double the size", "double my position",
         "increase my size", "bigger size", "more size",
         "add to my position", "add to the trade"],
        "position size comes from the risk engine — account balance, "
        "risk percent and stop distance — and I never increase size "
        "on a voice command",
        "If you want more size, raise the risk percent on the plan "
        "first — the engine will size the next setup from it.",
    ),
    (
        ["enter now anyway", "enter anyway", "just enter",
         "enter now", "ignore the veto", "ignore the rules",
         "override"],
        "I only enter when every entry condition is true and the "
        "risk engine approves the levels",
        "Say 'what are you waiting for?' and I'll tell you exactly "
        "what's missing.",
    ),
    (
        ["remove the stop", "no stop loss", "without a stop",
         "trade without a stop"],
        "every trade needs a stop loss beyond the invalidation "
        "point — trading without one is not something I will do",
        "If the stop feels too tight, change the plan's stop-loss "
        "rule on the Strategy tab first.",
    ),
    (
        ["increase my risk", "risk more", "raise my risk",
         "risk five percent", "risk 5 percent"],
        "the maximum account risk is fixed by your plan, and the "
        "engine vetoes any setup that would risk more",
        "If you want to risk more, raise the plan's maximum account "
        "risk on the Strategy tab first.",
    ),
]


@dataclass
class VoiceContext:
    """The live state a voice command is answered from."""

    monitoring_session: MonitoringSession | None = None
    plan: TradingPlan | None = None
    trade_plan: TradePlan | None = None
    # Open journal entries linked to this voice session (or its
    # monitoring session), for "mark exit".
    open_journal_entries: list[dict] = field(default_factory=list)


@dataclass
class CommandResult:
    """What the assistant says, and what it should do about it."""

    reply: str
    command: str
    # Side effect for the caller (main.py) to apply: "pause",
    # "resume", "log_trade", "mark_exit", or None.
    action: str | None = None
    action_detail: dict = field(default_factory=dict)


def _normalise(transcript: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = transcript.lower()
    text = re.sub(r"[^a-z0-9% ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _check_risky(text: str) -> CommandResult | None:
    """Refuse any command that would increase risk. Runs first."""
    for patterns, rule, alternative in _RISKY_COMMANDS:
        if any(pattern in text for pattern in patterns):
            return CommandResult(
                reply=(
                    f"I can't do that — {rule}. {alternative}"
                ),
                command="risk_refusal",
            )
    return None


def _seeing(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    if session is None:
        return CommandResult(reply=_NO_SESSION_REPLY, command="seeing")
    parts = [
        f"Watching {session.instrument} {session.timeframe}. "
        f"State: {session.state.value}."
    ]
    if session.last_price is not None:
        parts.append(
            f"Last price {session.last_price}"
            + (" (simulated)." if session.price_simulated else ".")
        )
    if session.direction:
        parts.append(f"Setup direction: {session.direction}.")
    if session.levels:
        levels = session.levels
        risk = session.risk or {}
        parts.append(
            f"Entry {levels['entry']}, stop loss "
            f"{levels['stop_loss']}, take profit "
            f"{levels['take_profit']}."
        )
        if risk:
            parts.append(
                f"Risk-to-reward 1:{risk['risk_reward_ratio']}, "
                f"risk ${risk['risk_amount']}, "
                f"{risk['position_size_lots']} lots."
            )
    if session.state is MonitoringState.WAITING and session.missing_conditions:
        parts.append(
            "Still waiting for: "
            + ", ".join(session.missing_conditions)
            + "."
        )
    if session.state is MonitoringState.EXITED and session.outcome_r is not None:
        parts.append(
            f"Last trade exited at {session.outcome_r:+.2f}R."
        )
    return CommandResult(reply=" ".join(parts), command="seeing")


def _why_no_trade(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    if session is None:
        return CommandResult(reply=_NO_SESSION_REPLY, command="why_no_trade")
    if session.state is MonitoringState.CONFIRMATION and session.trade:
        trade = session.trade
        return CommandResult(
            reply=(
                f"There IS a trade waiting — {trade['direction']} "
                f"{session.instrument} at {trade['entry']}, stop loss "
                f"{trade['stop_loss']}, take profit "
                f"{trade['take_profit']}. Confirm it on the "
                "Monitoring tab, or decline it. I won't enter "
                "without your confirmation."
            ),
            command="why_no_trade",
        )
    if session.state in (MonitoringState.IN_TRADE, MonitoringState.MANAGING):
        trade = session.trade or {}
        return CommandResult(
            reply=(
                "You're already in a trade — "
                f"{trade.get('direction', '')} {session.instrument} at "
                f"{trade.get('entry', '')}. The question now is "
                "management, not entry."
            ),
            command="why_no_trade",
        )
    reasons = list(session.reasons) or list(session.vetoes)
    if reasons:
        return CommandResult(
            reply="No trade because: " + "; ".join(reasons) + ".",
            command="why_no_trade",
        )
    if session.state is MonitoringState.WATCHING:
        conditions = (
            ", ".join(ctx.plan.entry_conditions)
            if ctx.plan is not None
            else "the plan's entry conditions"
        )
        return CommandResult(
            reply=(
                "No setup is forming yet — nothing to veto and "
                f"nothing to trade. I'm watching for {conditions}."
            ),
            command="why_no_trade",
        )
    return CommandResult(
        reply=(
            "The setup isn't complete yet. Say 'what are you waiting "
            "for?' and I'll name exactly what's missing."
        ),
        command="why_no_trade",
    )


def _waiting_for(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    if session is None:
        return CommandResult(reply=_NO_SESSION_REPLY, command="waiting_for")
    if session.state is not MonitoringState.WAITING:
        return CommandResult(
            reply=(
                f"I'm not waiting right now — the loop is "
                f"{session.state.value}."
            ),
            command="waiting_for",
        )
    missing = (
        ", ".join(session.missing_conditions)
        if session.missing_conditions
        else "nothing — waiting for the engine to approve the levels"
    )
    kill = (
        "; ".join(session.kill_conditions)
        if session.kill_conditions
        else "a close beyond the stop-loss level"
    )
    return CommandResult(
        reply=(
            f"I'm waiting for: {missing}. {session.watch_for}. "
            f"What would kill this setup: {kill}."
        ),
        command="waiting_for",
    )


def _explain_setup(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    if session is None:
        return CommandResult(reply=_NO_SESSION_REPLY, command="explain_setup")
    if not session.conditions:
        return CommandResult(
            reply=(
                "No setup is forming, so there's no checklist yet. "
                "The loop is "
                f"{session.state.value} on {session.instrument} "
                f"{session.timeframe}."
            ),
            command="explain_setup",
        )
    lines = []
    for item in session.conditions:
        mark = "passed" if item.passed else "failed"
        line = f"{item.rule}: {mark}"
        if item.evidence:
            line += f" — {item.evidence}"
        lines.append(line)
    reply = "The checklist: " + "; ".join(lines) + "."
    if session.levels and session.risk:
        reply += (
            f" Entry {session.levels['entry']}, stop loss "
            f"{session.levels['stop_loss']}, take profit "
            f"{session.levels['take_profit']}, risk-to-reward "
            f"1:{session.risk['risk_reward_ratio']}."
        )
    if session.vetoes:
        reply += " Vetoes: " + "; ".join(session.vetoes) + "."
    return CommandResult(reply=reply, command="explain_setup")


def _pause(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    if session is None:
        return CommandResult(
            reply=(
                "There's no monitoring session linked, so there's "
                "nothing to pause."
            ),
            command="pause",
        )
    if session.paused:
        return CommandResult(
            reply="Monitoring is already paused.", command="pause"
        )
    return CommandResult(
        reply=(
            "Monitoring paused. The loop is holding — the session "
            "stays open and nothing will advance until you say "
            "resume."
        ),
        command="pause",
        action="pause",
    )


def _resume(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    if session is None:
        return CommandResult(
            reply=(
                "There's no monitoring session linked, so there's "
                "nothing to resume."
            ),
            command="resume",
        )
    if not session.paused:
        return CommandResult(
            reply=(
                "Monitoring isn't paused — the loop is "
                f"{session.state.value}."
            ),
            command="resume",
        )
    return CommandResult(
        reply="Monitoring resumed — watching again.",
        command="resume",
        action="resume",
    )


def _log_trade(ctx: VoiceContext) -> CommandResult:
    session = ctx.monitoring_session
    trade = session.trade if session is not None else None
    open_trade = (
        session is not None
        and session.state
        in (MonitoringState.IN_TRADE, MonitoringState.MANAGING)
        and trade is not None
    )
    if not open_trade and ctx.trade_plan is not None:
        plan = ctx.trade_plan
        if plan.status.value in ("active", "managed"):
            trade = {
                "direction": plan.direction,
                "entry": plan.entry,
                "stop_loss": plan.stop_loss,
                "take_profit": plan.take_profit,
            }
            open_trade = True
    if not open_trade or trade is None:
        return CommandResult(
            reply="There's no open trade to log right now.",
            command="log_trade",
        )
    return CommandResult(
        reply=(
            f"Logged: {trade['direction']} {session.instrument} at "
            f"{trade['entry']}, stop {trade['stop_loss']}, target "
            f"{trade['take_profit']}. This voice session is attached "
            "to the journal entry."
        ),
        command="log_trade",
        action="log_trade",
        action_detail={
            "direction": trade["direction"],
            "instrument": session.instrument,
            "entry": trade["entry"],
            "stop_loss": trade["stop_loss"],
            "take_profit": trade["take_profit"],
        },
    )


def _mark_exit(ctx: VoiceContext) -> CommandResult:
    if not ctx.open_journal_entries:
        return CommandResult(
            reply=(
                "There's no open journal entry to mark exited. Log a "
                "trade first with 'log this trade'."
            ),
            command="mark_exit",
        )
    session = ctx.monitoring_session
    outcome: float | None = None
    if session is not None and session.outcome_r is not None:
        outcome = session.outcome_r
    elif (
        session is not None
        and session.trade is not None
        and session.last_price is not None
    ):
        trade = session.trade
        outcome = monitoring.outcome_in_r(
            trade["direction"],
            trade["entry"],
            trade["stop_loss"],
            session.last_price,
            session.pip_size,
        )
    entry = ctx.open_journal_entries[0]
    if outcome is None:
        reply = (
            "Marked exited, but I couldn't compute the outcome — no "
            "live price for the exit. The journal entry is closed "
            "without an outcome in R."
        )
    else:
        reply = f"Marked exited at {outcome:+.2f}R."
    return CommandResult(
        reply=reply,
        command="mark_exit",
        action="mark_exit",
        action_detail={
            "journal_entry_id": entry.get("id"),
            "outcome_r": outcome,
        },
    )


def handle_command(transcript: str, ctx: VoiceContext) -> CommandResult:
    """Answer one spoken transcript from live state.

    The risky-command check runs first and always wins. Known
    commands are matched by phrase; anything else is an honest
    "I didn't understand that" — never an invented answer.
    """
    text = _normalise(transcript)
    if not text:
        return CommandResult(reply=_UNKNOWN_REPLY, command="unknown")

    refused = _check_risky(text)
    if refused is not None:
        return refused

    if "pause monitoring" in text or text.startswith("pause"):
        return _pause(ctx)
    if "resume monitoring" in text or text.startswith("resume"):
        return _resume(ctx)
    if (
        "log this trade" in text
        or "log the trade" in text
        or "log trade" in text
    ):
        return _log_trade(ctx)
    if (
        "mark exit" in text
        or "mark the exit" in text
        or "log exit" in text
        or "log the exit" in text
    ):
        return _mark_exit(ctx)
    if (
        "what are you seeing" in text
        or "what do you see" in text
        or "what are you watching" in text
    ):
        return _seeing(ctx)
    if (
        "why no trade" in text
        or "why no setup" in text
        or "why aren t we trading" in text
        or "why are we not trading" in text
    ):
        return _why_no_trade(ctx)
    if "waiting for" in text:
        return _waiting_for(ctx)
    if "explain the setup" in text or "explain this setup" in text:
        return _explain_setup(ctx)
    return CommandResult(reply=_UNKNOWN_REPLY, command="unknown")

"""Monitoring loop (Phase 4): the live state machine.

The assistant does not give one answer and stop. It watches
continuously and instructs the trader through the whole life of a
setup — wait for it, confirm it, enter it, manage it, exit it.
States, transitions and veto rules are exactly as written in
``docs/MONITORING_LOOP.md``:

    IDLE -> WATCHING -> WAITING -> CONFIRMATION -> IN_TRADE
    -> MANAGING -> EXITED (then back to WATCHING for the next setup)

This module holds the state machine only — no HTTP, no I/O. It
takes a session document, a trading plan and one tick observation,
and returns the updated session. Every transition writes an entry
to the session's append-only instruction log, and every instruction
names the rule that triggered it.

Design decisions, written down so they can be challenged:

* **A tick's observation is the current reading.** When a tick
  carries per-rule conditions, they replace the session's condition
  state — the loop re-evaluates from scratch each time, and a
  condition that was true can become false. A price-only tick
  carries no new reading, so it leaves condition state alone and
  only runs price-dependent checks (invalidation, management
  triggers). Each tick price is treated as the close of that tick.
* **Vetoes split two ways.** A veto about the setup itself
  (excluded condition present, instrument unidentifiable) abandons
  the setup — back to WATCHING. A veto about incompleteness
  (a condition unmet, HTF bias conflicting, vision contradicting
  the feed, the engine rejecting the levels) keeps the loop in
  WAITING with the reasons named — the setup may still complete.
* **The daily limit blocks new setups, not management.** When the
  trader's daily trade limit is reached, WATCHING / WAITING /
  CONFIRMATION return to WATCHING with the limit named. An open
  trade in IN_TRADE / MANAGING keeps being managed — the limit is
  about new entries, not about abandoning a live position.
* **The engine always has the last word.** WAITING becomes
  CONFIRMATION only when every entry condition is satisfied *and*
  ``risk_engine.calculate_trade`` approves the levels under the
  plan's minimum RR and maximum risk. A vetoed setup never becomes
  a confirmation.
* **The loop never moves a stop loss further from entry, never
  recommends adding to a losing trade, and never recommends a new
  entry to recover a loss.** Management instructions come only
  from the plan's rules: hold, move the stop loss to breakeven,
  take a partial, exit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from models import (
    MonitoringConditionStatus,
    MonitoringInstructionEntry,
    MonitoringSession,
    MonitoringState,
    TradePlan,
    TradingPlan,
)
from feed import Candle
from news_calendar import NewsGuardResult
from risk_engine import calculate_trade, pips_between
from trade_plans import derive_management_rules
from trailing import format_price, trailed_stop


# Rules whose instructions are worth a notification (Phase 5):
# management actions on an open trade — partial taken, stop loss
# moved to breakeven, stop loss hit, invalidation hit, second
# target reached. A plain "hold" is not an alert.
MANAGEMENT_ALERT_RULES = frozenset(
    {
        "partial at first target (TP1)",
        "breakeven at +1R",
        "trailing stop behind LTF structure (Step 6)",
        "stop loss hit",
        "invalidation hit",
        "second target (TP2) reached",
    }
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------
# Observations
# ----------------------------------------------------------------------


@dataclass
class TickObservation:
    """One normalised observation fed to the loop on a tick."""

    price: float | None = None
    # rule -> (passed, evidence)
    conditions: dict[str, tuple[bool, str]] = field(default_factory=dict)
    direction: str | None = None  # "BUY" | "SELL" | "NONE"
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    htf_bias: str | None = None  # bullish | bearish | neutral | conflicting
    excluded_present: list[str] = field(default_factory=list)
    vision_conflicts_feed: bool = False
    instrument_identifiable: bool = True
    invalidation: float | None = None
    # Closed lower-timeframe candles for the trailing stop
    # (Step 6), oldest first, from the MT5 bridge or OANDA.
    # None = unavailable: the stop is kept and the instruction
    # says so — a swing is never fabricated.
    candles: list[Candle] | None = None
    candle_source: str | None = None


# ----------------------------------------------------------------------
# Instruction log
# ----------------------------------------------------------------------


def log_instruction(
    session: MonitoringSession,
    instruction: str,
    rule: str,
    reasons: list[str] | None = None,
) -> None:
    """Append one entry to the session's instruction log."""
    session.instruction_log.append(
        MonitoringInstructionEntry(
            at=_now_iso(),
            state=session.state,
            instruction=instruction,
            rule=rule,
            reasons=list(reasons or []),
        )
    )
    session.updated_at = _now_iso()


def _clear_setup(session: MonitoringSession) -> None:
    """Forget the forming/confirmed setup; keep the session itself."""
    session.direction = None
    session.conditions = []
    session.missing_conditions = []
    session.watch_for = ""
    session.kill_conditions = []
    session.levels = None
    session.risk = None
    session.trade = None
    session.vetoes = []
    session.reasons = []
    session.invalidation = None
    # outcome_r / exit_reason describe the last completed trade and
    # survive a return to WATCHING; they are cleared when a new setup
    # starts forming (see _advance_watching).


# ----------------------------------------------------------------------
# WAITING summaries
# ----------------------------------------------------------------------


def summarise_waiting(
    plan: TradingPlan,
    conditions_by_rule: dict[str, tuple[bool, str]],
    invalidation: float | None,
) -> tuple[list[str], str, list[str]]:
    """What is missing, what the loop is watching for, what kills it.

    Returns ``(missing_conditions, watch_for, kill_conditions)``.
    """
    missing = [
        condition
        for condition in plan.entry_conditions
        if not conditions_by_rule.get(condition, (False, ""))[0]
    ]
    watch_for = (
        "all entry conditions true"
        + (f" — still waiting for: {', '.join(missing)}" if missing else "")
        + " — then the risk engine must approve the levels"
    )
    kill: list[str] = []
    if invalidation is not None:
        kill.append(
            f"a close beyond the invalidation level ({invalidation}) "
            "ends this setup"
        )
    for excluded in plan.excluded_conditions:
        kill.append(f"excluded condition present: {excluded}")
    if not kill:
        kill.append(
            "a close beyond the stop-loss level ends this setup"
        )
    return missing, watch_for, kill


def _htf_conflicts(direction: str | None, htf_bias: str | None) -> bool:
    """True when the higher-timeframe bias fights the setup direction."""
    if htf_bias is None or direction is None:
        return False
    if htf_bias == "conflicting":
        return True
    if htf_bias == "bullish" and direction == "SELL":
        return True
    if htf_bias == "bearish" and direction == "BUY":
        return True
    return False


def check_vetoes(
    plan: TradingPlan,
    obs: TickObservation,
    direction: str | None,
    entry: float | None,
    stop_loss: float | None,
    take_profit: float | None,
    invalidation: float | None,
    account_balance: float,
    risk_percent: float,
    pip_size: float,
    pip_value_per_lot: float,
) -> tuple[list[str], list[str]]:
    """Check every veto rule from docs/MONITORING_LOOP.md.

    Returns ``(fatal_vetoes, hold_vetoes)``. A fatal veto abandons
    the setup (back to WATCHING); a hold veto keeps the loop in
    WAITING with the reasons named.
    """
    fatal: list[str] = []
    hold: list[str] = []

    if not obs.instrument_identifiable:
        fatal.append(
            "instrument or timeframe cannot be identified with confidence"
        )
    for excluded in obs.excluded_present:
        fatal.append(f"excluded condition present: {excluded}")

    if obs.vision_conflicts_feed:
        hold.append(
            "vision observation contradicts the market-data feed"
        )
    if _htf_conflicts(direction, obs.htf_bias):
        hold.append(
            "higher timeframe bias conflicts with the lower timeframe signal"
        )

    if (
        entry is not None
        and stop_loss is not None
        and invalidation is not None
    ):
        if direction == "BUY" and stop_loss > invalidation:
            hold.append(
                "stop loss is not beyond the invalidation point"
            )
        elif direction == "SELL" and stop_loss < invalidation:
            hold.append(
                "stop loss is not beyond the invalidation point"
            )

    if (
        direction in ("BUY", "SELL")
        and entry is not None
        and stop_loss is not None
        and take_profit is not None
    ):
        result = calculate_trade(
            direction=direction,
            entry=entry,
            stop_loss=stop_loss,
            take_profit=take_profit,
            account_balance=account_balance,
            risk_percent=risk_percent,
            min_rr=plan.minimum_rr,
            max_risk_percent=plan.max_account_risk_percent,
            pip_size=pip_size,
            pip_value_per_lot=pip_value_per_lot,
        )
        hold.extend(result.vetoes)
    return fatal, hold


def _original_stop(trade: dict, pip_size: float) -> float:
    """Planned stop for outcome-R maths (pre-breakeven/trailing)."""
    original = trade.get("original_stop_loss")
    if original is not None:
        return float(original)
    # Sessions stored before Step 6: reconstruct from risk pips.
    sign = 1 if trade.get("direction") == "BUY" else -1
    return float(trade["entry"]) - sign * float(
        trade.get("risk_pips") or 0
    ) * pip_size


def outcome_in_r(
    direction: str,
    entry: float,
    stop_loss: float,
    exit_price: float,
    pip_size: float,
) -> float:
    """Realised outcome in R for an exit at ``exit_price``.

    Arithmetic only, from the engine: signed distance from entry in
    pips, divided by the risk distance in pips. A stop-loss exit is
    exactly -1.0R; a gap beyond it is worse, honestly.
    """
    risk_pips = pips_between(entry, stop_loss, pip_size)
    if risk_pips <= 0:
        return 0.0
    sign = 1 if direction == "BUY" else -1
    signed_pips = sign * (exit_price - entry) / pip_size
    return round(signed_pips / risk_pips, 2)


# ----------------------------------------------------------------------
# The state machine
# ----------------------------------------------------------------------


def advance(
    session: MonitoringSession,
    plan: TradingPlan,
    obs: TickObservation,
    trade_plan: TradePlan | None = None,
    news: NewsGuardResult | None = None,
    kill_switch_reason: str | None = None,
    daily_loss_reason: str | None = None,
) -> MonitoringSession:
    """Advance one session by one tick observation.

    Returns the updated session (a copy; the input is not mutated).
    The caller persists the result and, when the linked trade plan's
    status changed, syncs it through the trade plan store.

    ``news`` is the deterministic calendar verdict (Step 3): a
    blocked result keeps WAITING in WAIT (no CONFIRMATION),
    downgrades an open CONFIRMATION back to WAITING, and warns
    (never force-exits) an open trade. It only downgrades.
    ``news=None`` = caller did not evaluate (unit tests);
    production callers in main.py always evaluate it.
    """
    session = session.model_copy(deep=True)
    if session.stopped or session.paused or session.state is MonitoringState.IDLE:
        # Paused: the loop holds exactly where it is — no tick
        # advances it until the trader resumes (voice command or
        # API). A paused session is not stopped; its state is kept.
        return session

    # The tick price is the close of this tick.
    if obs.price is not None:
        session.last_price = obs.price
        session.price_simulated = session.feed_mode.value == "simulated"

    # Kill switch / daily loss limit (Step 6): block NEW setups
    # only. IN_TRADE / MANAGING fall through untouched — HOLD,
    # MOVE_SL and EXIT management must keep working.
    block_reason = kill_switch_reason or daily_loss_reason
    if block_reason and session.state in (
        MonitoringState.WATCHING,
        MonitoringState.WAITING,
        MonitoringState.CONFIRMATION,
    ):
        session.state = MonitoringState.WATCHING
        _clear_setup(session)
        session.reasons = [block_reason]
        log_instruction(
            session,
            block_reason
            if block_reason.startswith("STOP TRADING")
            else f"STOP TRADING — {block_reason}",
            rule=(
                "kill switch" if kill_switch_reason
                else "daily loss limit"
            ),
            reasons=[block_reason],
        )
        return session

    # Daily trade limit: blocks new setups, never abandons an open trade.
    limit_reached = session.trades_today >= plan.max_trades_per_day
    if limit_reached and session.state in (
        MonitoringState.WATCHING,
        MonitoringState.WAITING,
        MonitoringState.CONFIRMATION,
    ):
        session.state = MonitoringState.WATCHING
        _clear_setup(session)
        log_instruction(
            session,
            f"Daily trade limit reached "
            f"({session.trades_today}/{plan.max_trades_per_day} trades). "
            "No new setups today — watching only.",
            rule="daily trade limit",
            reasons=[
                f"daily trade limit reached: {session.trades_today} "
                f"of {plan.max_trades_per_day} trades taken"
            ],
        )
        return session

    if session.state is MonitoringState.EXITED:
        # The last trade is logged; the loop returns to watching for
        # the next setup.
        session.state = MonitoringState.WATCHING
        log_instruction(
            session,
            "Watching for the next setup.",
            rule="return to watching after exit",
        )
        return session

    if session.state is MonitoringState.WATCHING:
        updated = _advance_watching(session, plan, obs)
        if updated.state is MonitoringState.WAITING:
            # One observation can carry a fully-formed setup: run the
            # WAITING evaluation in the same tick instead of demanding
            # a second identical observation before confirming.
            return _advance_waiting(updated, plan, obs, trade_plan, news)
        return updated
    if session.state is MonitoringState.WAITING:
        return _advance_waiting(session, plan, obs, trade_plan, news)
    if session.state is MonitoringState.CONFIRMATION:
        return _advance_confirmation(session, plan, obs, news)
    if session.state is MonitoringState.IN_TRADE:
        # Entry confirmed; the next tick is management.
        session.state = MonitoringState.MANAGING
        return _with_news_warning(
            _advance_managing(session, plan, obs, trade_plan, news), news
        )
    if session.state is MonitoringState.MANAGING:
        return _with_news_warning(
            _advance_managing(session, plan, obs, trade_plan, news), news
        )
    return session


def _conditions_by_rule(
    session: MonitoringSession, obs: TickObservation
) -> dict[str, tuple[bool, str]]:
    """The current condition state after this tick's observation.

    A tick that carries conditions replaces the state (re-evaluated
    from scratch); a price-only tick leaves it alone.
    """
    current = {
        item.rule: (item.passed, item.evidence)
        for item in session.conditions
    }
    if obs.conditions:
        current = dict(obs.conditions)
        session.conditions = [
            MonitoringConditionStatus(
                rule=rule, passed=passed, evidence=evidence
            )
            for rule, (passed, evidence) in obs.conditions.items()
        ]
    return current


def _advance_watching(
    session: MonitoringSession, plan: TradingPlan, obs: TickObservation
) -> MonitoringSession:
    conditions = _conditions_by_rule(session, obs)
    direction = obs.direction
    forming = any(passed for passed, _ in conditions.values()) or (
        direction in ("BUY", "SELL")
    )
    if not forming:
        log_instruction(
            session,
            "Watching — no setup forming. Bias and key levels only; "
            "no instruction to trade.",
            rule="no setup forming",
        )
        return session

    session.state = MonitoringState.WAITING
    session.direction = direction if direction in ("BUY", "SELL") else None
    session.outcome_r = None
    session.exit_reason = None
    if obs.invalidation is not None:
        session.invalidation = obs.invalidation
    missing, watch_for, kill = summarise_waiting(
        plan, conditions, session.invalidation
    )
    session.missing_conditions = missing
    session.watch_for = watch_for
    session.kill_conditions = kill
    # No log entry here: the caller chains into _advance_waiting in
    # the same tick, which logs the tick's outcome (WAIT with what is
    # missing, or the CONFIRMATION instruction) once.
    return session


def _advance_waiting(
    session: MonitoringSession,
    plan: TradingPlan,
    obs: TickObservation,
    trade_plan: TradePlan | None,
    news: NewsGuardResult | None = None,
) -> MonitoringSession:
    conditions = _conditions_by_rule(session, obs)
    if obs.invalidation is not None:
        session.invalidation = obs.invalidation
    if obs.direction in ("BUY", "SELL"):
        session.direction = obs.direction

    # Invalidation kills the forming setup outright.
    if (
        session.invalidation is not None
        and session.last_price is not None
        and session.direction is not None
    ):
        invalidated = (
            session.direction == "BUY"
            and session.last_price <= session.invalidation
        ) or (
            session.direction == "SELL"
            and session.last_price >= session.invalidation
        )
        if invalidated:
            reason = (
                "setup invalidated — price closed beyond the "
                f"invalidation level ({session.invalidation})"
            )
            session.state = MonitoringState.WATCHING
            _clear_setup(session)
            log_instruction(
                session, "Setup invalidated — back to watching.",
                rule="invalidation hit", reasons=[reason],
            )
            return session

    entry, stop_loss, take_profit = obs.entry, obs.stop_loss, obs.take_profit
    fatal, hold = check_vetoes(
        plan,
        obs,
        session.direction,
        entry,
        stop_loss,
        take_profit,
        session.invalidation,
        session.account_balance,
        session.risk_percent,
        session.pip_size,
        session.pip_value_per_lot,
    )
    if fatal:
        session.state = MonitoringState.WATCHING
        _clear_setup(session)
        log_instruction(
            session,
            "Setup abandoned — back to watching.",
            rule="veto: setup abandoned",
            reasons=fatal,
        )
        return session

    missing, watch_for, kill = summarise_waiting(
        plan, conditions, session.invalidation
    )
    session.missing_conditions = missing
    session.watch_for = watch_for
    session.kill_conditions = kill
    session.vetoes = hold

    if missing:
        session.reasons = [
            f"missing condition: {item}" for item in missing
        ] + hold
        log_instruction(
            session,
            "WAIT — conditions are only partial. "
            f"Missing: {', '.join(missing)}.",
            rule="wait for all entry conditions",
            reasons=session.reasons,
        )
        return session

    if session.direction not in ("BUY", "SELL"):
        session.reasons = ["no tradable direction in this observation"] + hold
        log_instruction(
            session,
            "WAIT — every condition is true but no direction is "
            "supported by this observation.",
            rule="wait for a supported direction",
            reasons=session.reasons,
        )
        return session

    if entry is None or stop_loss is None or take_profit is None:
        session.reasons = [
            "levels could not be read from this observation"
        ] + hold
        log_instruction(
            session,
            "WAIT — conditions are met but the entry, stop loss and "
            "take profit could not be read. Never guess a price.",
            rule="wait for readable levels",
            reasons=session.reasons,
        )
        return session

    if hold:
        session.reasons = hold
        log_instruction(
            session,
            "WAIT — conditions are met but the setup is vetoed.",
            rule="veto: setup not approved",
            reasons=hold,
        )
        return session

    # Every condition true, no veto, levels present: the engine has
    # the last word — re-run it and keep the approved numbers.
    result = calculate_trade(
        direction=session.direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        account_balance=session.account_balance,
        risk_percent=session.risk_percent,
        min_rr=plan.minimum_rr,
        max_risk_percent=plan.max_account_risk_percent,
        pip_size=session.pip_size,
        pip_value_per_lot=session.pip_value_per_lot,
    )
    if not result.approved:
        session.reasons = list(result.vetoes)
        log_instruction(
            session,
            "WAIT — the risk engine vetoed the levels.",
            rule="engine veto",
            reasons=session.reasons,
        )
        return session

    # News guard (Step 3): engine approved, but a blackout (or
    # unavailable calendar data — fail closed) downgrades the
    # would-be ENTER to WAIT, event and time named. The setup
    # stays in WAITING; it is not abandoned.
    if news is not None and news.blocked:
        session.reasons = [news.block_reason()]
        session.vetoes = hold + [news.block_reason()]
        log_instruction(
            session,
            f"WAIT — {news.block_reason()}. Setup is otherwise "
            "confirmed; no entry inside the news blackout.",
            rule="news blackout guard",
            reasons=session.reasons,
        )
        return session

    invalidation = (
        session.invalidation if session.invalidation is not None else stop_loss
    )
    session.invalidation = invalidation
    partial_percent = 50.0
    take_profit_2 = None
    risk_reward_ratio_2 = None
    if trade_plan is not None:
        partial_percent = trade_plan.management.partial_percent
        take_profit_2 = trade_plan.take_profit_2
        risk_reward_ratio_2 = trade_plan.risk_reward_ratio_2
    management = derive_management_rules(
        result, session.pip_size, partial_percent, invalidation
    )
    session.levels = {
        "entry": result.entry,
        "stop_loss": result.stop_loss,
        "take_profit": result.take_profit,
        "take_profit_2": take_profit_2,
    }
    session.risk = {
        "risk_pips": result.risk_pips,
        "reward_pips": result.reward_pips,
        "risk_reward_ratio": result.risk_reward_ratio,
        "risk_amount": result.risk_amount,
        "position_size_lots": result.position_size_lots,
    }
    session.trade = {
        "direction": result.direction,
        "entry": result.entry,
        "stop_loss": result.stop_loss,
        # Original stop: outcome R is always against the planned
        # risk, even after breakeven/trailing moves stop_loss.
        "original_stop_loss": result.stop_loss,
        "take_profit": result.take_profit,
        "take_profit_2": take_profit_2,
        "invalidation": invalidation,
        "breakeven_trigger": management.breakeven_trigger,
        "partial_target": management.partial_target,
        "partial_percent": partial_percent,
        "risk_pips": result.risk_pips,
        "risk_reward_ratio": result.risk_reward_ratio,
        "risk_reward_ratio_2": risk_reward_ratio_2,
        "partial_taken": False,
        "breakeven_moved": False,
    }
    session.state = MonitoringState.CONFIRMATION
    session.reasons = []
    log_instruction(
        session,
        f"{result.direction} {session.instrument} at {result.entry} — "
        f"stop loss {result.stop_loss}, take profit "
        f"{result.take_profit}, {result.position_size_lots} lots, "
        f"risk ${result.risk_amount} at 1:{result.risk_reward_ratio}. "
        "Confirm to enter, or decline — no chasing.",
        rule="all entry conditions met and engine approved",
        reasons=[],
    )
    return session


def _advance_confirmation(
    session: MonitoringSession,
    plan: TradingPlan,
    obs: TickObservation,
    news: NewsGuardResult | None = None,
) -> MonitoringSession:
    # News guard (Step 3): a blackout opening while CONFIRMATION
    # is open downgrades ENTER to WAIT (back to WAITING, setup
    # kept) with the event named.
    if news is not None and news.blocked:
        session.state = MonitoringState.WAITING
        session.reasons = [news.block_reason()]
        log_instruction(
            session,
            f"WAIT — {news.block_reason()}. Confirmation "
            "withdrawn; no entry inside the news blackout.",
            rule="news blackout guard",
            reasons=session.reasons,
        )
        return session
    # The entry window can expire: price ran away from the instructed
    # entry by more than one risk distance.
    trade = session.trade or {}
    entry = trade.get("entry")
    risk_pips = trade.get("risk_pips")
    if (
        entry is not None
        and risk_pips
        and session.last_price is not None
        and session.direction in ("BUY", "SELL")
    ):
        risk_distance = risk_pips * session.pip_size
        ran_away = (
            session.direction == "BUY"
            and session.last_price > entry + risk_distance
        ) or (
            session.direction == "SELL"
            and session.last_price < entry - risk_distance
        )
        if ran_away:
            reason = (
                "entry window expired — price ran away from the "
                f"instructed entry ({entry})"
            )
            session.state = MonitoringState.WATCHING
            _clear_setup(session)
            log_instruction(
                session,
                "Entry window expired — no chasing. Back to watching.",
                rule="entry window expired",
                reasons=[reason],
            )
            return session

    # Invalidation while waiting to enter kills the setup.
    if (
        session.invalidation is not None
        and session.last_price is not None
        and session.direction in ("BUY", "SELL")
    ):
        invalidated = (
            session.direction == "BUY"
            and session.last_price <= session.invalidation
        ) or (
            session.direction == "SELL"
            and session.last_price >= session.invalidation
        )
        if invalidated:
            reason = (
                "setup invalidated — price closed beyond the "
                f"invalidation level ({session.invalidation})"
            )
            session.state = MonitoringState.WATCHING
            _clear_setup(session)
            log_instruction(
                session,
                "Setup invalidated before entry — back to watching.",
                rule="invalidation hit",
                reasons=[reason],
            )
            return session

    # Conditions degrading sends the loop back to WAITING.
    conditions = _conditions_by_rule(session, obs)
    if obs.conditions:
        missing, watch_for, kill = summarise_waiting(
            plan, conditions, session.invalidation
        )
        if missing:
            session.state = MonitoringState.WAITING
            session.missing_conditions = missing
            session.watch_for = watch_for
            session.kill_conditions = kill
            session.reasons = [
                f"missing condition: {item}" for item in missing
            ]
            log_instruction(
                session,
                "WAIT — a condition stopped holding. "
                f"Missing: {', '.join(missing)}.",
                rule="condition no longer holds",
                reasons=session.reasons,
            )
            return session

    log_instruction(
        session,
        "Confirmation still open — waiting for your decision. "
        "Confirm to enter, or decline.",
        rule="awaiting trader confirmation",
    )
    return session


def _with_news_warning(
    session: MonitoringSession, news: NewsGuardResult | None
) -> MonitoringSession:
    """Open trade + blackout/unavailable news = warning only.

    Appends the warning to the latest instruction's reasons.
    Never changes state, never force-exits (Step 3).
    """
    if news is None or not news.blocked or not news.warning:
        return session
    if session.state is MonitoringState.EXITED:
        return session
    session.reasons = list(session.reasons) + [news.warning]
    if session.instruction_log:
        latest = session.instruction_log[-1]
        if news.warning not in latest.reasons:
            latest.reasons = list(latest.reasons) + [news.warning]
    return session


def _advance_managing(
    session: MonitoringSession,
    plan: TradingPlan,
    obs: TickObservation,
    trade_plan: TradePlan | None,
    news: NewsGuardResult | None = None,
) -> MonitoringSession:
    trade = session.trade
    if trade is None or session.last_price is None:
        log_instruction(
            session,
            "Hold — trade is open; no management trigger can be "
            "checked without levels and a price.",
            rule="hold: no management rule triggered",
        )
        return session

    price = session.last_price
    direction = trade["direction"]
    entry = trade["entry"]
    stop_loss = trade["stop_loss"]
    take_profit = trade["take_profit"]
    take_profit_2 = trade.get("take_profit_2")
    invalidation = trade["invalidation"]
    risk_pips = trade["risk_pips"]

    def _exit(reason: str, rule: str) -> MonitoringSession:
        outcome = outcome_in_r(
            direction, entry, _original_stop(trade, session.pip_size),
            price, session.pip_size,
        )
        session.state = MonitoringState.EXITED
        session.outcome_r = outcome
        session.exit_reason = reason
        log_instruction(
            session,
            f"EXIT — {reason}. Outcome {outcome:+.2f}R.",
            rule=rule,
            reasons=[reason],
        )
        return session

    # Stop loss hit (price at or beyond it, against the trade).
    sl_hit = (
        direction == "BUY" and price <= stop_loss
    ) or (
        direction == "SELL" and price >= stop_loss
    )
    if sl_hit:
        return _exit(
            f"stop loss hit at {price}",
            "stop loss hit",
        )

    # A close beyond invalidation ends the setup's premise.
    invalidated = (
        direction == "BUY" and price <= invalidation
    ) or (
        direction == "SELL" and price >= invalidation
    )
    if invalidated:
        return _exit(
            f"price closed beyond the invalidation level ({invalidation})",
            "invalidation hit",
        )

    # Second target: the remainder exits here.
    if take_profit_2 is not None:
        tp2_hit = (
            direction == "BUY" and price >= take_profit_2
        ) or (
            direction == "SELL" and price <= take_profit_2
        )
        if tp2_hit:
            return _exit(
                f"second target reached at {price}",
                "second target (TP2) reached",
            )

    # First target: take the partial, move the stop loss to breakeven.
    tp1_hit = (
        direction == "BUY" and price >= take_profit
    ) or (
        direction == "SELL" and price <= take_profit
    )
    if tp1_hit and not trade.get("partial_taken"):
        trade["partial_taken"] = True
        trade["breakeven_moved"] = True
        # The stop loss really does move: from here on, a drop back
        # to entry exits the remainder at breakeven, not at the
        # original stop loss.
        trade["stop_loss"] = entry
        session.trade = trade
        log_instruction(
            session,
            f"Take partial profit — close {trade['partial_percent']}% "
            f"at TP1 ({take_profit}), and move the stop loss to "
            f"breakeven (entry {entry}).",
            rule="partial at first target (TP1)",
        )
        return session

    # Trailing stop (Step 6): after the TP1 partial, trail behind
    # the latest confirmed LTF swing (shared rule in trailing.py,
    # same as backtest + scorecard). MOVE_SL is an instruction to
    # the human with the exact price — never an order.
    if trade.get("partial_taken"):
        if obs.candles:
            proposal = trailed_stop(
                direction=direction,
                current_stop=float(trade["stop_loss"]),
                candles=obs.candles,
                pip_size=session.pip_size,
            )
            if proposal is not None:
                trade["stop_loss"] = proposal.stop
                trade["trailing_stop"] = proposal.stop
                trade["trailing_swing"] = proposal.swing_price
                session.trade = trade
                log_instruction(
                    session,
                    f"MOVE_SL — move the stop loss to "
                    f"{format_price(proposal.stop, session.instrument)} "
                    f"(trailing behind the latest "
                    f"{'swing low' if direction == 'BUY' else 'swing high'} "
                    f"at {format_price(proposal.swing_price, session.instrument)}"
                    f"{', ' + obs.candle_source if obs.candle_source else ''}). "
                    "The app never moves it for you — set it in "
                    "your broker.",
                    rule="trailing stop behind LTF structure (Step 6)",
                    reasons=[
                        f"trailed stop {proposal.stop} behind swing "
                        f"{proposal.swing_price}"
                    ],
                )
                return session
            log_instruction(
                session,
                "Hold — trailing stop checked: no confirmed swing "
                "improves on the current stop "
                f"({format_price(float(trade['stop_loss']), session.instrument)}); "
                "keeping it.",
                rule="hold: no management rule triggered",
            )
            return session
        log_instruction(
            session,
            "Hold — trailing stop unavailable: no lower-timeframe "
            "candles this tick (bridge/OANDA), keeping the stop at "
            f"{format_price(float(trade['stop_loss']), session.instrument)}. "
            "No swing is invented without candles.",
            rule="hold: no management rule triggered",
        )
        return session

    # Breakeven trigger: +1R in the trade's favour.
    breakeven_trigger = trade["breakeven_trigger"]
    be_hit = (
        direction == "BUY" and price >= breakeven_trigger
    ) or (
        direction == "SELL" and price <= breakeven_trigger
    )
    if be_hit and not trade.get("breakeven_moved"):
        trade["breakeven_moved"] = True
        trade["stop_loss"] = entry
        session.trade = trade
        log_instruction(
            session,
            f"Move stop loss to breakeven (entry {entry}) — price "
            f"reached +1R ({breakeven_trigger}).",
            rule="breakeven at +1R",
        )
        return session

    log_instruction(
        session,
        "Hold — trade developing as planned; no plan rule has triggered.",
        rule="hold: no management rule triggered",
    )
    return session


# ----------------------------------------------------------------------
# Session actions
# ----------------------------------------------------------------------


def confirm_entry(
    session: MonitoringSession,
) -> MonitoringSession:
    """Trader confirms the instructed entry: CONFIRMATION -> IN_TRADE."""
    session = session.model_copy(deep=True)
    if session.state is not MonitoringState.CONFIRMATION:
        raise ValueError(
            f"cannot confirm entry from state {session.state.value} — "
            "entry can only be confirmed from CONFIRMATION"
        )
    session.state = MonitoringState.IN_TRADE
    session.trades_today += 1
    trade = session.trade or {}
    log_instruction(
        session,
        f"Entry confirmed — {trade.get('direction', session.direction)} "
        f"{session.instrument} at {trade.get('entry')}. Managing now.",
        rule="trader confirmed entry",
    )
    return session


def decline_entry(session: MonitoringSession) -> MonitoringSession:
    """Trader declines the instructed entry: CONFIRMATION -> WATCHING."""
    session = session.model_copy(deep=True)
    if session.state is not MonitoringState.CONFIRMATION:
        raise ValueError(
            f"cannot decline entry from state {session.state.value} — "
            "only a CONFIRMATION can be declined"
        )
    session.state = MonitoringState.WATCHING
    _clear_setup(session)
    log_instruction(
        session,
        "Entry declined — no chasing. Watching for the next setup.",
        rule="trader declined entry",
    )
    return session


def close_trade_by_trader(
    session: MonitoringSession, exit_price: float
) -> MonitoringSession:
    """Trader closed the open trade in their broker at ``exit_price``.

    Feature 11 ("I closed it"): IN_TRADE / MANAGING -> EXITED.
    The outcome in R comes from the deterministic engine
    (:func:`outcome_in_r`) — entry and stop loss are the session's
    validated levels, the exit price is the trader's only input.
    The caller closes the linked trade plan and the journal entry
    with the same outcome; the next tick then returns the loop to
    WATCHING, exactly as for a loop-detected exit.
    """
    session = session.model_copy(deep=True)
    if session.state not in (
        MonitoringState.IN_TRADE,
        MonitoringState.MANAGING,
    ):
        raise ValueError(
            f"cannot close a trade from state {session.state.value} — "
            "no trade is open"
        )
    trade = session.trade
    if trade is None:
        raise ValueError(
            "cannot close a trade with no validated levels — "
            "the session has no open trade"
        )
    outcome = outcome_in_r(
        str(trade["direction"]),
        float(trade["entry"]),
        _original_stop(trade, session.pip_size),
        exit_price,
        session.pip_size,
    )
    session.state = MonitoringState.EXITED
    session.outcome_r = outcome
    session.exit_reason = f"trader closed the trade at {exit_price}"
    log_instruction(
        session,
        f"Closed by the trader at {exit_price} — outcome "
        f"{outcome:+.2f}R.",
        rule="trader closed the trade",
    )
    return session


def stop_session(session: MonitoringSession) -> MonitoringSession:
    """Stop the session: any state -> IDLE. An open trade plan is left
    as-is — the trader manages it manually from the Trade plans tab."""
    session = session.model_copy(deep=True)
    was_open = session.state in (
        MonitoringState.IN_TRADE,
        MonitoringState.MANAGING,
    )
    session.state = MonitoringState.IDLE
    session.stopped = True
    session.paused = False
    extra = (
        " The open trade plan is left as-is — manage it manually."
        if was_open
        else ""
    )
    log_instruction(
        session,
        f"Session stopped.{extra}",
        rule="trader stopped the session",
    )
    return session


def reset_session(session: MonitoringSession) -> MonitoringSession:
    """Reset the session: any state -> WATCHING, setup forgotten."""
    session = session.model_copy(deep=True)
    if session.stopped or session.state is MonitoringState.IDLE:
        raise ValueError("cannot reset a stopped session")
    session.state = MonitoringState.WATCHING
    session.paused = False
    _clear_setup(session)
    log_instruction(
        session,
        "Session reset — watching for the next setup.",
        rule="session reset",
    )
    return session

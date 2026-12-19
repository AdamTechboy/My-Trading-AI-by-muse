"""Scorecard (audit fix Step 5): measured accuracy of ENTER calls.

Every final ENTER_BUY / ENTER_SELL call the app presents — after the
hard guards, the news guard and the Step 4 ensemble have had their
say — is captured here, whether or not the trader took it, and is
later resolved deterministically against subsequent **closed**
candles. This module is pure: no I/O, no AI judgement, no invented
candles or prices. Callers fetch candles (OANDA server-side, or MT5
bridge candles sent by the browser) and hand them in.

This measured scorecard is the ONLY definition of "higher
probability" the app may display. There is no predicted win rate
anywhere: a hit rate here is hits / resolved calls actually
observed, shown with its sample size and a Wilson 95% interval, and
labelled "too few to judge" under :data:`MIN_SAMPLE_FOR_JUDGEMENT`
resolved calls.

Resolution rules (exactly as implemented in :func:`resolve_call`)
-----------------------------------------------------------------
* **Fill assumption.** ENTER means "enter now": the call is assumed
  filled at its stated entry price at the call timestamp (the same
  assumption the monitoring loop makes when the trader confirms).
  It is not modelled as a pending limit/stop order. Spread,
  slippage and fees are NOT modelled — OANDA/bridge candles are
  mid-price — so measured R is optimistic by roughly the spread.
* **Candles.** Only closed candles whose bar *opens at or after*
  the call timestamp count, on the call's entry timeframe
  (``resolution_timeframe``). The bar that was already forming when
  the call was made is excluded: it contains price action from
  before the call, and crediting it could count a target hit that
  happened before the call existed. A candle flagged incomplete,
  or whose bar has not closed by ``now``, is excluded.
* **Management** mirrors the app's own rules (backtest + monitoring
  loop): 50% partial at TP1 with the stop moved to breakeven
  (effective from the bar *after* the partial), then the Step 6
  trailing stop behind confirmed LTF swings
  (``trailing.trailed_stop``, the same shared rule; updated at a
  bar's close, effective the next bar), remainder to TP2 or the
  trailed stop. With only one target, TP1 is the full exit.
  ``first_hit`` records which of TP1 / TP2 / SL was reached first
  (TP2 in the same bar as TP1 still records TP1 first — price
  crossed TP1 to get there). The stop path is recorded on the
  resolved call (``stop_path``).
* **Same-bar ambiguity is pessimistic.** A bar touching both the
  stop and a target resolves as the stop first (``sl`` before any
  partial, ``tp1_then_stop`` after one). Intrabar order is
  unknowable from OHLC, so the scorecard never takes the flattering
  reading.
* **Gaps fill at the open.** A bar opening beyond the stop exits at
  the open (worse than -1R); a bar opening beyond a target fills
  that target at the open. A gap through the entry price is just
  the first bar opening beyond it — the fill was at entry at call
  time, so the gap is scored by where it lands against stop/target.
* **R** is measured against the planned risk distance
  ``|entry - stop_loss|``: a plain stop-out is exactly -1.0R,
  TP1-then-breakeven is ``0.5 * R(TP1)`` (TP1-then-trailed-stop
  adds ``0.5 * R(trailed stop)``), TP2 is
  ``0.5 * R(TP1) + 0.5 * R(TP2)`` (single-target TP1 is ``R(TP1)``).
* **Expiry.** A call that has not finally resolved within
  ``expiry_bars`` eligible closed bars (default
  :data:`DEFAULT_EXPIRY_BARS`, env ``SCORECARD_EXPIRY_BARS``,
  snapshotted onto the call at capture) is ``expired``. Expired
  and unresolved calls are counted and shown separately and are
  **excluded from the hit-rate and expectancy denominators** —
  the denominator is finally-resolved calls only, so an expired
  call neither inflates nor deflates the measured rate. A partial
  realised before expiry is recorded (``realised_partial_r``) but
  not counted in expectancy.
* **No candles, no resolution.** When candles are unavailable
  (OANDA unconfigured, bridge offline, history not reaching back
  to the call, unsupported timeframe) the call stays
  ``unresolved`` with the reason recorded. A resolution is never
  invented.

Hit definition: TP1 reached before the stop (outcomes ``tp1``,
``tp2`` and ``tp1_then_stop``). Expectancy is the mean
``outcome_r`` over resolved calls.
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone

from feed import Candle
from performance import session_for_time
from risk_engine import pip_size_for_symbol
from trailing import trailed_stop

#: Bars a call gets to resolve before it expires (entry timeframe).
DEFAULT_EXPIRY_BARS = 100

#: Resolved calls needed before a slice is more than "too few".
MIN_SAMPLE_FOR_JUDGEMENT = 30

TOO_FEW_LABEL = "too few to judge"

#: Outcomes that count as finally resolved (the denominator).
RESOLVED_OUTCOMES = ("sl", "tp1", "tp2", "tp1_then_stop")

#: Outcomes where TP1 was reached before the stop (a "hit").
HIT_OUTCOMES = ("tp1", "tp2", "tp1_then_stop")

# App timeframe spellings -> bar duration. Monthly is approximated
# at 30 days for bar-close arithmetic only.
_TIMEFRAME_MINUTES = {
    "M1": 1, "1M": 1,
    "M5": 5, "5M": 5,
    "M15": 15, "15M": 15,
    "M30": 30, "30M": 30,
    "H1": 60, "1H": 60,
    "H4": 240, "4H": 240,
    "D": 1440, "D1": 1440, "1D": 1440,
    "W": 10080, "W1": 10080, "1W": 10080,
    "M": 43200, "MN": 43200, "1MN": 43200, "MONTHLY": 43200,
}


def expiry_bars_from_env() -> int:
    """Expiry window from ``SCORECARD_EXPIRY_BARS`` (default 100).

    A missing/invalid/non-positive value falls back to the default
    rather than expiring every call instantly or never.
    """
    raw = os.environ.get("SCORECARD_EXPIRY_BARS", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_EXPIRY_BARS
    return value if value > 0 else DEFAULT_EXPIRY_BARS


def timeframe_minutes(timeframe: str) -> int | None:
    """Bar duration in minutes, or None for an unknown timeframe."""
    return _TIMEFRAME_MINUTES.get(str(timeframe or "").strip().upper())


def parse_time(stamp: object) -> datetime | None:
    """Parse an ISO timestamp to aware UTC; None when unreadable."""
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def alignment_for(
    direction: str, htf_bias: str | None, ltf_bias: str | None
) -> bool | None:
    """Were HTF and LTF both aligned with the call direction?

    True when both biases point the call's way (bullish for BUY,
    bearish for SELL), False when at least one points against it,
    None when either is missing/neutral/conflicting — unknown is
    recorded as unknown, never guessed.
    """
    want = "bullish" if direction == "BUY" else "bearish"
    against = "bearish" if direction == "BUY" else "bullish"
    biases = [
        str(b or "").strip().lower() for b in (htf_bias, ltf_bias)
    ]
    if any(b == against for b in biases):
        return False
    if all(b == want for b in biases):
        return True
    return None


def build_call(
    *,
    analysis_id: str,
    called_at: str,
    status: str,
    direction: str,
    instrument: str,
    timeframe: str,
    entry: float,
    stop_loss: float,
    take_profits: list[float],
    strategy_keys: list[str],
    strategy_name: str,
    plan_id: str,
    primary_provider: str | None,
    primary_model: str | None,
    second_provider: str | None,
    second_model: str | None,
    second_agreed: bool | None,
    htf_bias: str | None,
    ltf_bias: str | None,
    structure_source: str | None,
    monitoring_session_id: str | None = None,
    expiry_bars: int | None = None,
) -> dict:
    """One captured ENTER call, with everything needed to slice it.

    ``take_profits`` is TP1 first; TP2 is kept only when it is
    genuinely beyond TP1 on the profit side — a malformed second
    target is dropped, never repaired. The record starts
    ``unresolved``; :func:`resolve_call` fills the outcome fields.
    """
    sign = 1.0 if direction == "BUY" else -1.0
    targets = [float(tp) for tp in take_profits if tp is not None]
    tp1 = targets[0] if targets else None
    tp2 = None
    if tp1 is not None and len(targets) > 1:
        candidate = targets[1]
        if sign * (candidate - tp1) > 0:
            tp2 = candidate
    return {
        "analysis_id": analysis_id,
        "monitoring_session_id": monitoring_session_id,
        "called_at": called_at,
        "created_at": called_at,
        "status": status,
        "direction": direction,
        "instrument": instrument,
        "timeframe": timeframe,
        "entry": float(entry),
        "stop_loss": float(stop_loss),
        "tp1": tp1,
        "tp2": tp2,
        "take_profits": targets,
        "strategies": list(strategy_keys),
        "strategy_name": strategy_name,
        "plan_id": plan_id,
        "session": session_for_time(called_at),
        "primary_provider": primary_provider,
        "primary_model": primary_model,
        "second_provider": second_provider,
        "second_model": second_model,
        "second_agreed": second_agreed,
        "htf_bias": htf_bias,
        "ltf_bias": ltf_bias,
        "htf_ltf_aligned": alignment_for(direction, htf_bias, ltf_bias),
        "structure_source": structure_source,
        # Resolution runs on the entry timeframe, from OANDA
        # candles fetched server-side or MT5 bridge candles sent
        # by the browser — whichever reaches the backend first.
        "resolution_timeframe": timeframe,
        "resolution_source": None,
        "expiry_bars": (
            expiry_bars if expiry_bars else expiry_bars_from_env()
        ),
        "resolution_status": "unresolved",
        "outcome": None,
        "first_hit": None,
        "hit_tp1": False,
        "fill_price": float(entry),
        "exit_price": None,
        "outcome_r": None,
        "realised_partial_r": 0.0,
        "bars_scanned": 0,
        "bars_to_resolution": None,
        "resolved_at": None,
        "resolution_seconds": None,
        "unresolved_reason": (
            "waiting for subsequent closed candles"
        ),
        "last_resolution_attempt_at": None,
        "last_resolution_attempt_source": None,
    }


def _r_multiple(
    direction: str, entry: float, risk_distance: float, price: float
) -> float:
    sign = 1.0 if direction == "BUY" else -1.0
    return sign * (price - entry) / risk_distance


def resolve_call(
    call: dict,
    candles: list[Candle],
    *,
    now: datetime | None = None,
    source: str | None = None,
    history_complete_from_call: bool = False,
) -> dict:
    """Resolve one call against closed candles; return an updated copy.

    ``candles`` may include bars from before the call (they are
    filtered out) but must be the real series for the call's
    instrument/timeframe. ``history_complete_from_call`` says the
    series is known to contain every bar since the call (an OANDA
    ``from`` fetch, or a bridge payload that starts before the
    call); without it, a series whose first eligible bar opens
    more than one bar after the call is treated as missing history
    and the call stays unresolved rather than guessing what
    happened in the gap. Already-resolved/expired calls are
    returned unchanged.
    """
    updated = dict(call)
    if updated.get("resolution_status") in ("resolved", "expired"):
        return updated
    now = now or datetime.now(timezone.utc)
    direction = updated.get("direction")
    entry = updated.get("entry")
    stop_loss = updated.get("stop_loss")
    tp1 = updated.get("tp1")
    tp2 = updated.get("tp2")
    called_at = parse_time(updated.get("called_at"))
    minutes = timeframe_minutes(updated.get("resolution_timeframe", ""))
    expiry = int(updated.get("expiry_bars") or DEFAULT_EXPIRY_BARS)

    def unresolved(reason: str, scanned: int = 0) -> dict:
        updated["resolution_status"] = "unresolved"
        updated["unresolved_reason"] = reason
        updated["bars_scanned"] = scanned
        if source:
            updated["last_resolution_attempt_source"] = source
        updated["last_resolution_attempt_at"] = now.isoformat()
        return updated

    if direction not in ("BUY", "SELL") or entry is None \
            or stop_loss is None or tp1 is None or called_at is None:
        return unresolved(
            "call record is missing direction/levels/timestamp — "
            "cannot resolve honestly"
        )
    risk_distance = abs(float(entry) - float(stop_loss))
    if risk_distance <= 0:
        return unresolved("entry equals stop loss — no risk distance")
    if minutes is None:
        return unresolved(
            f"unsupported resolution timeframe "
            f"{updated.get('resolution_timeframe')!r} — no candle "
            "series can be matched to this call"
        )
    bar_span = timedelta(minutes=minutes)

    # Eligible bars: closed, opening at/after the call, oldest
    # first, de-duplicated by open time.
    eligible: list[tuple[datetime, Candle]] = []
    seen: set[datetime] = set()
    for candle in candles or []:
        opened = parse_time(candle.time)
        if opened is None or opened in seen:
            continue
        if candle.complete is False:
            continue
        if opened < called_at:
            continue
        if opened + bar_span > now:
            continue  # bar has not closed yet
        seen.add(opened)
        eligible.append((opened, candle))
    eligible.sort(key=lambda item: item[0])

    if not eligible:
        return unresolved(
            f"no closed {updated.get('resolution_timeframe')} candles "
            "after the call yet"
        )
    if not history_complete_from_call and \
            eligible[0][0] > called_at + bar_span:
        return unresolved(
            "candle history supplied does not reach back to the "
            "call — what happened in the missing bars is unknown"
        )

    sign = 1.0 if direction == "BUY" else -1.0
    entry_f, stop_f, tp1_f = float(entry), float(stop_loss), float(tp1)
    tp2_f = float(tp2) if tp2 is not None else None
    partial_taken = False
    partial_r = 0.0
    first_hit: str | None = None
    # Stop in force, updated at bar closes after TP1 (breakeven,
    # then trailing). stop_path records every move (Step 6).
    current_stop = stop_f
    stop_path: list[dict] = []

    def finish(
        outcome: str,
        exit_price: float,
        outcome_r: float,
        bar_index: int,
        opened: datetime,
        hit: str | None,
    ) -> dict:
        resolved_at = opened + bar_span
        updated.update(
            {
                "resolution_status": "resolved",
                "outcome": outcome,
                "first_hit": hit,
                "hit_tp1": outcome in HIT_OUTCOMES,
                "exit_price": round(float(exit_price), 10),
                "outcome_r": round(float(outcome_r), 4),
                "realised_partial_r": round(float(partial_r), 4),
                "bars_scanned": bar_index + 1,
                "bars_to_resolution": bar_index + 1,
                "resolved_at": resolved_at.isoformat(),
                "resolution_seconds": int(
                    (resolved_at - called_at).total_seconds()
                ),
                "resolution_source": source,
                "stop_path": stop_path,
                "final_stop_loss": current_stop,
                "unresolved_reason": None,
                "last_resolution_attempt_at": now.isoformat(),
                "last_resolution_attempt_source": source,
            }
        )
        return updated

    for index, (opened, bar) in enumerate(eligible[:expiry]):
        # The stop in force this bar: original SL before the TP1
        # partial; breakeven then trailed stop from the bar after
        # it (moves happen at bar closes, below).
        stop = current_stop
        stop_touched = (
            bar.low <= stop if direction == "BUY" else bar.high >= stop
        )
        tp1_touched = (
            bar.high >= tp1_f if direction == "BUY" else bar.low <= tp1_f
        )
        tp2_touched = tp2_f is not None and (
            bar.high >= tp2_f if direction == "BUY" else bar.low <= tp2_f
        )
        # Gap through the stop: the bar opens beyond it, so the
        # exit is the open, worse than the stop price.
        if sign * (bar.open - stop) < 0:
            remainder_r = _r_multiple(
                direction, entry_f, risk_distance, bar.open
            )
            if partial_taken:
                return finish(
                    "tp1_then_stop", bar.open,
                    partial_r + 0.5 * remainder_r, index, opened, "tp1",
                )
            return finish(
                "sl", bar.open, remainder_r, index, opened, "sl"
            )
        # Same-bar stop + target: pessimistic — stop first.
        if stop_touched:
            remainder_r = _r_multiple(
                direction, entry_f, risk_distance, stop
            )
            if partial_taken:
                return finish(
                    "tp1_then_stop", stop,
                    partial_r + 0.5 * remainder_r, index, opened, "tp1",
                )
            return finish("sl", stop, remainder_r, index, opened, "sl")
        if tp2_touched and tp2_f is not None:
            # TP1 fills at the open when the bar gapped beyond it.
            if not partial_taken:
                tp1_fill = (
                    bar.open if sign * (bar.open - tp1_f) > 0 else tp1_f
                )
                partial_r = 0.5 * _r_multiple(
                    direction, entry_f, risk_distance, tp1_fill
                )
            tp2_fill = (
                bar.open if sign * (bar.open - tp2_f) > 0 else tp2_f
            )
            remainder_r = 0.5 * _r_multiple(
                direction, entry_f, risk_distance, tp2_fill
            )
            return finish(
                "tp2", tp2_fill, partial_r + remainder_r,
                index, opened, "tp1",
            )
        if tp1_touched and not partial_taken:
            tp1_fill = (
                bar.open if sign * (bar.open - tp1_f) > 0 else tp1_f
            )
            if tp2_f is None:
                return finish(
                    "tp1", tp1_fill,
                    _r_multiple(
                        direction, entry_f, risk_distance, tp1_fill
                    ),
                    index, opened, "tp1",
                )
            partial_taken = True
            first_hit = "tp1"
            partial_r = 0.5 * _r_multiple(
                direction, entry_f, risk_distance, tp1_fill
            )
            # Breakeven stop applies from the next bar (see module
            # docstring); this bar cannot also stop the remainder,
            # and trailing starts the bar after that.
            current_stop = entry_f
            stop_path.append(
                {"bar": index, "stop": entry_f,
                 "reason": "breakeven at TP1 partial"}
            )
            continue
        if partial_taken:
            # Trailing update at this bar's close, effective next
            # bar — shared rule, swings from eligible candles so
            # far (no lookahead, no pre-call bars credited).
            proposal = trailed_stop(
                direction=direction,
                current_stop=current_stop,
                candles=[c for _, c in eligible[: index + 1]],
                pip_size=pip_size_for_symbol(
                    str(updated.get("instrument") or "")
                ),
            )
            if proposal is not None:
                current_stop = proposal.stop
                stop_path.append(
                    {"bar": index, "stop": proposal.stop,
                     "reason": "trailing behind LTF swing "
                               f"{proposal.swing_price}"}
                )

    scanned = min(len(eligible), expiry)
    if len(eligible) >= expiry:
        updated.update(
            {
                "resolution_status": "expired",
                "outcome": "expired_open",
                "first_hit": first_hit,
                "hit_tp1": partial_taken,
                "realised_partial_r": round(float(partial_r), 4),
                "stop_path": stop_path,
                "final_stop_loss": current_stop,
                "bars_scanned": scanned,
                "resolution_source": source,
                "unresolved_reason": None,
                "last_resolution_attempt_at": now.isoformat(),
                "last_resolution_attempt_source": source,
            }
        )
        return updated
    return unresolved(
        f"waiting for closed {updated.get('resolution_timeframe')} "
        f"candles: {scanned}/{expiry} bars since the call, "
        "neither target nor stop finally hit yet",
        scanned=scanned,
    )


# ----------------------------------------------------------------------
# Slicing / summary maths
# ----------------------------------------------------------------------


def wilson_interval(hits: int, resolved: int) -> tuple[float, float] | None:
    """Wilson 95% interval for a hit rate; None with no resolved calls."""
    if resolved <= 0:
        return None
    z = 1.96
    p = hits / resolved
    denom = 1 + z * z / resolved
    centre = (p + z * z / (2 * resolved)) / denom
    margin = (
        z
        * math.sqrt(
            p * (1 - p) / resolved + z * z / (4 * resolved * resolved)
        )
        / denom
    )
    return (
        round(max(0.0, centre - margin), 4),
        round(min(1.0, centre + margin), 4),
    )


def _group_stats(calls: list[dict]) -> dict:
    """Hit rate / expectancy for one slice, denominator documented.

    Denominator = finally-resolved calls only. Expired and
    unresolved calls are counted separately and never enter the
    hit-rate or expectancy maths.
    """
    resolved = [
        c for c in calls if c.get("outcome") in RESOLVED_OUTCOMES
    ]
    expired = sum(
        1 for c in calls if c.get("resolution_status") == "expired"
    )
    unresolved = sum(
        1 for c in calls if c.get("resolution_status") == "unresolved"
    )
    hits = sum(1 for c in resolved if c.get("outcome") in HIT_OUTCOMES)
    outcomes_r = [float(c.get("outcome_r") or 0.0) for c in resolved]
    interval = wilson_interval(hits, len(resolved))
    return {
        "calls": len(calls),
        "resolved": len(resolved),
        "expired": expired,
        "unresolved": unresolved,
        "hits": hits,
        "hit_rate": (
            round(hits / len(resolved), 4) if resolved else None
        ),
        "hit_rate_wilson_95": (
            {"low": interval[0], "high": interval[1]}
            if interval
            else None
        ),
        "expectancy_r": (
            round(sum(outcomes_r) / len(outcomes_r), 4)
            if outcomes_r
            else None
        ),
        "total_r": round(sum(outcomes_r), 4),
        "sample_size": len(resolved),
        "too_few_to_judge": len(resolved) < MIN_SAMPLE_FOR_JUDGEMENT,
        "sample_label": (
            TOO_FEW_LABEL
            if len(resolved) < MIN_SAMPLE_FOR_JUDGEMENT
            else "measured sample"
        ),
    }


def _slice(calls: list[dict], keys_for) -> dict[str, dict]:
    groups: dict[str, list[dict]] = {}
    for call in calls:
        for key in keys_for(call):
            groups.setdefault(str(key), []).append(call)
    return {name: _group_stats(groups[name]) for name in sorted(groups)}


def _model_label(call: dict) -> str:
    provider = call.get("primary_provider") or "unknown provider"
    model = call.get("primary_model") or "unknown model"
    return f"{provider}/{model}"


def _second_label(call: dict) -> str:
    agreed = call.get("second_agreed")
    if agreed is True:
        return "second model agreed"
    if agreed is False:
        return "second model disagreed"
    return "single model (no second opinion)"


def _alignment_label(call: dict) -> str:
    aligned = call.get("htf_ltf_aligned")
    if aligned is True:
        return "HTF and LTF aligned"
    if aligned is False:
        return "HTF/LTF not aligned"
    return "alignment unknown"


SCORECARD_NOTE = (
    "Measured from every ENTER call the app presented, taken or "
    "not, resolved deterministically against subsequent closed "
    "candles on the entry timeframe. Hit = TP1 reached before the "
    "stop (50% partial at TP1, breakeven stop, remainder to TP2). "
    "Hit-rate and expectancy denominators are finally-resolved "
    "calls only; expired and unresolved calls are counted "
    "separately and excluded. Same-bar stop+target resolves "
    "pessimistically (stop first). Mid-price candles, no spread, "
    "slippage or fees modelled — real fills would be worse. This "
    "measured rate is the only probability the app displays; "
    "there is no predicted win rate."
)


def summarize(calls: list[dict]) -> dict:
    """The GET /scorecard payload: overall + slices + the calls.

    Strategy slices count a call under every strategy the plan had
    selected, so strategy slices can sum to more than the overall
    call count — each slice answers "calls made while this
    strategy was active".
    """
    ordered = sorted(calls, key=lambda c: c.get("called_at", ""))
    outcome_counts: dict[str, int] = {}
    for call in ordered:
        outcome = call.get("outcome") or "unresolved"
        outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
    return {
        "overall": _group_stats(ordered),
        "outcome_counts": outcome_counts,
        "by_strategy": _slice(
            ordered,
            lambda c: c.get("strategies") or ["unknown"],
        ),
        "by_session": _slice(
            ordered, lambda c: [c.get("session") or "Unknown"]
        ),
        "by_instrument": _slice(
            ordered, lambda c: [c.get("instrument") or "Unknown"]
        ),
        "by_model": _slice(ordered, lambda c: [_model_label(c)]),
        "by_second_model": _slice(
            ordered, lambda c: [_second_label(c)]
        ),
        "by_htf_ltf_alignment": _slice(
            ordered, lambda c: [_alignment_label(c)]
        ),
        "min_sample_for_judgement": MIN_SAMPLE_FOR_JUDGEMENT,
        "default_expiry_bars": expiry_bars_from_env(),
        "note": SCORECARD_NOTE,
        "calls": list(reversed(ordered)),
    }

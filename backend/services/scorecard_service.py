"""Scorecard service layer (Phase R2): ENTER-call capture and
deterministic resolution against closed candles. Callable without
HTTP. Moved verbatim from main.py; no behaviour change.
"""

import scorecard
from datetime import (
    datetime,
    timezone,
)
from fastapi import HTTPException
from feed import (
    FeedError,
    OandaFeed,
    UnsupportedTimeframeError,
    oanda_granularity,
)
from rulebook import selected_strategy_keys
from store import ScorecardStore
from structure import parse_candles_json


# ------------------------------------------------- scorecard (Step 5)
# Every final ENTER_BUY / ENTER_SELL call — after guards, news and
# the ensemble — is captured whether or not the trader took it, and
# resolved later against subsequent closed candles (OANDA fetched
# server-side on Scorecard load / monitoring tick, or MT5 bridge
# candles the browser sends to POST /scorecard/resolve). Resolution
# is deterministic code (scorecard.resolve_call), never AI judgement
# and never fabricated candles: with no candles a call stays
# unresolved with the reason recorded. This measured scorecard is
# the only "probability" the app displays. See docs/SCORECARD.md.


def _bias_for(structured, timeframe: str | None) -> str | None:
    """The model's bias for one timeframe, or None when not given."""
    if timeframe is None:
        return None
    for item in structured.timeframe_bias:
        if item.timeframe == timeframe:
            return item.bias
    return None


def _capture_scorecard_call(
    scorecard_store: ScorecardStore,
    *,
    record: dict,
    plan,
    structured,
    status: str,
    levels: dict | None,
    ensemble: dict,
    ai_calls: list[dict],
    structure_source: str | None,
    monitoring_session_id: str | None,
    timeframe: str,
) -> str | None:
    """Capture a final ENTER call for the scorecard; return its id.

    Only a call that survived every guard (final status ENTER_*
    with engine-approved levels) is captured — that is the call
    the app actually presented. A model proposal downgraded to
    WAIT was never presented as an entry and is not scored.
    """
    if status not in ("ENTER_BUY", "ENTER_SELL") or not levels:
        return None
    trade = structured.trade
    take_profits = [levels["take_profit"]]
    if trade is not None and len(trade.take_profits) > 1:
        take_profits += list(trade.take_profits[1:])
    primary = ai_calls[0] if ai_calls else {}
    second = next(
        (c for c in ai_calls if c.get("role") == "second"), {}
    )
    htf_timeframe = plan.timeframes[0] if plan.timeframes else None
    call = scorecard.build_call(
        analysis_id=record["id"],
        called_at=record["created_at"],
        status=status,
        direction=structured.direction,
        instrument=structured.symbol,
        timeframe=timeframe,
        entry=levels["entry"],
        stop_loss=levels["stop_loss"],
        take_profits=take_profits,
        strategy_keys=selected_strategy_keys(plan),
        strategy_name=plan.name,
        plan_id=plan.id,
        primary_provider=primary.get("provider"),
        primary_model=primary.get("model"),
        second_provider=second.get("provider"),
        second_model=second.get("model"),
        second_agreed=ensemble.get("agreed"),
        htf_bias=_bias_for(structured, htf_timeframe),
        ltf_bias=_bias_for(structured, timeframe),
        structure_source=structure_source,
        monitoring_session_id=monitoring_session_id,
    )
    return scorecard_store.record(call)["id"]


def _mark_scorecard_unresolved(
    scorecard_store: ScorecardStore,
    call: dict,
    reason: str,
    source: str,
) -> None:
    """Record why a call could not resolve on this attempt."""
    updated = dict(call)
    updated["unresolved_reason"] = reason
    updated["last_resolution_attempt_at"] = datetime.now(
        timezone.utc
    ).isoformat()
    updated["last_resolution_attempt_source"] = source
    scorecard_store.update(updated)


def _attempt_scorecard_resolution_oanda(
    scorecard_store: ScorecardStore,
    oanda_feed: OandaFeed | None,
    *,
    instrument: str | None = None,
    mark_unconfigured: bool = True,
) -> dict:
    """Resolve unresolved calls against OANDA closed candles.

    Grouped by instrument/timeframe: one ``candles_from`` fetch per
    group, from the earliest call, sized to cover the group's age
    (capped at OANDA's 5000-bar count — the oldest calls resolve
    or expire first, then the window moves forward). A feed
    failure marks the group's calls unresolved with the reason;
    it never raises into the caller and never invents candles.
    """
    stats = {"source": "oanda", "attempted": 0, "resolved": 0,
             "expired": 0, "errors": []}
    pending = [
        call for call in scorecard_store.unresolved()
        if instrument is None or call.get("instrument") == instrument
    ]
    if not pending:
        return stats
    if oanda_feed is None:
        reason = (
            "OANDA candles unavailable: OANDA_API_KEY / "
            "OANDA_ACCOUNT_ID are not set on the backend, and no "
            "MT5 bridge candles have been supplied"
        )
        stats["errors"].append(reason)
        if mark_unconfigured:
            for call in pending:
                _mark_scorecard_unresolved(
                    scorecard_store, call, reason, "oanda"
                )
        return stats
    groups: dict[tuple, list[dict]] = {}
    for call in pending:
        key = (call.get("instrument"), call.get("resolution_timeframe"))
        groups.setdefault(key, []).append(call)
    now = datetime.now(timezone.utc)
    for (symbol, timeframe), calls in groups.items():
        stats["attempted"] += len(calls)
        minutes = scorecard.timeframe_minutes(timeframe or "")
        if minutes is None:
            for call in calls:
                scorecard_store.update(
                    scorecard.resolve_call(
                        call, [], now=now, source="oanda"
                    )
                )
            continue
        earliest = min(c.get("called_at", "") for c in calls)
        earliest_dt = scorecard.parse_time(earliest)
        elapsed_bars = 0
        if earliest_dt is not None:
            elapsed_bars = int(
                (now - earliest_dt).total_seconds() // (minutes * 60)
            )
        count = min(
            5000,
            max(
                max(int(c.get("expiry_bars") or 100) for c in calls),
                elapsed_bars + 2,
            ),
        )
        try:
            candles = oanda_feed.candles_from(
                symbol, timeframe, earliest, count
            )
        except FeedError as exc:
            reason = f"OANDA candles unavailable: {exc}"
            stats["errors"].append(reason)
            for call in calls:
                _mark_scorecard_unresolved(
                    scorecard_store, call, reason, "oanda"
                )
            continue
        for call in calls:
            updated = scorecard.resolve_call(
                call,
                candles,
                now=now,
                source="oanda",
                history_complete_from_call=True,
            )
            scorecard_store.update(updated)
            if updated["resolution_status"] == "resolved":
                stats["resolved"] += 1
            elif updated["resolution_status"] == "expired":
                stats["expired"] += 1
    return stats


def _compact_symbol(symbol: object) -> str:
    return "".join(
        ch for ch in str(symbol or "").upper() if ch.isalnum()
    )


def _attempt_scorecard_resolution_bridge(
    scorecard_store: ScorecardStore, candles_json: str
) -> dict:
    """Resolve unresolved calls against browser-sent bridge candles.

    Only calls matching the payload's symbol and timeframe (M15 and
    15M are the same bar) are attempted. History counts as
    complete for a call only when the payload starts at or before
    the call — a recent-only payload that starts after the call
    cannot prove what happened in between, so that call stays
    unresolved with the reason (see scorecard.resolve_call).
    """
    parsed = parse_candles_json(candles_json)
    if parsed is None:
        raise HTTPException(
            status_code=422, detail="candles_json has no candles"
        )
    candles = sorted(
        parsed["candles"],
        key=lambda c: scorecard.parse_time(c.time)
        or datetime.max.replace(tzinfo=timezone.utc),
    )
    try:
        payload_granularity = oanda_granularity(parsed["timeframe"])
    except UnsupportedTimeframeError:
        payload_granularity = None
    stats = {"source": "mt5_bridge", "attempted": 0, "resolved": 0,
             "expired": 0, "errors": []}
    now = datetime.now(timezone.utc)
    first_candle_at = (
        scorecard.parse_time(candles[0].time) if candles else None
    )
    for call in scorecard_store.unresolved():
        if _compact_symbol(call.get("instrument")) != _compact_symbol(
            parsed["symbol"]
        ):
            continue
        try:
            call_granularity = oanda_granularity(
                call.get("resolution_timeframe") or ""
            )
        except UnsupportedTimeframeError:
            call_granularity = None
        if payload_granularity is None or \
                call_granularity != payload_granularity:
            continue
        stats["attempted"] += 1
        called_at = scorecard.parse_time(call.get("called_at"))
        complete = bool(
            first_candle_at is not None
            and called_at is not None
            and first_candle_at <= called_at
        )
        updated = scorecard.resolve_call(
            call,
            candles,
            now=now,
            source="mt5_bridge",
            history_complete_from_call=complete,
        )
        scorecard_store.update(updated)
        if updated["resolution_status"] == "resolved":
            stats["resolved"] += 1
        elif updated["resolution_status"] == "expired":
            stats["expired"] += 1
    if stats["attempted"] == 0:
        stats["errors"].append(
            "bridge candles matched no unresolved scorecard call "
            f"({parsed['symbol']} {parsed['timeframe']})"
        )
    return stats

"""Analysis service layer (Phase R2): structure resolution, analysis
context loading, the vision call, second opinion and ensemble
downgrade. Callable without HTTP — routers pass stores/providers in
and translate results/errors to responses. Moved verbatim from
main.py; no behaviour change.
"""

import time
from ai_usage import (
    AiCostCapError,
    check_daily_cap,
    daily_cap_from_env,
    estimate_cost_usd,
    estimated_call_cost_usd,
)
from analysis import (
    STRUCTURED_ANALYSIS_TOOL,
    compare_second_opinion,
    day_totals,
    format_history_context,
    parse_structured_analysis,
)
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from feed import (
    FeedError,
    OandaFeed,
)
from store import (
    AiUsageStore,
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    TradePlanStore,
)
from structure import (
    analyse_structure,
    format_structure_for_prompt,
    parse_candles_json,
)
from vision import (
    VisionImage,
    VisionParseError,
    VisionProvider,
    VisionProviderError,
)


def _structure_from_candles_json(
    candles_json: str | None,
) -> dict | None:
    """Measure structure from an optional candles JSON payload.

    The payload is ``{"symbol", "timeframe", "candles": [...]}``
    — the candles the frontend fetched from the MT5 bridge. The
    backend cannot reach the bridge (it lives on the user's
    machine), so the candles arrive with the analysis call. ``None``
    (no payload sent) means no structure block — the prompt is
    unchanged. A malformed payload is a 422, raised before any
    provider call.
    """
    if candles_json is None:
        return None
    try:
        parsed = parse_candles_json(candles_json)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if parsed is None:
        return None
    try:
        return analyse_structure(
            parsed["candles"],
            symbol=parsed["symbol"],
            timeframe=parsed["timeframe"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# Candles fetched per plan timeframe for server-side structure.
# 100 closed bars is enough for swings/BOS/FVG/OB measurement
# without a heavy payload; the feed caches them briefly.
OANDA_STRUCTURE_CANDLE_LIMIT = 100


def _resolve_structure(
    candles_json: str | None,
    plan,
    oanda_feed: OandaFeed | None,
) -> dict:
    """Measured structure with source priority (Step 2).

    1. **MT5 bridge candles** sent with the call (``candles_json``)
       — the trader's own terminal data wins.
    2. **OANDA candles fetched by the server** for the plan's
       first instrument across the plan's timeframes — so the
       deployed app has exact structure without the bridge. The
       primary result is the first plan timeframe that measures;
       the other timeframes ride along as bias summaries.
    3. **Screenshots only** — no structure block. An OANDA failure
       degrades to this with ``error`` naming why; it never
       fabricates candles and never blocks the analysis.

    A malformed ``candles_json`` is still a 422 (client error),
    raised before any provider call.
    """
    if candles_json is not None and str(candles_json).strip():
        result = _structure_from_candles_json(candles_json)
        if result is not None:
            result["source"] = "mt5_bridge"
            return {
                "result": result,
                "source": "mt5_bridge",
                "error": None,
                "text": format_structure_for_prompt(result),
            }
    if oanda_feed is None:
        return {"result": None, "source": None, "error": None, "text": ""}
    instrument = (plan.instruments or ["EUR/USD"])[0]
    timeframes = list(dict.fromkeys(plan.timeframes or ["15M"]))
    measured: dict[str, dict] = {}
    errors: list[str] = []
    for timeframe in timeframes:
        try:
            candles = oanda_feed.recent_candles(
                instrument, timeframe, OANDA_STRUCTURE_CANDLE_LIMIT
            )
            measured[timeframe] = analyse_structure(
                candles, symbol=instrument, timeframe=timeframe
            )
        except (FeedError, ValueError) as exc:
            errors.append(f"{timeframe}: {exc}")
    if not measured:
        return {
            "result": None,
            "source": None,
            "error": (
                "OANDA structure unavailable, screenshots only — "
                + "; ".join(errors)
            ),
            "text": "",
        }
    primary_tf = next(tf for tf in timeframes if tf in measured)
    result = measured[primary_tf]
    result["source"] = "oanda"
    result["timeframe_structures"] = {
        tf: {
            "bias": item["bias"],
            "candle_count": item["candle_count"],
            "current_price": item["current_price"],
            "candles_end": item["candles_end"],
        }
        for tf, item in measured.items()
    }
    text = format_structure_for_prompt(result)
    others = [tf for tf in timeframes if tf in measured and tf != primary_tf]
    if others:
        summary = "; ".join(
            f"{tf} bias {measured[tf]['bias']} "
            f"({measured[tf]['candle_count']} closed candles)"
            for tf in others
        )
        text = (
            f"{text}\nOther plan timeframes measured from OANDA "
            f"candles: {summary}."
        )
    return {
        "result": result,
        "source": "oanda",
        "error": ("; ".join(errors) or None),
        "text": text,
    }


def _load_analysis_context(
    *,
    plan,
    monitoring_session_id: str | None,
    monitoring_store: MonitoringSessionStore,
    analysis_store: AnalysisStore,
    trade_plan_store: TradePlanStore,
    journal_store: JournalStore,
) -> dict:
    """Previous instructions, open trade and daily totals for one call.

    Feature 3: the model gets the previous 5 instructions plus any
    open trade so it stays consistent instead of flip-flopping.
    The data comes only from records that already exist:

    * With a monitoring session: the last 5 entries of the
      session's append-only instruction log (oldest first), the
      session's open trade (IN_TRADE / MANAGING), and the session's
      ``trades_today`` — the session is the source of truth for the
      day's count in the live flow.
    * Without one (the one-shot Analyse tab): the last 5 analyses
      for this plan, an active trade plan for this strategy as the
      open trade, and the day's totals from closed journal entries.

    Returns ``history_text`` ("" when there is nothing), the
    ``open_trade`` dict or None, ``trades_today`` and
    ``daily_net_r`` for the hard guards. Raises 404 for an unknown
    monitoring session id.
    """
    previous: list[dict] = []
    open_trade: dict | None = None
    trades_today = 0
    if monitoring_session_id is not None:
        session = monitoring_store.get(monitoring_session_id)
        if session is None:
            raise HTTPException(
                status_code=404, detail="monitoring session not found"
            )
        for entry in (session.get("instruction_log") or [])[-5:]:
            previous.append(
                {
                    "instruction": entry.get("instruction", ""),
                    "state": entry.get("state", ""),
                    "rule": entry.get("rule", ""),
                }
            )
        trades_today = int(session.get("trades_today") or 0)
        if session.get("state") in ("IN_TRADE", "MANAGING"):
            trade = session.get("trade")
            if isinstance(trade, dict):
                open_trade = dict(trade)
    else:
        for record in analysis_store.list(limit=50):
            if record.get("strategy_id") != plan.id:
                continue
            previous.append(
                {
                    "instruction": record.get("spoken_instruction")
                    or record.get("verdict", ""),
                    "state": record.get("status")
                    or record.get("verdict", ""),
                    "rule": "previous analysis",
                }
            )
            if len(previous) >= 5:
                break
        previous.reverse()
        for trade_plan in trade_plan_store.list(limit=50):
            if (
                trade_plan.get("strategy_id") == plan.id
                and trade_plan.get("status") == "active"
            ):
                open_trade = {
                    "direction": trade_plan.get("direction"),
                    "entry": trade_plan.get("entry"),
                    "stop_loss": trade_plan.get("stop_loss"),
                    "take_profit": trade_plan.get("take_profit"),
                    "invalidation": trade_plan.get("invalidation"),
                }
                break
    trades_today_journal, daily_net_r = day_totals(
        journal_store.list(limit=200), plan.name
    )
    if monitoring_session_id is None:
        trades_today = trades_today_journal
    return {
        "history_text": format_history_context(previous, open_trade),
        "history_count": len(previous),
        "open_trade": open_trade,
        "trades_today": trades_today,
        "daily_net_r": daily_net_r,
    }



# ------------------------------------------------- multi-model (Step 4)
# Primary reads every chart. When ANALYSIS_SECOND_PROVIDER is
# configured, the second model gets the SAME images + prompt, but
# only when the guarded primary status is ENTER_* or GET_READY.
# ENTER stands only when both models agree on direction and on
# entry/stop/target within 0.25 x ATR (ATR measured from
# structure/feed candles; documented fallback in analysis.py).
# Disagreement / second model down / cap-blocked second call all
# downgrade to WAIT. The ensemble only ever downgrades: guards,
# engine veto and news guard run first and override both models.
# Every call is tracked (tokens, latency, cost estimate) and the
# hard AI_DAILY_COST_CAP is checked BEFORE each call.


def _run_vision_call(
    provider: VisionProvider,
    *,
    role: str,
    images: list[VisionImage],
    prompt: str,
    usage_store: AiUsageStore,
) -> tuple[dict, dict]:
    """One tracked, cap-checked vision call (blocking; threadpool).

    Raises AiCostCapError before any call that would exceed
    AI_DAILY_COST_CAP. Returns (raw structured dict, call record).
    The call is recorded in the daily counter even when the
    provider fails (tokens may be unknown then — estimate floor).
    """
    provider_name = getattr(provider, "provider_name", "unknown")
    cap = daily_cap_from_env()
    check_daily_cap(
        spent_today_usd=usage_store.today_summary(cap)[
            "estimated_cost_usd"
        ],
        estimated_call_usd=estimated_call_cost_usd(
            provider_name, prompt=prompt, image_count=len(images)
        ),
        cap_usd=cap,
    )
    started = time.monotonic()
    ok = True
    try:
        raw = provider.analyse_multi(
            images, prompt, [STRUCTURED_ANALYSIS_TOOL]
        )
    except Exception:
        ok = False
        raise
    finally:
        last = getattr(provider, "last_call", None) or {}
        input_tokens = last.get("input_tokens")
        output_tokens = last.get("output_tokens")
        call = {
            "role": role,
            "provider": last.get("provider") or provider_name,
            "model": last.get("model")
            or getattr(provider, "model", None),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": last.get("latency_ms")
            if last.get("latency_ms") is not None
            else round((time.monotonic() - started) * 1000),
            "estimated_cost_usd": estimate_cost_usd(
                provider_name, input_tokens, output_tokens
            ),
            "ok": ok and bool(last.get("ok", True)),
        }
        usage_store.record_call(call)
    return raw, call


async def _second_opinion(
    *,
    second_provider: VisionProvider | None,
    second_error: str | None,
    primary_structured,
    guarded_status: str,
    images: list[VisionImage],
    prompt: str,
    atr: float | None,
    usage_store: AiUsageStore,
    ai_calls: list[dict],
) -> dict:
    """Run (or honestly skip) the second opinion; never upgrades.

    Returns the additive ``ensemble`` dict stored with the analysis
    (both readings included when the second model answered).
    ``agreed`` is None when no second opinion was needed/called,
    False when ENTER/GET_READY must downgrade to WAIT.
    """
    configured = second_provider is not None or second_error is not None
    base = {
        "configured": configured,
        "called": False,
        "agreed": None,
        "reason": "",
        "primary_reading": primary_structured.model_dump(by_alias=True),
        "second_reading": None,
    }
    if not configured:
        base["reason"] = (
            "single-model mode: ANALYSIS_SECOND_PROVIDER is not set"
        )
        return base
    if guarded_status not in ("ENTER_BUY", "ENTER_SELL", "GET_READY"):
        base["reason"] = (
            "second opinion not called: guarded primary status is "
            f"{guarded_status} (only ENTER/GET_READY proposals are "
            "confirmed; guards override both models)"
        )
        return base
    if second_error is not None or second_provider is None:
        base["agreed"] = False
        base["reason"] = (
            "models disagree — second opinion unavailable: "
            f"{second_error or 'second provider not configured'} "
            "WAIT until the second provider is configured."
        )
        return base
    base["called"] = True
    try:
        raw, call = await run_in_threadpool(
            _run_vision_call,
            second_provider,
            role="second",
            images=images,
            prompt=prompt,
            usage_store=usage_store,
        )
    except AiCostCapError as exc:
        base["agreed"] = False
        base["reason"] = (
            "models disagree — second opinion blocked: " + str(exc)
        )
        return base
    except (VisionProviderError, VisionParseError) as exc:
        # The failed call was still tracked by _run_vision_call;
        # rebuild its record from the provider for ai_calls.
        last = getattr(second_provider, "last_call", None) or {}
        ai_calls.append(
            {
                "role": "second",
                "provider": last.get("provider")
                or getattr(second_provider, "provider_name", "unknown"),
                "model": last.get("model")
                or getattr(second_provider, "model", None),
                "input_tokens": last.get("input_tokens"),
                "output_tokens": last.get("output_tokens"),
                "latency_ms": last.get("latency_ms"),
                "estimated_cost_usd": estimate_cost_usd(
                    getattr(second_provider, "provider_name", "unknown"),
                    last.get("input_tokens"),
                    last.get("output_tokens"),
                ),
                "ok": False,
            }
        )
        base["agreed"] = False
        base["reason"] = (
            "models disagree — second model failed, so the entry "
            f"cannot be confirmed: {exc}"
        )
        return base
    ai_calls.append(call)
    try:
        second_structured = parse_structured_analysis(raw)
    except VisionParseError as exc:
        base["agreed"] = False
        base["reason"] = (
            "models disagree — second model returned unreadable "
            f"structured output, so the entry cannot be confirmed: {exc}"
        )
        return base
    base["second_reading"] = second_structured.model_dump(by_alias=True)
    comparison = compare_second_opinion(
        primary_structured, second_structured, atr=atr
    )
    base.update(comparison)
    return base


def _apply_ensemble_downgrade(
    *, status: str, verdict: str, levels, risk_numbers, reasons: list,
    ensemble: dict,
) -> tuple[str, str, object, object, list]:
    """Disagreement downgrades ENTER/GET_READY to WAIT, levels off."""
    if ensemble.get("agreed") is False and status in (
        "ENTER_BUY",
        "ENTER_SELL",
        "GET_READY",
    ):
        return (
            "WAIT",
            "NO TRADE",
            None,
            None,
            list(reasons) + [f"guard: {ensemble['reason']}"],
        )
    return status, verdict, levels, risk_numbers, reasons

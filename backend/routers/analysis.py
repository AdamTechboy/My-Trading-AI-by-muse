"""Analysis router (Phase R2): screenshot + multi-timeframe
analysis, analysis history, AI usage, and the structure endpoint
(separate router object, included at its original route-table
position). Domain logic lives in services/analysis_service.py.
Moved verbatim from main.py.
"""

from ai_usage import (
    AiCostCapError,
    daily_cap_from_env,
)
from analysis import (
    MultiTimeframeFrame,
    build_multitimeframe_prompt,
    build_vision_prompt,
    finalise_structured,
    frame_label,
    parse_structured_analysis,
)
from auth import require_auth
from deps import (
    _emit_notification,
    _kill_switch,
    get_ai_usage_store,
    get_analysis_store,
    get_journal_store,
    get_monitoring_store,
    get_news_service_dep,
    get_notification_store,
    get_oanda_feed_dep,
    get_safety_store,
    get_scorecard_store,
    get_second_vision_provider_dep,
    get_store,
    get_trade_plan_store,
    get_vision_provider_dep,
)
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from feed import (
    Candle,
    OandaFeed,
)
from hardening import (
    analysis_rate_limit,
    kill_switch_reason,
)
from models import (
    NotificationType,
    StructureAnalyseRequest,
)
from news_calendar import (
    NewsCalendarService,
    evaluate_for_plan,
)
from services.analysis_service import (
    _apply_ensemble_downgrade,
    _load_analysis_context,
    _resolve_structure,
    _run_vision_call,
    _second_opinion,
)
from services.scorecard_service import _capture_scorecard_call
from store import (
    AiUsageStore,
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    SafetyStore,
    ScorecardStore,
    StrategyStore,
    TradePlanStore,
)
from structure import analyse_structure
from vision import (
    NOT_CONFIGURED_MESSAGE,
    VisionImage,
    VisionParseError,
    VisionProvider,
    VisionProviderError,
)


router = APIRouter()

# ------------------------------------------------------------ analysis
# Phase 2: chart screenshot analysis. Vision reads the chart against
# the active plan; the deterministic risk engine validates every
# number. The engine's veto always wins over the model's proposal.

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg"}


@router.post("/analysis/screenshot", dependencies=[Depends(require_auth), Depends(analysis_rate_limit)])
async def analyse_screenshot(
    response: Response,
    file: UploadFile = File(...),
    strategy_id: str | None = Form(default=None),
    monitoring_session_id: str | None = Form(default=None),
    candles_json: str | None = Form(default=None),
    # Phase R4: screenshot/frame timestamp candle freshness is
    # judged against. Optional; absent = freshness unknown.
    reference_timestamp: str | None = Form(default=None),
    account_balance: float = Form(default=10000.0, gt=0),
    risk_percent: float = Form(default=1.0, gt=0, le=100),
    pip_size: float = Form(default=0.0001, gt=0),
    pip_value_per_lot: float = Form(default=10.0, gt=0),
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    notification_store: NotificationStore = Depends(get_notification_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    provider: VisionProvider | None = Depends(get_vision_provider_dep),
    second_provider_dep: tuple = Depends(get_second_vision_provider_dep),
    ai_usage_store: AiUsageStore = Depends(get_ai_usage_store),
    scorecard_store: ScorecardStore = Depends(get_scorecard_store),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Analyse one chart screenshot against a trading plan.

    Flow: validate the upload → resolve the plan (named, or the
    active one) → load the previous 5 instructions + open trade +
    daily totals → one forced ``trading_analysis`` tool call →
    strict parse (502 on malformed output) → shared
    ``finalise_structured`` step (checklist, engine, hard guards).
    A vetoed or downgraded setup is returned with ``levels: null``
    and status WAIT — a veto is never presented as a valid trade.

    Deprecated for session capture (R3): with a
    ``monitoring_session_id`` the one idempotent
    POST /monitoring/sessions/{id}/frame replaces the two-call
    path. Standalone Analyse-tab use remains supported.
    """
    if monitoring_session_id:
        response.headers["Deprecation"] = "true"
        response.headers["Link"] = (
            f"</monitoring/sessions/{monitoring_session_id}/frame>; "
            'rel="successor-version"'
        )
    if file.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Only PNG or JPEG chart screenshots are accepted "
                f"(got {file.content_type or 'unknown type'})."
            ),
        )
    image_bytes = await file.read()
    if len(image_bytes) == 0:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")
    if len(image_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Chart screenshot is too large ({len(image_bytes)} bytes). "
                "Maximum is 10 MB."
            ),
        )

    if provider is None:
        # No provider configured: honest 503, never a fabricated
        # analysis. Checked after upload validation so a bad upload
        # is still a 422.
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED_MESSAGE)

    if strategy_id is not None:
        plan = store.get(strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
    else:
        plan = store.get_active()
        if plan is None:
            raise HTTPException(
                status_code=404, detail="no active trading plan"
            )

    context = _load_analysis_context(
        plan=plan,
        monitoring_session_id=monitoring_session_id,
        monitoring_store=monitoring_store,
        analysis_store=analysis_store,
        trade_plan_store=trade_plan_store,
        journal_store=journal_store,
    )
    # Measured structure, priority: MT5 bridge candles sent with
    # the call, then OANDA candles the server fetches itself for
    # the plan's instrument/timeframes, then screenshots only.
    # Resolved before the provider call so a malformed bridge
    # payload is a 422, not a wasted AI call. The OANDA fetch is
    # blocking HTTP, so it runs in the threadpool.
    structure = await run_in_threadpool(
        _resolve_structure, candles_json, plan, oanda_feed
    )
    structure_result = structure["result"]
    structure_text = structure["text"]
    prompt = build_vision_prompt(
        plan,
        history_text=context["history_text"],
        structure_text=structure_text,
    )
    vision_images = [VisionImage(image_bytes, file.content_type)]
    ai_calls: list[dict] = []
    try:
        raw, primary_call = await run_in_threadpool(
            _run_vision_call,
            provider,
            role="primary",
            images=vision_images,
            prompt=prompt,
            usage_store=ai_usage_store,
        )
        ai_calls.append(primary_call)
    except AiCostCapError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "The vision model returned output that could not be read "
                f"as structured data. No verdict was produced. ({exc})"
            ),
        ) from exc
    except VisionProviderError as exc:
        raise HTTPException(
            status_code=502, detail=f"The vision provider failed: {exc}"
        ) from exc
    try:
        structured = parse_structured_analysis(raw)
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "The vision model returned structured output that does "
                "not match the required analysis schema. No verdict "
                f"was produced. ({exc})"
            ),
        ) from exc

    # Shared verdict + engine + guards step: the checklist decides
    # the direction, the deterministic engine validates the levels,
    # and the hard guards override the model's status. The engine's
    # veto always wins.
    final = finalise_structured(
        structured,
        plan,
        account_balance=account_balance,
        risk_percent=risk_percent,
        pip_size=pip_size,
        pip_value_per_lot=pip_value_per_lot,
        trades_today=context["trades_today"],
        daily_net_r=context["daily_net_r"],
        open_trade=context["open_trade"],
        news=evaluate_for_plan(
            plan, structured.symbol, service=news_service
        ),
        kill_switch_reason=(
            kill_switch_reason(_kill_switch(safety_store))
            if _kill_switch(safety_store)["kill_switch"] else None
        ),
        structure_result=structure_result,
        structure_source=structure["source"],
        reference_time=reference_timestamp,
        cost_cap_usd=daily_cap_from_env(),
    )
    reading = final["reading"]
    status = final["status"]
    verdict = final["verdict"]
    reasons = final["reasons"]
    levels = final["levels"]
    risk_numbers = final["risk"]
    vetoes = final["vetoes"]
    # Step 4 ensemble: guards/engine/news already ran above and
    # override both models. The second model is asked only when the
    # guarded status still proposes ENTER/GET_READY, with the same
    # images + prompt; disagreement downgrades to WAIT.
    second_provider, second_error = second_provider_dep
    ensemble = await _second_opinion(
        second_provider=second_provider,
        second_error=second_error,
        primary_structured=structured,
        guarded_status=status,
        images=vision_images,
        prompt=prompt,
        atr=(
            structure_result.get("atr_14")
            if isinstance(structure_result, dict)
            else None
        ),
        usage_store=ai_usage_store,
        ai_calls=ai_calls,
    )
    status, verdict, levels, risk_numbers, reasons = (
        _apply_ensemble_downgrade(
            status=status,
            verdict=verdict,
            levels=levels,
            risk_numbers=risk_numbers,
            reasons=reasons,
            ensemble=ensemble,
        )
    )
    ai_usage_today = ai_usage_store.today_summary(daily_cap_from_env())

    record = analysis_store.record(
        {
            "filename": file.filename or "chart",
            "size_bytes": len(image_bytes),
            "content_type": file.content_type,
            "strategy_id": plan.id,
            "strategy_name": plan.name,
            "instrument": reading.instrument,
            "timeframe": reading.timeframe,
            "status": status,
            "verdict": verdict,
            "direction": reading.direction,
            "checklist": [item.model_dump() for item in reading.checklist],
            "model_proposed_levels": {
                "entry": reading.entry,
                "stop_loss": reading.stop_loss,
                "take_profit": reading.take_profit,
            },
            "levels": levels,
            "risk": risk_numbers,
            "vetoes": vetoes,
            "reasons": reasons,
            "spoken_instruction": structured.spoken_instruction,
            "next_check_seconds": final["next_check_seconds"],
            "waiting_for": structured.waiting_for,
            "levels_to_draw": [
                item.model_dump() for item in structured.levels_to_draw
            ],
            "fib_anchors": [
                item.model_dump(by_alias=True)
                for item in structured.fib_anchors
            ],
            "fib_levels": final["fib_levels"],
            "structure": structure_result,
            "structure_source": structure["source"],
            "structure_error": structure["error"],
            "trade": (
                structured.trade.model_dump()
                if structured.trade is not None
                else None
            ),
            "management": structured.management,
            "confidence": structured.confidence,
            "warnings": structured.warnings,
            "narrative": structured.narrative,
            "history_count": context["history_count"],
            "open_trade": context["open_trade"] is not None,
            "news": final["news"],
            "ensemble": ensemble,
            "ai_calls": ai_calls,
            "data_first": final["data_first"],
        }
    )
    # Step 5: capture a final ENTER call for the scorecard,
    # taken or not. Additive response field scorecard_call_id.
    scorecard_call_id = _capture_scorecard_call(
        scorecard_store,
        record=record,
        plan=plan,
        structured=structured,
        status=status,
        levels=levels,
        ensemble=ensemble,
        ai_calls=ai_calls,
        structure_source=structure["source"],
        monitoring_session_id=monitoring_session_id,
        timeframe=reading.timeframe,
    )
    # Phase 5: every analysis verdict is a notification (in-app by
    # default; forwarded to the webhook when configured).
    if verdict in ("BUY", "SELL") and levels is not None and risk_numbers is not None:
        _emit_notification(
            notification_store,
            type=NotificationType.ANALYSIS,
            title=(
                f"{verdict} {reading.instrument} {reading.timeframe} — "
                "chart analysis approved"
            ),
            body=(
                f"Entry {levels['entry']}, stop loss "
                f"{levels['stop_loss']}, take profit "
                f"{levels['take_profit']}, risk-to-reward "
                f"1:{risk_numbers['risk_reward_ratio']}, "
                f"{risk_numbers['position_size_lots']} lots."
            ),
            analysis_id=record["id"],
        )
    else:
        _emit_notification(
            notification_store,
            type=NotificationType.ANALYSIS,
            title=f"{status} — {reading.instrument} {reading.timeframe}",
            body=(
                structured.spoken_instruction
                + (" — " + "; ".join(reasons) if reasons else "")
            ),
            analysis_id=record["id"],
        )
    return {
        "id": record["id"],
        "created_at": record["created_at"],
        "filename": file.filename or "chart",
        "status": status,
        "verdict": verdict,
        "direction": reading.direction,
        "instrument": reading.instrument,
        "timeframe": reading.timeframe,
        "market_structure": reading.market_structure,
        "narrative": structured.narrative,
        "timeframe_bias": [
            item.model_dump() for item in reading.timeframe_bias
        ],
        "zones": [zone.model_dump() for zone in reading.zones],
        "checklist": [item.model_dump() for item in reading.checklist],
        "confidence_note": reading.confidence_note,
        "spoken_instruction": structured.spoken_instruction,
        "next_check_seconds": final["next_check_seconds"],
        "waiting_for": structured.waiting_for,
        "levels_to_draw": [
            item.model_dump() for item in structured.levels_to_draw
        ],
        "fib_anchors": [
            item.model_dump(by_alias=True)
            for item in structured.fib_anchors
        ],
        "fib_levels": final["fib_levels"],
        "structure": structure_result,
        "structure_source": structure["source"],
        "structure_error": structure["error"],
        "trade": (
            structured.trade.model_dump()
            if structured.trade is not None
            else None
        ),
        "management": structured.management,
        "confidence": structured.confidence,
        "warnings": structured.warnings,
        "levels": levels,
        "risk": risk_numbers,
        "vetoes": vetoes,
        "reasons": reasons,
        "news": final["news"],
        "ensemble": ensemble,
        "data_first": final["data_first"],
        "ai_calls": ai_calls,
        "ai_usage_today": ai_usage_today,
        "scorecard_call_id": scorecard_call_id,
        "strategy_enforced": {
            "id": plan.id,
            "name": plan.name,
            "minimum_rr": plan.minimum_rr,
            "max_account_risk_percent": plan.max_account_risk_percent,
        },
    }


@router.post("/analysis/multi-timeframe", dependencies=[Depends(require_auth), Depends(analysis_rate_limit)])
async def analyse_multi_timeframe(
    response: Response,
    files: list[UploadFile] = File(...),
    timeframes: list[str] = Form(...),
    age_seconds: list[float] = Form(...),
    live_timeframe: str = Form(...),
    strategy_id: str | None = Form(default=None),
    monitoring_session_id: str | None = Form(default=None),
    candles_json: str | None = Form(default=None),
    # Phase R4: screenshot/frame timestamp candle freshness is
    # judged against. Optional; absent = freshness unknown.
    reference_timestamp: str | None = Form(default=None),
    account_balance: float = Form(default=10000.0, gt=0),
    risk_percent: float = Form(default=1.0, gt=0, le=100),
    pip_size: float = Form(default=0.0001, gt=0),
    pip_value_per_lot: float = Form(default=10.0, gt=0),
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    notification_store: NotificationStore = Depends(get_notification_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    provider: VisionProvider | None = Depends(get_vision_provider_dep),
    second_provider_dep: tuple = Depends(get_second_vision_provider_dep),
    ai_usage_store: AiUsageStore = Depends(get_ai_usage_store),
    scorecard_store: ScorecardStore = Depends(get_scorecard_store),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Analyse several charts of one instrument, top-down, in one call.

    Feature 2: the trader's live screen (the entry timeframe) plus
    one captured snapshot per other timeframe in the active plan.
    Each file is labelled with its timeframe and its age in seconds;
    the backend sorts the frames into the plan's timeframe order
    (highest first) and tells the model to read them in that order,
    with the higher timeframe winning conflicts. Feature 3: the
    answer is one forced ``trading_analysis`` tool call, and the
    verdict and levels go through the same shared
    ``finalise_structured`` step as the single-image endpoint — the
    checklist decides, the engine validates, the hard guards
    override, the engine's veto always wins. The response adds
    ``frames`` (what was sent, with ages) and ``timeframe_bias``
    (the model's per-timeframe bias, in plan order).
    """
    # Validate the frame list before touching the provider, so a
    # malformed call is a 422 even with no provider configured.
    if not files:
        raise HTTPException(
            status_code=422, detail="At least one chart image is required."
        )
    if not (len(files) == len(timeframes) == len(age_seconds)):
        raise HTTPException(
            status_code=422,
            detail=(
                "Each chart needs one timeframe and one age: got "
                f"{len(files)} files, {len(timeframes)} timeframes, "
                f"{len(age_seconds)} ages."
            ),
        )
    if len(set(timeframes)) != len(timeframes):
        raise HTTPException(
            status_code=422,
            detail="Each timeframe may appear only once per call.",
        )
    if any(age < 0 for age in age_seconds):
        raise HTTPException(
            status_code=422, detail="Snapshot ages cannot be negative."
        )
    images: list[tuple[bytes, str, str]] = []
    for file in files:
        if file.content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Only PNG or JPEG chart screenshots are accepted "
                    f"(got {file.content_type or 'unknown type'})."
                ),
            )
        image_bytes = await file.read()
        if len(image_bytes) == 0:
            raise HTTPException(
                status_code=422, detail="Uploaded file is empty."
            )
        if len(image_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Chart screenshot is too large ({len(image_bytes)} "
                    "bytes). Maximum is 10 MB."
                ),
            )
        images.append(
            (image_bytes, file.content_type, file.filename or "chart")
        )

    if provider is None:
        # No provider configured: honest 503, never a fabricated
        # analysis. Checked after upload validation so a bad upload
        # is still a 422.
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED_MESSAGE)

    if strategy_id is not None:
        plan = store.get(strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
    else:
        plan = store.get_active()
        if plan is None:
            raise HTTPException(
                status_code=404, detail="no active trading plan"
            )

    # Every frame must be a timeframe the plan actually lists, and
    # the live frame must be one of them. Unknown or duplicate
    # timeframes are a client error, not a guess.
    plan_order = {tf: i for i, tf in enumerate(plan.timeframes)}
    unknown = [tf for tf in timeframes if tf not in plan_order]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                "Unknown timeframe(s) for this plan: "
                + ", ".join(unknown)
                + f". The plan lists: {', '.join(plan.timeframes)}."
            ),
        )
    if live_timeframe not in plan_order:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Live timeframe {live_timeframe!r} is not in this "
                f"plan's timeframes: {', '.join(plan.timeframes)}."
            ),
        )

    # Sort into the plan's timeframe order (highest first) whatever
    # order the client sent — the model must read top-down.
    order = sorted(
        range(len(files)), key=lambda i: plan_order[timeframes[i]]
    )
    frames = [
        MultiTimeframeFrame(
            timeframe=timeframes[i],
            age_seconds=age_seconds[i],
            live=timeframes[i] == live_timeframe
            and age_seconds[i] == 0,
        )
        for i in order
    ]
    vision_images = [
        VisionImage(
            image_bytes=images[i][0],
            mime_type=images[i][1],
            label=frame_label(frames[k]),
        )
        for k, i in enumerate(order)
    ]

    context = _load_analysis_context(
        plan=plan,
        monitoring_session_id=monitoring_session_id,
        monitoring_store=monitoring_store,
        analysis_store=analysis_store,
        trade_plan_store=trade_plan_store,
        journal_store=journal_store,
    )
    # Measured structure — same priority as the single-image
    # endpoint: bridge candles, then server-fetched OANDA
    # candles for the plan, then screenshots only.
    structure = await run_in_threadpool(
        _resolve_structure, candles_json, plan, oanda_feed
    )
    structure_result = structure["result"]
    structure_text = structure["text"]
    prompt = build_multitimeframe_prompt(
        plan,
        frames,
        history_text=context["history_text"],
        structure_text=structure_text,
    )
    ai_calls = []
    try:
        raw, primary_call = await run_in_threadpool(
            _run_vision_call,
            provider,
            role="primary",
            images=vision_images,
            prompt=prompt,
            usage_store=ai_usage_store,
        )
        ai_calls.append(primary_call)
    except AiCostCapError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "The vision model returned output that could not be read "
                f"as structured data. No verdict was produced. ({exc})"
            ),
        ) from exc
    except VisionProviderError as exc:
        raise HTTPException(
            status_code=502, detail=f"The vision provider failed: {exc}"
        ) from exc
    try:
        structured = parse_structured_analysis(raw)
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "The vision model returned structured output that does "
                "not match the required analysis schema. No verdict "
                f"was produced. ({exc})"
            ),
        ) from exc

    # The live frame is the entry timeframe, whatever the model
    # reported: the tick endpoint matches the analysis timeframe to
    # the session, so the response must name the live timeframe.
    structured.timeframe = live_timeframe
    final = finalise_structured(
        structured,
        plan,
        account_balance=account_balance,
        risk_percent=risk_percent,
        pip_size=pip_size,
        pip_value_per_lot=pip_value_per_lot,
        trades_today=context["trades_today"],
        daily_net_r=context["daily_net_r"],
        open_trade=context["open_trade"],
        news=evaluate_for_plan(
            plan, structured.symbol, service=news_service
        ),
        kill_switch_reason=(
            kill_switch_reason(_kill_switch(safety_store))
            if _kill_switch(safety_store)["kill_switch"] else None
        ),
        structure_result=structure_result,
        structure_source=structure["source"],
        reference_time=reference_timestamp,
        cost_cap_usd=daily_cap_from_env(),
    )
    reading = final["reading"]
    status = final["status"]
    verdict = final["verdict"]
    reasons = final["reasons"]
    levels = final["levels"]
    risk_numbers = final["risk"]
    vetoes = final["vetoes"]
    # Step 4 ensemble: guards/engine/news already ran above and
    # override both models. The second model is asked only when the
    # guarded status still proposes ENTER/GET_READY, with the same
    # images + prompt; disagreement downgrades to WAIT.
    second_provider, second_error = second_provider_dep
    ensemble = await _second_opinion(
        second_provider=second_provider,
        second_error=second_error,
        primary_structured=structured,
        guarded_status=status,
        images=vision_images,
        prompt=prompt,
        atr=(
            structure_result.get("atr_14")
            if isinstance(structure_result, dict)
            else None
        ),
        usage_store=ai_usage_store,
        ai_calls=ai_calls,
    )
    status, verdict, levels, risk_numbers, reasons = (
        _apply_ensemble_downgrade(
            status=status,
            verdict=verdict,
            levels=levels,
            risk_numbers=risk_numbers,
            reasons=reasons,
            ensemble=ensemble,
        )
    )
    ai_usage_today = ai_usage_store.today_summary(daily_cap_from_env())
    frame_records = [
        {
            "timeframe": frame.timeframe,
            "age_seconds": frame.age_seconds,
            "live": frame.live,
        }
        for frame in frames
    ]
    bias_records = [item.model_dump() for item in reading.timeframe_bias]

    record = analysis_store.record(
        {
            "filename": images[order[0]][2],
            "size_bytes": sum(len(image[0]) for image in images),
            "content_type": images[order[0]][1],
            "strategy_id": plan.id,
            "strategy_name": plan.name,
            "instrument": reading.instrument,
            "timeframe": live_timeframe,
            "frames": frame_records,
            "timeframe_bias": bias_records,
            "status": status,
            "verdict": verdict,
            "direction": reading.direction,
            "checklist": [item.model_dump() for item in reading.checklist],
            "model_proposed_levels": {
                "entry": reading.entry,
                "stop_loss": reading.stop_loss,
                "take_profit": reading.take_profit,
            },
            "levels": levels,
            "risk": risk_numbers,
            "vetoes": vetoes,
            "reasons": reasons,
            "spoken_instruction": structured.spoken_instruction,
            "next_check_seconds": final["next_check_seconds"],
            "waiting_for": structured.waiting_for,
            "levels_to_draw": [
                item.model_dump() for item in structured.levels_to_draw
            ],
            "fib_anchors": [
                item.model_dump(by_alias=True)
                for item in structured.fib_anchors
            ],
            "fib_levels": final["fib_levels"],
            "structure": structure_result,
            "structure_source": structure["source"],
            "structure_error": structure["error"],
            "trade": (
                structured.trade.model_dump()
                if structured.trade is not None
                else None
            ),
            "management": structured.management,
            "confidence": structured.confidence,
            "warnings": structured.warnings,
            "narrative": structured.narrative,
            "history_count": context["history_count"],
            "open_trade": context["open_trade"] is not None,
            "news": final["news"],
            "ensemble": ensemble,
            "ai_calls": ai_calls,
            "data_first": final["data_first"],
        }
    )
    # Step 5: capture a final ENTER call for the scorecard,
    # taken or not. Additive response field scorecard_call_id.
    scorecard_call_id = _capture_scorecard_call(
        scorecard_store,
        record=record,
        plan=plan,
        structured=structured,
        status=status,
        levels=levels,
        ensemble=ensemble,
        ai_calls=ai_calls,
        structure_source=structure["source"],
        monitoring_session_id=monitoring_session_id,
        timeframe=live_timeframe,
    )
    # Same notification rule as the single-image endpoint.
    if verdict in ("BUY", "SELL") and levels is not None and risk_numbers is not None:
        _emit_notification(
            notification_store,
            type=NotificationType.ANALYSIS,
            title=(
                f"{verdict} {reading.instrument} {live_timeframe} — "
                "chart analysis approved"
            ),
            body=(
                f"Entry {levels['entry']}, stop loss "
                f"{levels['stop_loss']}, take profit "
                f"{levels['take_profit']}, risk-to-reward "
                f"1:{risk_numbers['risk_reward_ratio']}, "
                f"{risk_numbers['position_size_lots']} lots."
            ),
            analysis_id=record["id"],
        )
    else:
        _emit_notification(
            notification_store,
            type=NotificationType.ANALYSIS,
            title=f"{status} — {reading.instrument} {live_timeframe}",
            body=(
                structured.spoken_instruction
                + (" — " + "; ".join(reasons) if reasons else "")
            ),
            analysis_id=record["id"],
        )
    return {
        "id": record["id"],
        "created_at": record["created_at"],
        "filename": images[order[0]][2],
        "status": status,
        "verdict": verdict,
        "direction": reading.direction,
        "instrument": reading.instrument,
        "timeframe": live_timeframe,
        "frames": frame_records,
        "market_structure": reading.market_structure,
        "narrative": structured.narrative,
        "timeframe_bias": bias_records,
        "zones": [zone.model_dump() for zone in reading.zones],
        "checklist": [item.model_dump() for item in reading.checklist],
        "confidence_note": reading.confidence_note,
        "spoken_instruction": structured.spoken_instruction,
        "next_check_seconds": final["next_check_seconds"],
        "waiting_for": structured.waiting_for,
        "levels_to_draw": [
            item.model_dump() for item in structured.levels_to_draw
        ],
        "fib_anchors": [
            item.model_dump(by_alias=True)
            for item in structured.fib_anchors
        ],
        "fib_levels": final["fib_levels"],
        "structure": structure_result,
        "structure_source": structure["source"],
        "structure_error": structure["error"],
        "trade": (
            structured.trade.model_dump()
            if structured.trade is not None
            else None
        ),
        "management": structured.management,
        "confidence": structured.confidence,
        "warnings": structured.warnings,
        "levels": levels,
        "risk": risk_numbers,
        "vetoes": vetoes,
        "reasons": reasons,
        "news": final["news"],
        "ensemble": ensemble,
        "data_first": final["data_first"],
        "ai_calls": ai_calls,
        "ai_usage_today": ai_usage_today,
        "scorecard_call_id": scorecard_call_id,
        "strategy_enforced": {
            "id": plan.id,
            "name": plan.name,
            "minimum_rr": plan.minimum_rr,
            "max_account_risk_percent": plan.max_account_risk_percent,
        },
    }


@router.get("/analyses", dependencies=[Depends(require_auth)])
def list_analyses(
    limit: int = Query(default=20, ge=1, le=100),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
) -> dict:
    """Most recent chart analyses, newest first (metadata only)."""
    return {"analyses": analysis_store.list(limit=limit)}


@router.get("/ai-usage/today", dependencies=[Depends(require_auth)])
def ai_usage_today(
    ai_usage_store: AiUsageStore = Depends(get_ai_usage_store),
) -> dict:
    """Today's tracked AI spend counter (Step 4, Monitoring tab).

    Estimated cost only — never the provider's exact bill. The
    counter persists in Postgres (app_meta), so a restart does not
    reset it; ``daily_cap_usd`` echoes AI_DAILY_COST_CAP.
    """
    return ai_usage_store.today_summary(daily_cap_from_env())

structure_router = APIRouter()

# ------------------------------------------------------------ structure
# Feature 8: the structure engine runs on MT5 candles supplied in
# the request body — the backend cannot reach the bridge (it lives
# on the user's machine next to the terminal), so the frontend
# sends what getBridgeCandles returned. The response is the exact
# measured structure (swings, BOS/CHoCH, sweeps, FVGs with CE,
# order blocks with mitigation, liquidity pools, dealing range,
# Fibonacci levels) — data for the AI and the trader, never a
# verdict. No risk number is computed here.


@structure_router.post("/structure/analyse", dependencies=[Depends(require_auth)])
def analyse_structure_endpoint(req: StructureAnalyseRequest) -> dict:
    """Measure market structure over supplied candles.

    ``candles`` are MT5 OHLC candles, oldest first, in the backend
    ``Candle`` shape. The engine is deterministic and causal: the
    same candles always give the same structure, and no event uses
    a future candle. A malformed candle or too few candles is a
    422 from the request model.
    """
    candles = [
        Candle(
            time=item.time,
            open=item.open,
            high=item.high,
            low=item.low,
            close=item.close,
        )
        for item in req.candles
    ]
    return analyse_structure(
        candles,
        symbol=req.symbol,
        timeframe=req.timeframe,
        liquidity_tolerance=req.liquidity_tolerance,
    )

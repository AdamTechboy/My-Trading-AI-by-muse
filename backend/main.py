"""Trading AI backend — FastAPI (Phase 3).

Phase 3: executable trade plans. An approved analysis (or manual
levels) becomes a saved trade plan — direction, entry, stop loss,
take profit(s), engine numbers and deterministic management rules —
with a lifecycle (planned -> active -> managed -> closed) that the
Phase 4 monitoring loop will act on. A vetoed setup can never become
a trade plan: the levels are re-validated by the risk engine under
the plan's rules before anything is stored.

Storage is the JSON-file store in ``store.py`` (local dev). It is
replaced by Supabase when the database is connected; the API shapes
stay the same. See ``backend/README.md``.

Risk numbers come only from ``risk_engine.py``. This module validates
inputs and enforces plan rules — it never computes a risk figure itself.
"""

import os

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from analysis import build_vision_prompt, evaluate_reading, parse_vision_reading
from models import (
    RiskRequest,
    TradePlan,
    TradePlanCreateRequest,
    TradePlanStatusUpdate,
    TradingPlanCreate,
    TradingPlanOut,
)
from risk_engine import calculate_trade
from store import AnalysisStore, StrategyStore, TradePlanStore
from trade_plans import apply_status_transition, build_trade_plan
from vision import (
    NOT_CONFIGURED_MESSAGE,
    VisionNotConfiguredError,
    VisionParseError,
    VisionProvider,
    VisionProviderError,
    get_vision_provider,
)

app = FastAPI(
    title="Trading AI API",
    description=(
        "Personal AI trading assistant. Analyses charts against the "
        "trader's own saved plan. Not financial advice."
    ),
    version="0.4.0",
)

# The frontend (Next.js, localhost:3000 in dev) calls this API from the
# browser, so CORS must allow it. Restrict in production via the
# CORS_ORIGINS environment variable (comma-separated).
_cors_origins = [
    o.strip()
    for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- store

_store: StrategyStore | None = None
_analysis_store: AnalysisStore | None = None
_trade_plan_store: TradePlanStore | None = None


def get_store() -> StrategyStore:
    """Return the process-wide strategy store (overridable in tests)."""
    global _store
    if _store is None:
        _store = StrategyStore()
    return _store


def get_analysis_store() -> AnalysisStore:
    """Return the process-wide analysis log (overridable in tests)."""
    global _analysis_store
    if _analysis_store is None:
        _analysis_store = AnalysisStore()
    return _analysis_store


def get_trade_plan_store() -> TradePlanStore:
    """Return the process-wide trade plan store (overridable in tests)."""
    global _trade_plan_store
    if _trade_plan_store is None:
        _trade_plan_store = TradePlanStore()
    return _trade_plan_store


def get_vision_provider_dep() -> VisionProvider | None:
    """Return the configured vision provider, or None when unconfigured.

    Returning None (instead of raising here) lets the endpoint validate
    the upload first — a bad upload is a 422 even with no provider —
    and raise the honest 503 only when analysis would actually run.
    """
    try:
        return get_vision_provider()
    except VisionNotConfiguredError:
        return None


def _out(plan, store: StrategyStore) -> dict:
    return TradingPlanOut(**plan.model_dump(mode="json"), active=plan.id == store.active_id()).model_dump(mode="json")


# ---------------------------------------------------------------- health

@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "trading-ai-backend", "version": "0.4.0"}


# ---------------------------------------------------------------- risk

@app.post("/risk/calculate")
def risk_calculate(req: RiskRequest, store: StrategyStore = Depends(get_store)) -> dict:
    """Validate levels and compute risk numbers deterministically.

    When ``strategy_id`` is given, the named plan's minimum RR and
    maximum account risk % are enforced instead of the request's own
    values, and the response names the plan that was enforced. A
    response with ``approved: false`` must never be presented as a
    valid trade.
    """
    enforced = None
    min_rr = req.min_rr
    max_risk_percent = req.max_risk_percent
    if req.strategy_id is not None:
        plan = store.get(req.strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
        min_rr = plan.minimum_rr
        max_risk_percent = plan.max_account_risk_percent
        enforced = {
            "id": plan.id,
            "name": plan.name,
            "minimum_rr": plan.minimum_rr,
            "max_account_risk_percent": plan.max_account_risk_percent,
        }
    result = calculate_trade(
        direction=req.direction,
        entry=req.entry,
        stop_loss=req.stop_loss,
        take_profit=req.take_profit,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        min_rr=min_rr,
        max_risk_percent=max_risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
    )
    return {
        "approved": result.approved,
        "direction": result.direction,
        "entry": result.entry,
        "stop_loss": result.stop_loss,
        "take_profit": result.take_profit,
        "risk_pips": result.risk_pips,
        "reward_pips": result.reward_pips,
        "risk_reward_ratio": result.risk_reward_ratio,
        "risk_amount": result.risk_amount,
        "position_size_lots": result.position_size_lots,
        "vetoes": result.vetoes,
        "strategy_enforced": enforced,
    }


# -------------------------------------------------------------- plans
# NOTE: /strategies/active is declared before /strategies/{plan_id} so
# FastAPI matches "active" as the literal route, not as a plan id.

@app.get("/strategies")
def list_strategies(store: StrategyStore = Depends(get_store)) -> dict:
    """List all saved trading plans, with each plan's active flag."""
    return {"plans": [_out(p, store) for p in store.list()]}


@app.post("/strategies", status_code=201)
def create_strategy(
    plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Save a new trading plan. Validation is done by the Pydantic
    model: min RR below 1.0, risk % above 100, or an empty conditions
    list are rejected with a 422. New plans start inactive."""
    saved = store.create(plan)
    return {"saved": True, "plan": _out(saved, store)}


@app.get("/strategies/active")
def get_active_strategy(store: StrategyStore = Depends(get_store)) -> dict:
    """Return the active plan — the one the engine enforces."""
    plan = store.get_active()
    if plan is None:
        raise HTTPException(status_code=404, detail="no active trading plan")
    return _out(plan, store)


@app.get("/strategies/{plan_id}")
def get_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    plan = store.get(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return _out(plan, store)


@app.put("/strategies/{plan_id}")
def update_strategy(
    plan_id: str, plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Replace a plan's fields (validated). Id and active status are
    preserved."""
    updated = store.update(plan_id, plan)
    if updated is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"saved": True, "plan": _out(updated, store)}


@app.delete("/strategies/{plan_id}", status_code=204)
def delete_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> None:
    """Delete a plan. Deleting the active plan leaves no active plan."""
    if not store.delete(plan_id):
        raise HTTPException(status_code=404, detail="strategy plan not found")


@app.post("/strategies/{plan_id}/activate")
def activate_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    """Make a plan the active one. Only one plan is active at a time."""
    plan = store.activate(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"activated": True, "plan": _out(plan, store)}


# ------------------------------------------------------------ analysis
# Phase 2: chart screenshot analysis. Vision reads the chart against
# the active plan; the deterministic risk engine validates every
# number. The engine's veto always wins over the model's proposal.

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg"}


@app.post("/analysis/screenshot")
async def analyse_screenshot(
    file: UploadFile = File(...),
    strategy_id: str | None = Form(default=None),
    account_balance: float = Form(default=10000.0, gt=0),
    risk_percent: float = Form(default=1.0, gt=0, le=100),
    pip_size: float = Form(default=0.0001, gt=0),
    pip_value_per_lot: float = Form(default=10.0, gt=0),
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    provider: VisionProvider | None = Depends(get_vision_provider_dep),
) -> dict:
    """Analyse one chart screenshot against a trading plan.

    Flow: validate the upload → resolve the plan (named, or the
    active one) → vision read → per-rule checklist → if the direction
    is NONE or any required rule failed, NO TRADE with itemised
    reasons → otherwise the proposed levels go to the deterministic
    risk engine with the plan's minimum RR and maximum risk enforced.
    A vetoed setup is returned with ``levels: null`` — a veto is never
    presented as a valid trade.
    """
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

    prompt = build_vision_prompt(plan)
    try:
        raw = await run_in_threadpool(
            provider.analyse, image_bytes, file.content_type, prompt
        )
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
        reading = parse_vision_reading(raw)
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "The vision model returned JSON that does not match the "
                f"required reading schema. No verdict was produced. ({exc})"
            ),
        ) from exc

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

    record = analysis_store.record(
        {
            "filename": file.filename or "chart",
            "size_bytes": len(image_bytes),
            "content_type": file.content_type,
            "strategy_id": plan.id,
            "strategy_name": plan.name,
            "instrument": reading.instrument,
            "timeframe": reading.timeframe,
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
        }
    )
    return {
        "id": record["id"],
        "created_at": record["created_at"],
        "filename": file.filename or "chart",
        "verdict": verdict,
        "direction": reading.direction,
        "instrument": reading.instrument,
        "timeframe": reading.timeframe,
        "market_structure": reading.market_structure,
        "zones": [zone.model_dump() for zone in reading.zones],
        "checklist": [item.model_dump() for item in reading.checklist],
        "confidence_note": reading.confidence_note,
        "levels": levels,
        "risk": risk_numbers,
        "vetoes": vetoes,
        "reasons": reasons,
        "strategy_enforced": {
            "id": plan.id,
            "name": plan.name,
            "minimum_rr": plan.minimum_rr,
            "max_account_risk_percent": plan.max_account_risk_percent,
        },
    }


@app.get("/analyses")
def list_analyses(
    limit: int = Query(default=20, ge=1, le=100),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
) -> dict:
    """Most recent chart analyses, newest first (metadata only)."""
    return {"analyses": analysis_store.list(limit=limit)}


# ------------------------------------------------------------ trade plans
# Phase 3: executable trade plans. An approved analysis (or manual
# levels) becomes a saved plan with engine numbers and management
# rules. A vetoed setup can never become a plan — the levels are
# re-validated by the risk engine under the enforcing plan's rules
# before anything is stored.


@app.post("/trade-plans", status_code=201)
def create_trade_plan(
    req: TradePlanCreateRequest,
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """Create an executable trade plan from an approved analysis or
    manual levels.

    Exactly one source must be given. From an analysis: the levels,
    instrument and timeframe come from that analysis, and the
    analysis must be an approved BUY/SELL (a NO TRADE analysis is a
    422 with its reasons). Manual levels must be complete. Either
    way the levels are re-run through the deterministic risk engine
    with the enforcing plan's minimum RR and maximum risk — a veto
    (422) means no plan is created.
    """
    manual_fields = [
        req.direction,
        req.instrument,
        req.timeframe,
        req.entry,
        req.stop_loss,
        req.take_profit,
    ]
    if req.analysis_id is not None and any(f is not None for f in manual_fields):
        raise HTTPException(
            status_code=422,
            detail=(
                "Give either analysis_id or manual levels, not both. "
                "From an analysis, the levels come from that analysis."
            ),
        )

    analysis_id: str | None = None
    if req.analysis_id is not None:
        analysis = analysis_store.get(req.analysis_id)
        if analysis is None:
            raise HTTPException(status_code=404, detail="analysis not found")
        levels = analysis.get("levels")
        if analysis.get("verdict") not in ("BUY", "SELL") or not levels:
            reasons = analysis.get("reasons") or analysis.get("vetoes") or [
                "the analysis was not an approved setup"
            ]
            raise HTTPException(
                status_code=422,
                detail=(
                    "Cannot build a trade plan from a vetoed or "
                    f"incomplete analysis: {'; '.join(reasons)}"
                ),
            )
        analysis_id = req.analysis_id
        direction = analysis["verdict"]
        instrument = analysis["instrument"]
        timeframe = analysis["timeframe"]
        entry = levels["entry"]
        stop_loss = levels["stop_loss"]
        take_profit = levels["take_profit"]
        strategy_id = req.strategy_id or analysis["strategy_id"]
    else:
        missing = [
            name
            for name, value in zip(
                (
                    "direction",
                    "instrument",
                    "timeframe",
                    "entry",
                    "stop_loss",
                    "take_profit",
                ),
                manual_fields,
            )
            if value is None
        ]
        if missing:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Manual trade plans need direction, instrument, "
                    f"timeframe, entry, stop loss and take profit "
                    f"(missing: {', '.join(missing)}). Or give analysis_id."
                ),
            )
        direction = req.direction  # type: ignore[assignment]
        instrument = req.instrument  # type: ignore[assignment]
        timeframe = req.timeframe  # type: ignore[assignment]
        entry = req.entry  # type: ignore[assignment]
        stop_loss = req.stop_loss  # type: ignore[assignment]
        take_profit = req.take_profit  # type: ignore[assignment]
        strategy_id = req.strategy_id
        if strategy_id is None:
            active = store.get_active()
            if active is None:
                raise HTTPException(
                    status_code=404, detail="no active trading plan"
                )
            strategy_id = active.id

    plan = store.get(strategy_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")

    result = calculate_trade(
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        min_rr=plan.minimum_rr,
        max_risk_percent=plan.max_account_risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
    )
    if not result.approved:
        raise HTTPException(
            status_code=422,
            detail=(
                "The setup fails the plan's rules and cannot become a "
                f"trade plan: {'; '.join(result.vetoes)}"
            ),
        )

    tp2_result = None
    if req.take_profit_2 is not None:
        tp2_result = calculate_trade(
            direction=direction,
            entry=entry,
            stop_loss=stop_loss,
            take_profit=req.take_profit_2,
            account_balance=req.account_balance,
            risk_percent=req.risk_percent,
            min_rr=plan.minimum_rr,
            max_risk_percent=plan.max_account_risk_percent,
            pip_size=req.pip_size,
            pip_value_per_lot=req.pip_value_per_lot,
        )
        if not tp2_result.approved:
            raise HTTPException(
                status_code=422,
                detail=(
                    "The second take profit fails the plan's rules: "
                    f"{'; '.join(tp2_result.vetoes)}"
                ),
            )

    invalidation = (
        req.invalidation if req.invalidation is not None else stop_loss
    )
    trade_plan = build_trade_plan(
        analysis_id=analysis_id,
        strategy_id=plan.id,
        strategy_name=plan.name,
        direction=direction,
        instrument=instrument,
        timeframe=timeframe,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        take_profit_2=req.take_profit_2,
        take_profit_2_result=tp2_result,
        invalidation=invalidation,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
        result=result,
        partial_percent=req.partial_percent,
        notes=req.notes,
    )
    trade_plan_store.create(trade_plan.model_dump(mode="json"))
    return {
        "created": True,
        "trade_plan": trade_plan.model_dump(mode="json"),
    }


@app.get("/trade-plans")
def list_trade_plans(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """Most recent trade plans first, optionally filtered by status."""
    plans = trade_plan_store.list(limit=1000)
    if status is not None:
        plans = [p for p in plans if p.get("status") == status]
    return {"trade_plans": plans[:limit]}


@app.get("/trade-plans/{plan_id}")
def get_trade_plan(
    plan_id: str,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """One trade plan by id."""
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    return raw


@app.post("/trade-plans/{plan_id}/status")
def update_trade_plan_status(
    plan_id: str,
    req: TradePlanStatusUpdate,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """Move a trade plan through its lifecycle.

    planned -> active -> managed -> closed (active may also close
    directly). Closing requires ``outcome_r`` — the realised result
    in R. An invalid transition is a 409.
    """
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    try:
        plan = TradePlan(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored trade plan is corrupt: {exc}"
        ) from exc
    try:
        updated = apply_status_transition(plan, req.status, req.outcome_r)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    trade_plan_store.update(updated.model_dump(mode="json"))
    return {
        "updated": True,
        "trade_plan": updated.model_dump(mode="json"),
    }


@app.delete("/trade-plans/{plan_id}", status_code=204)
def delete_trade_plan(
    plan_id: str,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> None:
    """Delete a trade plan."""
    if not trade_plan_store.delete(plan_id):
        raise HTTPException(status_code=404, detail="trade plan not found")


@app.get("/monitoring/state")
def monitoring_state() -> dict:
    return {
        "status": "not_implemented",
        "detail": "The continuous monitoring loop is Phase 4. See docs/MONITORING_LOOP.md.",
    }

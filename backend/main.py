"""Trading AI backend — FastAPI (Phase 7).

Broker desk (Decision D2, 10 Dec 2026): the co-pilot is READ-ONLY
about brokers. It never places, modifies or cancels orders — there
is no execution gate and no order placement anywhere in the app.
The Broker tab shows the paper account, the OANDA practice account
and open positions, all read-only. See ``broker.py``.

Phase 6: backtesting + performance tracking. A saved plan can be
replayed over historical candles by the deterministic engine in
``backtest.py`` (no lookahead, fills at the next bar's open), the
journal is the one record of every live trade (trade-plan closes,
monitoring exits, voice logs), and GET /performance computes
metrics only from those logged live trades — never seeded,
simulated, or presented as a promise. Backtest trades live in
their own store and are never counted in live performance.

Phases 1–5: strategy configuration, chart screenshot analysis,
executable trade plans, the live monitoring loop (see
docs/MONITORING_LOOP.md), and voice + notifications. Prices come
from the feed (``feed.py``): a deterministic simulated feed for
demos and tests, or an authorised broker / licensed market-data
feed in live mode (OANDA v20 read-only since Step 2: the server
fetches candles itself for structure; bridge candles still win
when sent, screenshots are the last resort). A vetoed setup can never become a confirmation,
and the loop never moves a stop loss further from entry.

Storage is the repository layer in ``store.py`` (Postgres via
``DATABASE_URL`` when set, in-memory fake in dev). In production
mode (``ENVIRONMENT=production`` or running on Render) the app
refuses to start without ``DATABASE_URL`` — see ``db.py``. The API
shapes stay the same whatever the backend. See ``backend/README.md``.

Risk numbers come only from ``risk_engine.py``. This module validates
inputs and enforces plan rules — it never computes a risk figure itself.
"""

import base64
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

import monitoring
import notifications
import scorecard
import voice_commands
from db import database_url, default_repository, ensure_storage_configured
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
    MultiTimeframeFrame,
    build_multitimeframe_prompt,
    build_vision_prompt,
    daily_loss_status,
    day_totals,
    finalise_structured,
    format_history_context,
    frame_label,
    parse_structured_analysis,
)
from auth import (
    LoginRequest,
    auth_configured,
    cookie_max_age,
    issue_session_cookie,
    require_auth,
    session_cookie_params,
    verify_password,
)
from backtest import run_backtest
from broker import (
    BROKER_NOT_CONFIGURED_MESSAGE,
    BrokerError,
    BrokerNotConfiguredError,
    OandaBroker,
    PaperBroker,
    get_oanda_broker,
)
from performance import performance_summary, session_for_time
from feed import (
    FEED_NOT_CONFIGURED_MESSAGE,
    SIMULATED_LABEL,
    Candle,
    FeedError,
    FeedNotConfiguredError,
    OandaFeed,
    PriceFeed,
    SimulatedFeed,
    UnmappableSymbolError,
    UnsupportedTimeframeError,
    get_oanda_feed,
    get_price_feed,
    oanda_granularity,
    oanda_instrument,
)
from hardening import (
    DOCS_PATHS,
    analysis_rate_limit,
    docs_enabled,
    health_report,
    kill_switch_reason,
    kill_switch_status,
    self_test_rate_limit,
    voice_rate_limit,
)
from models import (
    BacktestCreateRequest,
    CloseTradeRequest,
    KillSwitchRequest,
    MonitoringSession,
    MonitoringSessionCreate,
    MonitoringState,
    MonitoringTickRequest,
    NotificationType,
    RiskRequest,
    ScorecardResolveRequest,
    SpeakRequest,
    StructureAnalyseRequest,
    TradePlan,
    TradePlanCreateRequest,
    TradePlanStatus,
    TradePlanStatusUpdate,
    TradingPlanCreate,
    TradingPlanOut,
    VoiceCommandRequest,
    VoiceSession,
    VoiceSessionCreate,
    VoiceTurn,
)
from monitoring import TickObservation
from news_calendar import (
    NewsCalendarService,
    evaluate_for_plan,
    get_news_service,
)
from notifications import emit_notification
from risk_engine import calculate_trade
from rulebook import selected_strategy_keys
from selftest import run_self_test
from store import (
    AiUsageStore,
    AnalysisStore,
    BacktestStore,
    BrokerStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    SafetyStore,
    ScorecardStore,
    StrategyStore,
    TradePlanStore,
    VoiceSessionStore,
)
from structure import (
    analyse_structure,
    format_structure_for_prompt,
    parse_candles_json,
)
from trade_plans import apply_status_transition, build_trade_plan
from vision import (
    NOT_CONFIGURED_MESSAGE,
    VisionImage,
    VisionNotConfiguredError,
    VisionParseError,
    VisionProvider,
    VisionProviderError,
    get_second_vision_provider,
    get_vision_provider,
)
from voice import (
    VOICE_NOT_CONFIGURED_MESSAGE,
    VoiceNotConfiguredError,
    VoiceProvider,
    VoiceProviderError,
    get_voice_provider,
)
from voice_commands import CommandResult, VoiceContext, handle_command

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup gate for storage (Postgres step).

    In production mode without ``DATABASE_URL`` the app refuses
    to start — ``ensure_storage_configured`` raises a RuntimeError
    naming the missing variable, so a misconfigured deploy fails
    loudly instead of serving requests with nowhere to persist
    them. With ``DATABASE_URL`` set, building the default
    repository runs the pending migrations first (see ``db.py``).
    In dev/test with no URL this is a no-op (in-memory fake).
    """
    ensure_storage_configured()
    if database_url() is not None:
        default_repository()
    yield


app = FastAPI(
    title="Trading AI API",
    description=(
        "Personal AI trading assistant. Analyses charts against the "
        "trader's own saved plan. Not financial advice."
    ),
    version="0.8.0",
    lifespan=lifespan,
)

# CORS: since Phase R1 the deployed browser path is same-origin
# (/api/* on the Vercel domain, proxied by Next.js rewrites), so
# CORS is NOT needed for production login/API calls. It stays for
# direct-API mode (local dev browser -> localhost:8000, or
# NEXT_PUBLIC_API_URL set). Restrict via CORS_ORIGINS
# (comma-separated); keep the Vercel origin listed only if direct
# mode is ever used against production.
_cors_origins = [
    o.strip()
    for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _docs_gate(request: Request, call_next):
    """Step 6: API docs blocked in production (404, not a hint).

    ``API_DOCS_ENABLED=true|false`` overrides; unset = dev on,
    production off. Checked per request so the env flag is the
    documented switch, not a rebuild.
    """
    if request.url.path in DOCS_PATHS and not docs_enabled():
        return Response(status_code=404)
    return await call_next(request)


# ---------------------------------------------------------------- store

_store: StrategyStore | None = None
_analysis_store: AnalysisStore | None = None
_trade_plan_store: TradePlanStore | None = None
_monitoring_store: MonitoringSessionStore | None = None
_voice_store: VoiceSessionStore | None = None
_notification_store: NotificationStore | None = None
_journal_store: JournalStore | None = None
_backtest_store: BacktestStore | None = None
_broker_store: BrokerStore | None = None
_ai_usage_store: AiUsageStore | None = None
_scorecard_store: ScorecardStore | None = None
_safety_store: SafetyStore | None = None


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


def get_monitoring_store() -> MonitoringSessionStore:
    """Return the process-wide monitoring session store (overridable in tests)."""
    global _monitoring_store
    if _monitoring_store is None:
        _monitoring_store = MonitoringSessionStore()
    return _monitoring_store


def get_voice_store() -> VoiceSessionStore:
    """Return the process-wide voice session store (overridable in tests)."""
    global _voice_store
    if _voice_store is None:
        _voice_store = VoiceSessionStore()
    return _voice_store


def get_notification_store() -> NotificationStore:
    """Return the process-wide notification store (overridable in tests)."""
    global _notification_store
    if _notification_store is None:
        _notification_store = NotificationStore()
    return _notification_store


def get_journal_store() -> JournalStore:
    """Return the process-wide journal store (overridable in tests)."""
    global _journal_store
    if _journal_store is None:
        _journal_store = JournalStore()
    return _journal_store


def get_backtest_store() -> BacktestStore:
    """Return the process-wide backtest store (overridable in tests)."""
    global _backtest_store
    if _backtest_store is None:
        _backtest_store = BacktestStore()
    return _backtest_store


def get_broker_store() -> BrokerStore:
    """Return the process-wide broker store (overridable in tests)."""
    global _broker_store
    if _broker_store is None:
        _broker_store = BrokerStore()
    return _broker_store


def get_ai_usage_store() -> AiUsageStore:
    """Process-wide AI spend counter (Step 4, overridable in tests).

    Persisted through the repository layer (Postgres ``app_meta``
    when DATABASE_URL is set), so a restart does not reset today's
    estimated spend or the hard daily cap.
    """
    global _ai_usage_store
    if _ai_usage_store is None:
        _ai_usage_store = AiUsageStore()
    return _ai_usage_store


def get_scorecard_store() -> ScorecardStore:
    """Process-wide scorecard store (Step 5, overridable in tests).

    Persisted through the repository layer (Postgres
    ``scorecard_calls`` when DATABASE_URL is set), so captured
    ENTER calls survive restarts and resolve whenever candles
    next reach the backend.
    """
    global _scorecard_store
    if _scorecard_store is None:
        _scorecard_store = ScorecardStore()
    return _scorecard_store


def get_safety_store() -> SafetyStore:
    """Kill-switch UI toggle + login lockout (Step 6).

    Persisted through the repository layer (Postgres ``app_meta``
    when DATABASE_URL is set), so a restart neither re-enables
    trading nor resets the login lockout.
    """
    global _safety_store
    if _safety_store is None:
        _safety_store = SafetyStore()
    return _safety_store


def _kill_switch(safety_store: SafetyStore) -> dict:
    return kill_switch_status(safety_store.kill_switch_ui())


def _entry_block_reason(
    plan, journal_store: JournalStore, safety_store: SafetyStore
) -> str | None:
    """Kill-switch / daily-loss reason blocking a NEW entry."""
    status = _kill_switch(safety_store)
    if status["kill_switch"]:
        return kill_switch_reason(status)
    if plan is not None:
        _, daily_net_r = day_totals(
            journal_store.list(limit=200), plan.name
        )
        loss = daily_loss_status(plan, daily_net_r)
        if loss["breached"]:
            return loss["reason"]
    return None


def get_oanda_broker_dep() -> OandaBroker | None:
    """Return the configured OANDA adapter, or None when unconfigured.

    Returning None (instead of raising here) lets the endpoint decide
    the honest response — a live broker read is a 503, a paper read
    never touches the adapter.
    """
    try:
        return get_oanda_broker()
    except BrokerNotConfiguredError:
        return None


def get_voice_provider_dep() -> VoiceProvider | None:
    """Return the configured voice provider, or None when unconfigured.

    Returning None (instead of raising here) lets the endpoint decide
    the honest response — a voice turn with no provider is a 503.
    """
    try:
        return get_voice_provider()
    except VoiceNotConfiguredError:
        return None


def _emit_notification(
    notification_store: NotificationStore,
    *,
    type: NotificationType,
    title: str,
    body: str,
    monitoring_session_id: str | None = None,
    trade_plan_id: str | None = None,
    analysis_id: str | None = None,
) -> dict:
    """Store one notification and forward it to the webhook, if set.

    The webhook URL is read from the environment at call time. A
    failed webhook delivery is logged inside
    ``notifications.emit_notification`` and never raises here — the
    request that produced the notification is unaffected.
    """
    return emit_notification(
        notification_store,
        {
            "type": type.value,
            "title": title,
            "body": body,
            "monitoring_session_id": monitoring_session_id,
            "trade_plan_id": trade_plan_id,
            "analysis_id": analysis_id,
        },
        webhook_url=os.environ.get("NOTIFY_WEBHOOK_URL") or None,
    )


def get_feed_provider_dep() -> PriceFeed | None:
    """Return the configured live price feed, or None when unconfigured.

    OANDA v20 (read-only) when ``OANDA_API_KEY`` +
    ``OANDA_ACCOUNT_ID`` are set, else the generic REST feed.
    Returning None (instead of raising here) lets the endpoint decide
    the honest response — a live session is a 503, a simulated
    session never touches the feed.
    """
    try:
        return get_price_feed()
    except FeedNotConfiguredError:
        return None


def get_oanda_feed_dep() -> OandaFeed | None:
    """Return the configured OANDA feed, or None when unconfigured.

    Used where the server itself fetches candles for structure
    (analysis fallback, /feed/*). None means screenshots-only /
    honest 503 — never fabricated candles.
    """
    try:
        return get_oanda_feed()
    except FeedNotConfiguredError:
        return None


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


def get_vision_provider_or_error_dep(
) -> tuple[VisionProvider | None, str | None]:
    """(primary provider, config error) — self-test needs the reason.

    Unlike ``get_vision_provider_dep`` (which returns None so upload
    validation can run first), the self-test's whole job is naming
    exactly which env var is missing, so the error message — which
    names the variable, never a value — is passed through.
    """
    try:
        return get_vision_provider(), None
    except VisionNotConfiguredError as exc:
        return None, str(exc)


def get_second_vision_provider_dep() -> tuple[VisionProvider | None, str | None]:
    """(second provider, config error) for the Step 4 ensemble.

    (None, None) means ANALYSIS_SECOND_PROVIDER is unset —
    single-model mode. (None, message) means a second provider IS
    configured but its key/model env vars are missing: the
    ensemble then fails clearly to WAIT naming the missing
    variable, never silently degrading to one model.
    """
    try:
        return get_second_vision_provider(), None
    except VisionNotConfiguredError as exc:
        return None, str(exc)


def get_news_service_dep() -> NewsCalendarService:
    """The news-calendar service (Step 3).

    Production: env-configured (CALENDAR_PROVIDER /
    CALENDAR_API_KEY), fail-closed when unconfigured. Tests
    override this dependency with recorded-fixture services
    (see conftest.py) — no live calendar calls in tests.
    """
    return get_news_service()


def _news_block_or_409(plan, instrument: str, news_service) -> None:
    """Refuse a new entry when the news guard blocks (409)."""
    result = evaluate_for_plan(plan, instrument, service=news_service)
    if result.blocked:
        raise HTTPException(
            status_code=409,
            detail=f"WAIT — {result.block_reason()}",
        )


def _out(plan, store: StrategyStore) -> dict:
    return TradingPlanOut(**plan.model_dump(mode="json"), active=plan.id == store.active_id()).model_dump(mode="json")


# ---------------------------------------------------------------- health

@app.get("/health")
def health(
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Public health: component statuses, never secret values.

    DB / feed / calendar / AI provider configured-or-not, auth,
    kill switch. Degraded (optional provider missing, DB down)
    still returns 200 — see hardening.health_report.
    """
    try:
        kill_on = _kill_switch(safety_store)["kill_switch"]
    except Exception:
        kill_on = False
    return health_report(auth_ok=auth_configured(), kill_switch_on=kill_on)


# ---------------------------------------------------------------- auth
# Step 1: single-user password login. A signed httpOnly cookie
# (30 days) gates every API route except /health and these /auth/*
# endpoints. The password and the cookie signing secret are server
# environment variables only (APP_PASSWORD / APP_PASSWORD_HASH and
# APP_COOKIE_SECRET) — never in the repo, never in the client.
# Phase R1: through the /api proxy the cookie is first-party on
# the frontend origin (Path=/, SameSite=Lax, Secure in prod); the
# frontend still guards itself client-side via GET /api/auth/me
# (see frontend/app/page.tsx).
# Login is 503 when the server is not configured, so a missing
# password can never be "logged in" around.

@app.post("/auth/login")
def login(
    req: LoginRequest,
    response: Response,
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Log in with the server password and receive the session cookie.

    The password is verified and discarded — it is never logged and
    never appears in the response. A wrong password is a 401 with no
    cookie; an unconfigured server is a 503.
    """
    if not auth_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Authentication is not configured on this server "
                "(APP_PASSWORD and APP_COOKIE_SECRET must be set)."
            ),
        )
    # Login lockout (Step 6): 5 failures -> 15 minutes, persisted
    # so a restart does not reset it. Single-user, so the lock is
    # global; the message reveals nothing about the password.
    import time as _time

    max_failures = int(os.environ.get("LOGIN_MAX_FAILED_ATTEMPTS", "5"))
    lockout_minutes = float(os.environ.get("LOGIN_LOCKOUT_MINUTES", "15"))
    lock = safety_store.login_lockout()
    locked_until = lock.get("locked_until")
    if locked_until and _time.time() < float(locked_until):
        retry = int(float(locked_until) - _time.time()) + 1
        raise HTTPException(
            status_code=429,
            detail=(
                "Too many failed login attempts — login is locked. "
                f"Retry in {retry} seconds."
            ),
            headers={"Retry-After": str(retry)},
        )
    if not verify_password(req.password):
        safety_store.record_login_failure(
            max_failures=max_failures,
            lockout_seconds=lockout_minutes * 60,
            now_epoch=_time.time(),
        )
        raise HTTPException(status_code=401, detail="Wrong password.")
    safety_store.clear_login_failures()
    params = session_cookie_params()
    response.set_cookie(
        key="trading_ai_session",
        value=issue_session_cookie(),
        max_age=cookie_max_age(),
        path="/",
        httponly=True,
        secure=params["secure"],
        samesite=params["samesite"],
    )
    return {"authenticated": True}


@app.post("/auth/logout")
def logout(response: Response) -> dict:
    """Clear the session cookie. Deliberately ungated: a stale or
    invalid cookie must always be clearable."""
    params = session_cookie_params()
    response.delete_cookie(
        key="trading_ai_session",
        path="/",
        httponly=True,
        secure=params["secure"],
        samesite=params["samesite"],
    )
    return {"authenticated": False}


@app.get("/auth/me", dependencies=[Depends(require_auth)])
def auth_me() -> dict:
    """Ask "am I logged in?" — 200 with a valid session cookie, 401
    without one. The frontend shell calls this on mount."""
    return {"authenticated": True}


# ---------------------------------------------------------------- safety
# Step 6 kill switch: env (TRADING_KILL_SWITCH) forces STOP_TRADING
# regardless of the UI; the UI toggle persists in app_meta. Both
# block new entries only — open-trade management always works.

@app.get("/safety/status", dependencies=[Depends(require_auth)])
def safety_status(
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    return _kill_switch(safety_store)


@app.post("/safety/kill-switch", dependencies=[Depends(require_auth)])
def set_kill_switch(
    req: KillSwitchRequest,
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    safety_store.set_kill_switch_ui(req.enabled)
    return _kill_switch(safety_store)


# ---------------------------------------------------------------- risk

@app.post("/risk/calculate", dependencies=[Depends(require_auth)])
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
        symbol=req.symbol,
        price=req.price,
        quote_rate=req.quote_rate,
        tick_value=req.tick_value,
        tick_size=req.tick_size,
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
        "symbol": req.symbol,
        "pip_size": result.pip_size,
        "pip_value_per_lot": result.pip_value_per_lot,
        "rate_needed": result.rate_needed,
        "rate_needed_reason": result.rate_needed_reason,
        "vetoes": result.vetoes,
        "strategy_enforced": enforced,
    }


# -------------------------------------------------------------- plans
# NOTE: /strategies/active is declared before /strategies/{plan_id} so
# FastAPI matches "active" as the literal route, not as a plan id.

@app.get("/strategies", dependencies=[Depends(require_auth)])
def list_strategies(store: StrategyStore = Depends(get_store)) -> dict:
    """List all saved trading plans, with each plan's active flag."""
    return {"plans": [_out(p, store) for p in store.list()]}


@app.post("/strategies", status_code=201, dependencies=[Depends(require_auth)])
def create_strategy(
    plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Save a new trading plan. Validation is done by the Pydantic
    model: min RR below 1.0, risk % above 100, or an empty conditions
    list are rejected with a 422. New plans start inactive."""
    saved = store.create(plan)
    return {"saved": True, "plan": _out(saved, store)}


@app.get("/strategies/active", dependencies=[Depends(require_auth)])
def get_active_strategy(store: StrategyStore = Depends(get_store)) -> dict:
    """Return the active plan — the one the engine enforces."""
    plan = store.get_active()
    if plan is None:
        raise HTTPException(status_code=404, detail="no active trading plan")
    return _out(plan, store)


@app.get("/strategies/{plan_id}", dependencies=[Depends(require_auth)])
def get_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    plan = store.get(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return _out(plan, store)


@app.put("/strategies/{plan_id}", dependencies=[Depends(require_auth)])
def update_strategy(
    plan_id: str, plan: TradingPlanCreate, store: StrategyStore = Depends(get_store)
) -> dict:
    """Replace a plan's fields (validated). Id and active status are
    preserved."""
    updated = store.update(plan_id, plan)
    if updated is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"saved": True, "plan": _out(updated, store)}


@app.delete("/strategies/{plan_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> None:
    """Delete a plan. Deleting the active plan leaves no active plan."""
    if not store.delete(plan_id):
        raise HTTPException(status_code=404, detail="strategy plan not found")


@app.post("/strategies/{plan_id}/activate", dependencies=[Depends(require_auth)])
def activate_strategy(plan_id: str, store: StrategyStore = Depends(get_store)) -> dict:
    """Make a plan the active one. Only one plan is active at a time."""
    plan = store.activate(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")
    return {"activated": True, "plan": _out(plan, store)}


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


# ------------------------------------------------------------ analysis
# Phase 2: chart screenshot analysis. Vision reads the chart against
# the active plan; the deterministic risk engine validates every
# number. The engine's veto always wins over the model's proposal.

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg"}


@app.post("/analysis/screenshot", dependencies=[Depends(require_auth), Depends(analysis_rate_limit)])
async def analyse_screenshot(
    file: UploadFile = File(...),
    strategy_id: str | None = Form(default=None),
    monitoring_session_id: str | None = Form(default=None),
    candles_json: str | None = Form(default=None),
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


@app.post("/analysis/multi-timeframe", dependencies=[Depends(require_auth), Depends(analysis_rate_limit)])
async def analyse_multi_timeframe(
    files: list[UploadFile] = File(...),
    timeframes: list[str] = Form(...),
    age_seconds: list[float] = Form(...),
    live_timeframe: str = Form(...),
    strategy_id: str | None = Form(default=None),
    monitoring_session_id: str | None = Form(default=None),
    candles_json: str | None = Form(default=None),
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


@app.get("/analyses", dependencies=[Depends(require_auth)])
def list_analyses(
    limit: int = Query(default=20, ge=1, le=100),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
) -> dict:
    """Most recent chart analyses, newest first (metadata only)."""
    return {"analyses": analysis_store.list(limit=limit)}


@app.get("/ai-usage/today", dependencies=[Depends(require_auth)])
def ai_usage_today(
    ai_usage_store: AiUsageStore = Depends(get_ai_usage_store),
) -> dict:
    """Today's tracked AI spend counter (Step 4, Monitoring tab).

    Estimated cost only — never the provider's exact bill. The
    counter persists in Postgres (app_meta), so a restart does not
    reset it; ``daily_cap_usd`` echoes AI_DAILY_COST_CAP.
    """
    return ai_usage_store.today_summary(daily_cap_from_env())


@app.post(
    "/analysis/self-test",
    dependencies=[Depends(require_auth), Depends(self_test_rate_limit)],
)
async def analysis_self_test(
    provider_dep: tuple = Depends(get_vision_provider_or_error_dep),
    ai_usage_store: AiUsageStore = Depends(get_ai_usage_store),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Provider self-test (Step 7): one real call, synthetic chart.

    Proves the pipeline end to end (env key+model, image, structured
    output, spend tracking). The verdict is on a SYNTHETIC chart —
    pipeline proof only, never a signal; nothing is journalled,
    scorecard-captured or turned into a plan. Primary provider only
    (a second opinion on a synthetic chart would double the cost).
    ``AI_DAILY_COST_CAP`` is checked before the call and the call is
    recorded in today's spend (role="self-test"), like a real call.
    The kill switch does NOT block it — it blocks new-entry
    instructions, and this verdict never becomes one; its state is
    reported in the response instead. Rate limit is stricter than
    analysis (3/min default) because each run spends real credit.

    503 = unconfigured (names the exact missing env var, no call
    made); 429 = daily cost cap (no call made); 502 = provider
    error or unreadable structured verdict (call attempted and
    recorded). CLI equivalent: ``backend/scripts/selftest.py``.
    """
    provider, config_error = provider_dep
    if provider is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Self-test cannot run — vision provider is not "
                f"configured: {config_error or NOT_CONFIGURED_MESSAGE} "
                "No AI call was made."
            ),
        )
    try:
        result = await run_in_threadpool(
            run_self_test, provider, ai_usage_store
        )
    except AiCostCapError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "Self-test: the model answered but the structured "
                f"verdict was unreadable: {exc} The call was "
                "recorded in today's spend counter."
            ),
        ) from exc
    except VisionProviderError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Self-test: provider call failed: {exc} The "
                "attempt was recorded in today's spend counter."
            ),
        ) from exc
    result["kill_switch"] = _kill_switch(safety_store)
    return result


# ------------------------------------------------------------ trade plans
# Phase 3: executable trade plans. An approved analysis (or manual
# levels) becomes a saved plan with engine numbers and management
# rules. A vetoed setup can never become a plan — the levels are
# re-validated by the risk engine under the enforcing plan's rules
# before anything is stored.


@app.post("/trade-plans", status_code=201, dependencies=[Depends(require_auth)])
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


@app.get("/trade-plans", dependencies=[Depends(require_auth)])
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


@app.get("/trade-plans/{plan_id}", dependencies=[Depends(require_auth)])
def get_trade_plan(
    plan_id: str,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> dict:
    """One trade plan by id."""
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    return raw


@app.post("/trade-plans/{plan_id}/status", dependencies=[Depends(require_auth)])
def update_trade_plan_status(
    plan_id: str,
    req: TradePlanStatusUpdate,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
) -> dict:
    """Move a trade plan through its lifecycle.

    planned -> active -> managed -> closed (active may also close
    directly). Closing requires ``outcome_r`` — the realised result
    in R. An invalid transition is a 409. Closing also writes the
    trade to the journal (source ``trade_plan_close``) — once; a
    close already recorded by the monitoring loop is not duplicated.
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
    if (
        req.status is TradePlanStatus.CLOSED
        and updated.outcome_r is not None
    ):
        _journal_trade_close(
            journal_store,
            source="trade_plan_close",
            strategy_name=updated.strategy_name,
            instrument=updated.instrument,
            timeframe=updated.timeframe,
            direction=updated.direction,
            entry=updated.entry,
            stop_loss=updated.stop_loss,
            take_profit=updated.take_profit,
            outcome_r=updated.outcome_r,
            trade_plan_id=updated.id,
            analysis_id=updated.analysis_id,
            ai_notes=_ai_notes_from_analysis(
                analysis_store, updated.analysis_id
            ),
        )
    return {
        "updated": True,
        "trade_plan": updated.model_dump(mode="json"),
    }


@app.delete("/trade-plans/{plan_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_trade_plan(
    plan_id: str,
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
) -> None:
    """Delete a trade plan."""
    if not trade_plan_store.delete(plan_id):
        raise HTTPException(status_code=404, detail="trade plan not found")


# ------------------------------------------------------------ journal
# Phase 6: the journal is the one record of every live trade.
# Trade-plan closes, monitoring exits and voice logs all land here;
# backtest trades never do (they live in the backtest store).


def _ai_notes_from_session(session: MonitoringSession) -> str:
    """The AI's own words for a trade: its latest instruction.

    The instruction log is append-only and every line names the
    rule that triggered it, so the last line is the AI's current
    note on the trade — the ENTER call when the trade was taken,
    the EXIT call when it closed. An empty log means the AI never
    spoke about this trade: no notes, never invented ones.
    """
    log = session.instruction_log or []
    if not log:
        return ""
    last = log[-1]
    state = last.state.value if hasattr(last.state, "value") else str(last.state)
    return f"{state}: {last.instruction}"


def _ai_notes_from_analysis(
    analysis_store: AnalysisStore, analysis_id: str | None
) -> str:
    """The AI's spoken instruction from the linked analysis record.

    Used when a trade plan closes without a monitoring session —
    the plan was built from an analysis, and that analysis carries
    the one sentence the trader heard. No linked analysis, or no
    instruction stored on it: no notes.
    """
    if not analysis_id:
        return ""
    record = analysis_store.get(analysis_id)
    if record is None:
        return ""
    spoken = (record.get("spoken_instruction") or "").strip()
    if not spoken:
        return ""
    return f"AI: {spoken}"


def _journal_trade_close(
    journal_store: JournalStore,
    *,
    source: str,
    strategy_name: str,
    instrument: str,
    timeframe: str,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    outcome_r: float,
    trade_plan_id: str | None = None,
    monitoring_session_id: str | None = None,
    analysis_id: str | None = None,
    exit_price: float | None = None,
    ai_notes: str = "",
) -> dict | None:
    """Record a closed live trade in the journal, once.

    A trade plan closes once, but two paths can observe the close
    (the monitoring loop's EXITED sync and the status endpoint), so
    a closed entry for the same trade plan is never written twice.
    Feature 11: when the trader already logged the trade as taken
    ("I took this trade"), an OPEN entry exists for the same plan
    or session — that entry is closed in place (status, outcome,
    exit price) instead of a second row being written for the same
    trade. Returns the entry, or None when one already exists for
    that plan.

    Feature 12: every entry carries ``ai_notes`` — the AI's own
    words for the trade (its latest instruction, or the linked
    analysis's spoken instruction) — and ``session``, the trading
    session in effect when the trade was logged. Notes are only
    ever added, never overwritten: an entry that already has
    notes keeps them.
    """
    if trade_plan_id is not None:
        existing = journal_store.find_closed_for_trade_plan(trade_plan_id)
        if existing is not None:
            return None
        open_entry = journal_store.find_open_for_trade_plan(trade_plan_id)
        if open_entry is not None:
            open_entry["status"] = "closed"
            open_entry["outcome_r"] = outcome_r
            open_entry["closed_at"] = datetime.now(timezone.utc).isoformat()
            if exit_price is not None:
                open_entry["exit_price"] = exit_price
            if ai_notes and not open_entry.get("ai_notes"):
                open_entry["ai_notes"] = ai_notes
            if not open_entry.get("session"):
                open_entry["session"] = session_for_time(
                    open_entry.get("created_at")
                )
            return journal_store.update(open_entry)
    if monitoring_session_id is not None:
        open_entry = journal_store.find_open_for_monitoring_session(
            monitoring_session_id
        )
        if open_entry is not None:
            open_entry["status"] = "closed"
            open_entry["outcome_r"] = outcome_r
            open_entry["closed_at"] = datetime.now(timezone.utc).isoformat()
            if exit_price is not None:
                open_entry["exit_price"] = exit_price
            if ai_notes and not open_entry.get("ai_notes"):
                open_entry["ai_notes"] = ai_notes
            if not open_entry.get("session"):
                open_entry["session"] = session_for_time(
                    open_entry.get("created_at")
                )
            return journal_store.update(open_entry)
    entry = {
        "source": source,
        "strategy_name": strategy_name,
        "instrument": instrument,
        "timeframe": timeframe,
        "direction": direction,
        "entry": entry,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "outcome_r": outcome_r,
        "status": "closed",
        "closed_at": datetime.now(timezone.utc).isoformat(),
        "trade_plan_id": trade_plan_id,
        "monitoring_session_id": monitoring_session_id,
        "analysis_id": analysis_id,
        "ai_notes": ai_notes,
        "session": session_for_time(
            datetime.now(timezone.utc).isoformat()
        ),
    }
    if exit_price is not None:
        entry["exit_price"] = exit_price
    return journal_store.create(entry)


# ------------------------------------------------------------ monitoring
# Phase 4: the live monitoring loop. A session watches one instrument
# and timeframe against a trading plan, continuously, through the
# states in docs/MONITORING_LOOP.md. Prices come from the feed
# (feed.py): simulated (deterministic, labelled) or live (OANDA v20 read-only
# feed, or the generic REST feed). The state machine lives in monitoring.py — this
# section is HTTP only: resolve the plan and feed, build the tick
# observation, advance the session, and sync the linked trade plan.


def _load_session(
    session_id: str, monitoring_store: MonitoringSessionStore
) -> MonitoringSession:
    raw = monitoring_store.get(session_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="monitoring session not found")
    try:
        return MonitoringSession(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored monitoring session is corrupt: {exc}"
        ) from exc


def _load_trade_plan_or_404(
    plan_id: str, trade_plan_store: TradePlanStore
) -> TradePlan:
    raw = trade_plan_store.get(plan_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="trade plan not found")
    try:
        return TradePlan(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored trade plan is corrupt: {exc}"
        ) from exc


def _sync_trade_plan_with_session(
    session: MonitoringSession,
    prev_state: MonitoringState,
    prev_trade: dict | None,
    trade_plan_store: TradePlanStore,
) -> None:
    """Keep the linked trade plan in step with the session.

    The session is the source of truth for the loop; the trade plan
    is the durable record. On exit, the plan closes with the
    outcome in R. When management starts (partial taken or stop
    loss moved to breakeven), the plan moves to managed.
    """
    if session.trade_plan_id is None:
        return
    raw = trade_plan_store.get(session.trade_plan_id)
    if raw is None:
        return
    try:
        plan = TradePlan(**raw)
    except Exception:
        return
    new_trade = session.trade or {}
    prev_trade = prev_trade or {}

    if session.state is MonitoringState.EXITED and session.outcome_r is not None:
        if plan.status in (TradePlanStatus.ACTIVE, TradePlanStatus.MANAGED):
            try:
                updated = apply_status_transition(
                    plan, TradePlanStatus.CLOSED, session.outcome_r
                )
            except ValueError:
                return
            trade_plan_store.update(updated.model_dump(mode="json"))
        return

    managed_now = new_trade.get("partial_taken") or new_trade.get(
        "breakeven_moved"
    )
    managed_before = prev_trade.get("partial_taken") or prev_trade.get(
        "breakeven_moved"
    )
    if (
        managed_now
        and not managed_before
        and plan.status is TradePlanStatus.ACTIVE
    ):
        try:
            updated = apply_status_transition(
                plan, TradePlanStatus.MANAGED, None
            )
        except ValueError:
            return
        trade_plan_store.update(updated.model_dump(mode="json"))


@app.post("/monitoring/sessions", status_code=201, dependencies=[Depends(require_auth)])
def create_monitoring_session(
    req: MonitoringSessionCreate,
    store: StrategyStore = Depends(get_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    feed: PriceFeed | None = Depends(get_feed_provider_dep),
) -> dict:
    """Start a monitoring session.

    The session starts in WATCHING. Live mode requires a configured
    price feed — without a configured feed it is an honest 503, never a
    silent fall-back to simulation. Simulated mode is labelled as
    simulation on the session and on every price it produces.
    """
    if req.strategy_id is not None:
        plan = store.get(req.strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
    else:
        plan = store.get_active()
        if plan is None:
            raise HTTPException(status_code=404, detail="no active trading plan")

    linked: TradePlan | None = None
    if req.trade_plan_id is not None:
        linked = _load_trade_plan_or_404(req.trade_plan_id, trade_plan_store)

    if req.feed_mode.value == "live" and feed is None:
        raise HTTPException(status_code=503, detail=FEED_NOT_CONFIGURED_MESSAGE)

    instrument = req.instrument or (
        linked.instrument if linked is not None else "EUR/USD"
    )
    timeframe = req.timeframe or (
        linked.timeframe if linked is not None else "15M"
    )
    feed_label = (
        "LIVE — authorised broker / licensed market-data feed"
        if req.feed_mode.value == "live"
        else SIMULATED_LABEL
    )

    now = datetime.now(timezone.utc).isoformat()
    session = MonitoringSession(
        id=uuid.uuid4().hex[:12],
        created_at=now,
        updated_at=now,
        strategy_id=plan.id,
        strategy_name=plan.name,
        trade_plan_id=req.trade_plan_id,
        instrument=instrument,
        timeframe=timeframe,
        feed_mode=req.feed_mode,
        feed_label=feed_label,
        state=MonitoringState.WATCHING,
        trades_today=req.trades_today,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
        simulation_prices=req.simulation_prices,
        simulation_seed=req.simulation_seed,
        simulation_start_price=req.simulation_start_price,
    )
    monitoring.log_instruction(
        session,
        f"Session started — watching {instrument} {timeframe} against "
        f"plan '{plan.name}' ({feed_label}).",
        rule="session started",
    )
    monitoring_store.create(session.model_dump(mode="json"))
    return {"created": True, "session": session.model_dump(mode="json")}


@app.get("/monitoring/sessions", dependencies=[Depends(require_auth)])
def list_monitoring_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Most recent monitoring sessions first."""
    return {"sessions": monitoring_store.list(limit=limit)}


@app.get("/monitoring/sessions/{session_id}", dependencies=[Depends(require_auth)])
def get_monitoring_session(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """One monitoring session, with its instruction log."""
    return _load_session(session_id, monitoring_store).model_dump(mode="json")


@app.post("/monitoring/sessions/{session_id}/tick", dependencies=[Depends(require_auth)])
def monitoring_tick(
    session_id: str,
    req: MonitoringTickRequest,
    store: StrategyStore = Depends(get_store),
    analysis_store: AnalysisStore = Depends(get_analysis_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    notification_store: NotificationStore = Depends(get_notification_store),
    journal_store: JournalStore = Depends(get_journal_store),
    feed: PriceFeed | None = Depends(get_feed_provider_dep),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    scorecard_store: ScorecardStore = Depends(get_scorecard_store),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Feed one observation to a session and advance the loop.

    The observation is either inline (price, per-rule conditions,
    direction, levels) or pulled from a Phase 2 screenshot analysis
    (``screenshot_analysis_id``). When no price is given, it comes
    from the session's feed: the simulated feed steps its script (or
    seeded walk) forward one tick; the live feed asks the configured
    provider. The response is the updated session document.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(
            status_code=409, detail="session is stopped — start a new session"
        )
    if session.paused:
        raise HTTPException(
            status_code=409,
            detail=(
                "session is paused — resume monitoring to advance the "
                "loop (voice: 'resume monitoring')"
            ),
        )
    plan = store.get(session.strategy_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="strategy plan not found")

    linked: TradePlan | None = None
    if session.trade_plan_id is not None:
        linked = _load_trade_plan_or_404(
            session.trade_plan_id, trade_plan_store
        )

    # --- Build the observation -------------------------------------
    conditions: dict[str, tuple[bool, str]] = {}
    direction = req.direction
    entry, stop_loss, take_profit = req.entry, req.stop_loss, req.take_profit
    invalidation = req.invalidation
    if req.screenshot_analysis_id is not None:
        analysis = analysis_store.get(req.screenshot_analysis_id)
        if analysis is None:
            raise HTTPException(status_code=404, detail="analysis not found")
        if (
            analysis.get("instrument") != session.instrument
            or analysis.get("timeframe") != session.timeframe
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Screenshot analysis is for "
                    f"{analysis.get('instrument')} "
                    f"{analysis.get('timeframe')}, but this session "
                    f"watches {session.instrument} {session.timeframe}."
                ),
            )
        for item in analysis.get("checklist", []):
            conditions[item["rule"]] = (
                bool(item.get("passed")),
                str(item.get("evidence", "")),
            )
        if direction is None:
            verdict = analysis.get("verdict")
            direction = verdict if verdict in ("BUY", "SELL") else "NONE"
        levels = analysis.get("levels") or {}
        if entry is None:
            entry = levels.get("entry")
        if stop_loss is None:
            stop_loss = levels.get("stop_loss")
        if take_profit is None:
            take_profit = levels.get("take_profit")
    if req.conditions is not None:
        for item in req.conditions:
            conditions[item.rule] = (item.passed, item.evidence)

    # --- Price: from the request, or from the session's feed --------
    price = req.price
    if price is None:
        if session.feed_mode.value == "simulated":
            sim = SimulatedFeed(
                start_price=session.simulation_start_price,
                seed=session.simulation_seed,
                pip_size=session.pip_size,
                prices=session.simulation_prices,
            )
            price = sim.price_at(session.feed_cursor)
            session.feed_cursor += 1
        else:
            if feed is None:
                raise HTTPException(
                    status_code=503, detail=FEED_NOT_CONFIGURED_MESSAGE
                )
            try:
                quote = feed.latest_price(session.instrument)
            except (UnmappableSymbolError, UnsupportedTimeframeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except FeedError as exc:
                raise HTTPException(
                    status_code=502, detail=f"price feed failed: {exc}"
                ) from exc
            price = quote.price

    # Step 6 trailing candles: bridge payload wins, else OANDA
    # server-side (closed candles only), else none — the monitor
    # keeps the stop and says trailing is unavailable.
    tick_candles = None
    candle_source = None
    if req.candles_json:
        try:
            parsed = parse_candles_json(req.candles_json)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if parsed and parsed["candles"]:
            tick_candles = [
                c for c in parsed["candles"] if c.complete is not False
            ]
            candle_source = "MT5 bridge candles"
    if (
        tick_candles is None
        and oanda_feed is not None
        and session.state in (
            MonitoringState.IN_TRADE, MonitoringState.MANAGING
        )
        and (session.trade or {}).get("partial_taken")
    ):
        try:
            fetched = oanda_feed.recent_candles(
                session.instrument, session.timeframe, limit=100
            )
            if fetched:
                tick_candles = fetched
                candle_source = "OANDA candles"
        except Exception:
            tick_candles = None  # honest unavailable, never invented

    obs = TickObservation(
        price=price,
        conditions=conditions,
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        htf_bias=req.htf_bias,
        excluded_present=list(req.excluded_present),
        vision_conflicts_feed=req.vision_conflicts_feed,
        instrument_identifiable=req.instrument_identifiable,
        invalidation=invalidation,
        candles=tick_candles,
        candle_source=candle_source,
    )

    prev_state = session.state
    prev_trade = dict(session.trade) if session.trade else None
    prev_log_len = len(session.instruction_log)
    kill = _kill_switch(safety_store)
    _, daily_net_r = day_totals(journal_store.list(limit=200), plan.name)
    loss = daily_loss_status(plan, daily_net_r)
    updated = monitoring.advance(
        session, plan, obs, linked,
        news=evaluate_for_plan(
            plan, session.instrument, service=news_service
        ),
        kill_switch_reason=(
            kill_switch_reason(kill) if kill["kill_switch"] else None
        ),
        daily_loss_reason=loss["reason"] if loss["breached"] else None,
    )
    _sync_trade_plan_with_session(
        updated, prev_state, prev_trade, trade_plan_store
    )
    monitoring_store.update(updated.model_dump(mode="json"))
    # Step 5: a monitoring tick is a resolution opportunity for
    # unresolved ENTER calls on this instrument (OANDA closed
    # candles). Best-effort: scorecard resolution must never fail
    # the tick, and with no OANDA configured it is skipped without
    # overwriting the recorded unresolved reason.
    try:
        _attempt_scorecard_resolution_oanda(
            scorecard_store,
            oanda_feed,
            instrument=session.instrument,
            mark_unconfigured=False,
        )
    except Exception:
        pass
    # Phase 6: the EXITED outcome is a live trade — write it to the
    # journal (source ``monitoring_exit``). The linked trade plan
    # was already closed by _sync_trade_plan_with_session above; the
    # journal helper dedupes on the plan id, so the same exit is
    # never recorded twice.
    if (
        updated.state is MonitoringState.EXITED
        and prev_state is not MonitoringState.EXITED
        and updated.outcome_r is not None
        and updated.trade is not None
    ):
        trade = updated.trade
        _journal_trade_close(
            journal_store,
            source="monitoring_exit",
            strategy_name=updated.strategy_name,
            instrument=updated.instrument,
            timeframe=updated.timeframe,
            direction=str(trade.get("direction", "")),
            entry=float(trade["entry"]),
            stop_loss=float(trade["stop_loss"]),
            take_profit=float(trade["take_profit"]),
            outcome_r=updated.outcome_r,
            trade_plan_id=updated.trade_plan_id,
            monitoring_session_id=updated.id,
            ai_notes=_ai_notes_from_session(updated),
        )
    # Phase 5: notify on the loop events that matter — a
    # CONFIRMATION issued, a management instruction, an EXITED
    # outcome. A plain "hold" tick is not a notification.
    if (
        updated.state is MonitoringState.CONFIRMATION
        and prev_state is not MonitoringState.CONFIRMATION
        and updated.trade is not None
    ):
        trade = updated.trade
        _emit_notification(
            notification_store,
            type=NotificationType.CONFIRMATION,
            title=(
                f"{trade['direction']} {updated.instrument} "
                f"{updated.timeframe} confirmed — entry {trade['entry']}"
            ),
            body=(
                f"{trade['direction']} {updated.instrument} at "
                f"{trade['entry']}, stop loss {trade['stop_loss']}, "
                f"take profit {trade['take_profit']}, risk-to-reward "
                f"1:{trade['risk_reward_ratio']}"
                + (
                    f", {updated.risk['position_size_lots']} lots"
                    if updated.risk is not None
                    else ""
                )
                + ". Confirm to enter, or decline — no chasing."
            ),
            monitoring_session_id=updated.id,
            trade_plan_id=updated.trade_plan_id,
        )
    elif (
        updated.state is MonitoringState.EXITED
        and prev_state is not MonitoringState.EXITED
    ):
        _emit_notification(
            notification_store,
            type=NotificationType.EXIT,
            title=(
                f"Trade exited — {updated.outcome_r:+.2f}R"
                if updated.outcome_r is not None
                else "Trade exited"
            ),
            body=(
                f"Outcome: {updated.outcome_r:+.2f}R. "
                f"Exit reason: {updated.exit_reason}."
                if updated.outcome_r is not None
                else (updated.exit_reason or "The trade closed.")
            ),
            monitoring_session_id=updated.id,
            trade_plan_id=updated.trade_plan_id,
        )
    elif (
        updated.state is MonitoringState.MANAGING
        and len(updated.instruction_log) > prev_log_len
    ):
        latest = updated.instruction_log[-1]
        if latest.rule in monitoring.MANAGEMENT_ALERT_RULES:
            _emit_notification(
                notification_store,
                type=NotificationType.MANAGEMENT,
                title=latest.instruction,
                body=f"Rule: {latest.rule}",
                monitoring_session_id=updated.id,
                trade_plan_id=updated.trade_plan_id,
            )
    return updated.model_dump(mode="json")


def _activate_linked_plan(
    session: MonitoringSession,
    trade_plan_store: TradePlanStore,
) -> None:
    """Move the session's linked trade plan planned -> active.

    Shared by confirm-entry and took-trade: entering the trade in
    the app activates the plan. A plan in any other state than
    planned/active cannot be entered — 409.
    """
    if session.trade_plan_id is None:
        return
    linked = _load_trade_plan_or_404(
        session.trade_plan_id, trade_plan_store
    )
    if linked.status is TradePlanStatus.PLANNED:
        try:
            activated = apply_status_transition(
                linked, TradePlanStatus.ACTIVE, None
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        trade_plan_store.update(activated.model_dump(mode="json"))
    elif linked.status is not TradePlanStatus.ACTIVE:
        raise HTTPException(
            status_code=409,
            detail=(
                "linked trade plan is "
                f"{linked.status.value} — it cannot be entered"
            ),
        )


@app.post("/monitoring/sessions/{session_id}/confirm-entry", dependencies=[Depends(require_auth)])
def confirm_monitoring_entry(
    session_id: str,
    store: StrategyStore = Depends(get_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    journal_store: JournalStore = Depends(get_journal_store),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Trader confirms the instructed entry: CONFIRMATION -> IN_TRADE.

    The linked trade plan, if any, moves from planned to active.
    Confirming alone never trades — the app never places, modifies
    or cancels orders (Decision D2). To take the trade, the trader
    places it in their own broker and records it with
    ``took-trade``.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    # News guard (Step 3): re-check at the moment of entry — a
    # blackout may have opened since CONFIRMATION was issued.
    plan = store.get(session.strategy_id)
    if plan is not None:
        _news_block_or_409(plan, session.instrument, news_service)
    # Step 6: kill switch / daily loss re-checked at entry moment.
    block = _entry_block_reason(plan, journal_store, safety_store)
    if block:
        raise HTTPException(status_code=409, detail=block)
    try:
        updated = monitoring.confirm_entry(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    _activate_linked_plan(updated, trade_plan_store)

    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


@app.post("/monitoring/sessions/{session_id}/took-trade", dependencies=[Depends(require_auth)])
def took_trade(
    session_id: str,
    store: StrategyStore = Depends(get_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Trader took the instructed entry in their broker (Feature 11).

    The app never places trades — this records that the USER took
    the trade the AI called. From CONFIRMATION it confirms the
    entry first (session -> IN_TRADE, linked plan planned -> active,
    one trade counted), exactly like confirm-entry; from IN_TRADE /
    MANAGING it only logs. The journal entry is built from the
    session's validated levels (engine-approved entry/SL/TP/lots) —
    never from anything the trader types.

    Idempotent: a second call returns the existing open entry
    (``already_taken: true``) and changes nothing — a double-click
    never logs the trade twice and never counts a second trade.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    if session.state is MonitoringState.CONFIRMATION:
        # News guard (Step 3): same entry gate as confirm-entry.
        plan = store.get(session.strategy_id)
        if plan is not None:
            _news_block_or_409(plan, session.instrument, news_service)
        block = _entry_block_reason(plan, journal_store, safety_store)
        if block:
            raise HTTPException(status_code=409, detail=block)
        try:
            updated = monitoring.confirm_entry(session)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _activate_linked_plan(updated, trade_plan_store)
    elif session.state in (
        MonitoringState.IN_TRADE,
        MonitoringState.MANAGING,
    ):
        updated = session
    else:
        raise HTTPException(
            status_code=409,
            detail=(
                "no entry has been called — the AI must call an entry "
                f"(state is {session.state.value}) before it can be taken"
            ),
        )
    if updated.trade is None:
        raise HTTPException(
            status_code=409,
            detail="no validated trade levels — nothing to take",
        )
    existing = journal_store.find_open_for_monitoring_session(updated.id)
    if existing is not None:
        monitoring_store.update(updated.model_dump(mode="json"))
        return {
            "session": updated.model_dump(mode="json"),
            "journal_entry": existing,
            "already_taken": True,
        }
    trade = updated.trade
    risk = updated.risk or {}
    entry = journal_store.create(
        {
            "source": "user_took_trade",
            "strategy_name": updated.strategy_name,
            "instrument": updated.instrument,
            "timeframe": updated.timeframe,
            "direction": str(trade["direction"]),
            "entry": float(trade["entry"]),
            "stop_loss": float(trade["stop_loss"]),
            "take_profit": float(trade["take_profit"]),
            "lots": risk.get("position_size_lots"),
            "status": "open",
            "trade_plan_id": updated.trade_plan_id,
            "monitoring_session_id": updated.id,
            "ai_notes": _ai_notes_from_session(updated),
            "session": session_for_time(
                datetime.now(timezone.utc).isoformat()
            ),
            "note": (
                "Taken by the trader in their broker — the app never "
                "places trades."
            ),
        }
    )
    monitoring_store.update(updated.model_dump(mode="json"))
    return {
        "session": updated.model_dump(mode="json"),
        "journal_entry": entry,
        "already_taken": False,
    }


@app.post("/monitoring/sessions/{session_id}/close-trade", dependencies=[Depends(require_auth)])
def close_trade(
    session_id: str,
    req: CloseTradeRequest,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Trader closed the open trade in their broker (Feature 11).

    "I closed it" with the exit price. The outcome in R is computed
    by the backend risk engine from the session's validated
    entry/stop loss and this exit price — never by the frontend,
    never by the model. The linked trade plan closes with the same
    outcome, and the journal entry for the trade closes with it
    (the open "took trade" entry is closed in place when one
    exists; otherwise a closed entry is written once). The session
    moves to EXITED; the next tick returns the loop to WATCHING.
    """
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    try:
        updated = monitoring.close_trade_by_trader(session, req.exit_price)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if updated.trade_plan_id is not None:
        raw = trade_plan_store.get(updated.trade_plan_id)
        if raw is not None:
            try:
                linked = TradePlan(**raw)
            except Exception:
                linked = None
            if linked is not None and linked.status in (
                TradePlanStatus.ACTIVE,
                TradePlanStatus.MANAGED,
            ):
                try:
                    closed = apply_status_transition(
                        linked,
                        TradePlanStatus.CLOSED,
                        updated.outcome_r,
                    )
                except ValueError:
                    closed = None
                if closed is not None:
                    trade_plan_store.update(
                        closed.model_dump(mode="json")
                    )

    trade = updated.trade or {}
    journal_entry = _journal_trade_close(
        journal_store,
        source="user_closed_trade",
        strategy_name=updated.strategy_name,
        instrument=updated.instrument,
        timeframe=updated.timeframe,
        direction=str(trade.get("direction", "")),
        entry=float(trade["entry"]),
        stop_loss=float(trade["stop_loss"]),
        take_profit=float(trade["take_profit"]),
        outcome_r=updated.outcome_r if updated.outcome_r is not None else 0.0,
        trade_plan_id=updated.trade_plan_id,
        monitoring_session_id=updated.id,
        exit_price=req.exit_price,
        ai_notes=_ai_notes_from_session(updated),
    )
    if journal_entry is None and updated.trade_plan_id is not None:
        journal_entry = journal_store.find_closed_for_trade_plan(
            updated.trade_plan_id
        )

    monitoring_store.update(updated.model_dump(mode="json"))
    _emit_notification(
        notification_store,
        type=NotificationType.EXIT,
        title=(
            f"Trade closed by trader — "
            f"{updated.outcome_r:+.2f}R"
            if updated.outcome_r is not None
            else "Trade closed by trader"
        ),
        body=(
            f"Closed at {req.exit_price}. Outcome: "
            f"{updated.outcome_r:+.2f}R."
            if updated.outcome_r is not None
            else f"Closed at {req.exit_price}."
        ),
        monitoring_session_id=updated.id,
        trade_plan_id=updated.trade_plan_id,
    )
    return {
        "session": updated.model_dump(mode="json"),
        "journal_entry": journal_entry,
        "outcome_r": updated.outcome_r,
    }


@app.post("/monitoring/sessions/{session_id}/decline", dependencies=[Depends(require_auth)])
def decline_monitoring_entry(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Trader declines the instructed entry: CONFIRMATION -> WATCHING."""
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(status_code=409, detail="session is stopped")
    try:
        updated = monitoring.decline_entry(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


@app.post("/monitoring/sessions/{session_id}/stop", dependencies=[Depends(require_auth)])
def stop_monitoring_session(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Stop the session: any state -> IDLE. Idempotent — stopping an
    already-stopped session returns it unchanged. An open trade plan
    is left as-is; the trader manages it manually."""
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        return session.model_dump(mode="json")
    updated = monitoring.stop_session(session)
    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


@app.post("/monitoring/sessions/{session_id}/reset", dependencies=[Depends(require_auth)])
def reset_monitoring_session(
    session_id: str,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
) -> dict:
    """Reset the session: any state -> WATCHING, setup forgotten."""
    session = _load_session(session_id, monitoring_store)
    if session.stopped:
        raise HTTPException(
            status_code=409, detail="cannot reset a stopped session"
        )
    try:
        updated = monitoring.reset_session(session)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    monitoring_store.update(updated.model_dump(mode="json"))
    return updated.model_dump(mode="json")


# ------------------------------------------------------------ voice
# Phase 5: voice + notifications. HTTP-based voice in this phase:
# the browser records audio (MediaRecorder, push-to-talk), the
# backend transcribes it (provider STT), the grounded command
# handler in voice_commands.py answers from live state, and the
# reply is synthesised (provider TTS) and returned as audio. Full
# WebRTC transport is a later phase and is not faked here. The
# transcript is always kept — voice is never the only record of an
# instruction — and audio files are stored only when recording is
# enabled (opt-in, off by default).

MAX_AUDIO_BYTES = 10 * 1024 * 1024
ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/ogg",
    "audio/mp4",
    "audio/x-m4a",
}

_AUDIO_EXTENSIONS = {
    "audio/webm": "webm",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/x-m4a": "m4a",
}


def _load_voice_session(
    session_id: str, voice_store: VoiceSessionStore
) -> VoiceSession:
    raw = voice_store.get(session_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="voice session not found")
    try:
        return VoiceSession(**raw)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"stored voice session is corrupt: {exc}"
        ) from exc


def _voice_context(
    voice_session: VoiceSession,
    store: StrategyStore,
    monitoring_store: MonitoringSessionStore,
    trade_plan_store: TradePlanStore,
    journal_store: JournalStore,
) -> VoiceContext:
    """Build the live state a voice command is answered from."""
    session: MonitoringSession | None = None
    plan = None
    trade_plan: TradePlan | None = None
    if voice_session.monitoring_session_id is not None:
        raw = monitoring_store.get(voice_session.monitoring_session_id)
        if raw is not None:
            try:
                session = MonitoringSession(**raw)
            except Exception:
                session = None
        if session is not None:
            plan = store.get(session.strategy_id)
            if session.trade_plan_id is not None:
                raw_tp = trade_plan_store.get(session.trade_plan_id)
                if raw_tp is not None:
                    try:
                        trade_plan = TradePlan(**raw_tp)
                    except Exception:
                        trade_plan = None
    open_entries = journal_store.open_entries(
        voice_session_id=voice_session.id
    )
    return VoiceContext(
        monitoring_session=session,
        plan=plan,
        trade_plan=trade_plan,
        open_journal_entries=open_entries,
    )


def _apply_voice_action(
    result: CommandResult,
    ctx: VoiceContext,
    voice_session: VoiceSession,
    monitoring_store: MonitoringSessionStore,
    journal_store: JournalStore,
) -> str | None:
    """Apply a voice command's side effect.

    Returns None when the action was applied (or there was none),
    or a full sentence explaining why it could not be performed —
    the caller speaks that sentence instead of the planned reply.
    """
    if result.action is None:
        return None

    if result.action in ("pause", "resume"):
        session = ctx.monitoring_session
        if session is None:
            return "There's no monitoring session linked, so there's nothing to pause or resume."
        if result.action == "pause":
            if session.paused:
                return "Monitoring is already paused."
            session.paused = True
            monitoring.log_instruction(
                session,
                "Monitoring paused by voice.",
                rule="trader paused monitoring",
            )
        else:
            if not session.paused:
                return "Monitoring isn't paused."
            session.paused = False
            monitoring.log_instruction(
                session,
                "Monitoring resumed by voice.",
                rule="trader resumed monitoring",
            )
        monitoring_store.update(session.model_dump(mode="json"))
        return None

    if result.action == "log_trade":
        detail = result.action_detail
        entry = journal_store.create(
            {
                "source": "voice_log",
                "strategy_name": (
                    ctx.plan.name if ctx.plan is not None else None
                ),
                "timeframe": (
                    ctx.monitoring_session.timeframe
                    if ctx.monitoring_session is not None
                    else None
                ),
                "voice_session_id": voice_session.id,
                "monitoring_session_id": voice_session.monitoring_session_id,
                "trade_plan_id": (
                    ctx.trade_plan.id if ctx.trade_plan is not None else None
                ),
                "instrument": detail["instrument"],
                "direction": detail["direction"],
                "entry": detail["entry"],
                "stop_loss": detail["stop_loss"],
                "take_profit": detail["take_profit"],
                "ai_notes": (
                    _ai_notes_from_session(ctx.monitoring_session)
                    if ctx.monitoring_session is not None
                    else ""
                ),
                "session": session_for_time(
                    datetime.now(timezone.utc).isoformat()
                ),
                "note": "Logged by voice.",
            }
        )
        voice_session.journal_entry_ids.append(entry["id"])
        return None

    if result.action == "mark_exit":
        entry_id = result.action_detail.get("journal_entry_id")
        entry = journal_store.get(entry_id) if entry_id else None
        if entry is None or entry.get("status") != "open":
            return (
                "There's no open journal entry to mark exited. Log a "
                "trade first with 'log this trade'."
            )
        entry["status"] = "closed"
        entry["outcome_r"] = result.action_detail.get("outcome_r")
        entry["closed_at"] = datetime.now(timezone.utc).isoformat()
        if not entry.get("ai_notes") and ctx.monitoring_session is not None:
            notes = _ai_notes_from_session(ctx.monitoring_session)
            if notes:
                entry["ai_notes"] = notes
        if not entry.get("session"):
            entry["session"] = session_for_time(entry.get("created_at"))
        journal_store.update(entry)
        return None

    return None


async def _process_voice_turn(
    *,
    voice_session: VoiceSession,
    transcript: str,
    provider: VoiceProvider,
    store: StrategyStore,
    monitoring_store: MonitoringSessionStore,
    trade_plan_store: TradePlanStore,
    journal_store: JournalStore,
    voice_store: VoiceSessionStore,
    trader_audio: tuple[bytes, str] | None = None,
) -> dict:
    """Run one voice turn: command → action → spoken reply.

    The reply text comes from the grounded command handler; the
    audio comes from the provider's TTS. The transcript and the
    reply text are always recorded on the session. Audio files are
    stored only when recording is enabled. If TTS fails, the turns
    are still recorded (the conversation happened) and the endpoint
    reports the failure.
    """
    ctx = _voice_context(
        voice_session, store, monitoring_store, trade_plan_store, journal_store
    )
    result = handle_command(transcript, ctx)
    error = _apply_voice_action(
        result, ctx, voice_session, monitoring_store, journal_store
    )
    reply = error if error is not None else result.reply

    # Synthesise the spoken reply. A TTS failure does not lose the
    # turns — they are recorded below before the error is raised.
    audio_bytes: bytes | None = None
    content_type = "audio/mpeg"
    tts_error: Exception | None = None
    try:
        audio_bytes, content_type = await run_in_threadpool(
            provider.synthesize, reply
        )
    except VoiceProviderError as exc:
        tts_error = exc

    now = datetime.now(timezone.utc).isoformat()
    turn_no = len(voice_session.turns) // 2 + 1
    trader_audio_file: str | None = None
    if trader_audio is not None and voice_session.recording_enabled:
        audio, ext = trader_audio
        trader_audio_file = voice_store.save_recording(
            voice_session.id, f"turn-{turn_no}-trader.{ext}", audio
        )
    reply_audio_file: str | None = None
    if audio_bytes is not None and voice_session.recording_enabled:
        reply_audio_file = voice_store.save_recording(
            voice_session.id, f"turn-{turn_no}-reply.mp3", audio_bytes
        )
    voice_session.turns.append(
        VoiceTurn(
            speaker="trader",
            text=transcript,
            at=now,
            audio_file=trader_audio_file,
        )
    )
    voice_session.turns.append(
        VoiceTurn(
            speaker="assistant",
            text=reply,
            at=now,
            audio_file=reply_audio_file,
        )
    )
    voice_session.updated_at = now
    voice_store.update(voice_session.model_dump(mode="json"))

    if tts_error is not None:
        raise HTTPException(
            status_code=502, detail=f"text-to-speech failed: {tts_error}"
        ) from tts_error
    assert audio_bytes is not None
    return {
        "transcript": transcript,
        "reply_text": reply,
        "reply_audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
        "audio_content_type": content_type,
        "command": result.command,
        "action": result.action,
        "session": voice_session.model_dump(mode="json"),
    }


@app.post("/voice/sessions", status_code=201, dependencies=[Depends(require_auth)])
def create_voice_session(
    req: VoiceSessionCreate,
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """Start a voice session.

    Recording is off by default (opt-in). The mode is push-to-talk
    by default; continuous must be explicitly enabled. Linking a
    monitoring session lets the voice commands answer from its live
    state.
    """
    if req.monitoring_session_id is not None:
        _load_session(req.monitoring_session_id, monitoring_store)
    now = datetime.now(timezone.utc).isoformat()
    session = VoiceSession(
        id=uuid.uuid4().hex[:12],
        created_at=now,
        updated_at=now,
        monitoring_session_id=req.monitoring_session_id,
        recording_enabled=req.recording_enabled,
        mode=req.mode,
    )
    voice_store.create(session.model_dump(mode="json"))
    return {"created": True, "session": session.model_dump(mode="json")}


@app.get("/voice/sessions", dependencies=[Depends(require_auth)])
def list_voice_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """Most recent voice sessions first."""
    return {"sessions": voice_store.list(limit=limit)}


@app.get("/voice/sessions/{session_id}", dependencies=[Depends(require_auth)])
def get_voice_session(
    session_id: str,
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """One voice session, with its transcript."""
    return _load_voice_session(session_id, voice_store).model_dump(mode="json")


@app.post("/voice/sessions/{session_id}/turns", dependencies=[Depends(require_auth), Depends(voice_rate_limit)])
async def voice_turn(
    session_id: str,
    file: UploadFile = File(...),
    store: StrategyStore = Depends(get_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
    provider: VoiceProvider | None = Depends(get_voice_provider_dep),
) -> dict:
    """One spoken turn: record, transcribe, answer out loud.

    Multipart audio upload (webm, mp3, wav, ogg, m4a — max 10 MB).
    The audio is transcribed by the provider, the transcript is
    answered by the grounded command handler, and the reply is
    synthesised and returned as base64 audio alongside the reply
    text. Without a configured provider this is an honest 503 —
    never a fabricated transcript.
    """
    session = _load_voice_session(session_id, voice_store)
    if session.status != "active":
        raise HTTPException(
            status_code=409, detail="voice session has ended"
        )
    if file.content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Only audio uploads are accepted "
                f"(got {file.content_type or 'unknown type'})."
            ),
        )
    audio_bytes = await file.read()
    if len(audio_bytes) == 0:
        raise HTTPException(status_code=422, detail="Uploaded audio is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Audio is too large ({len(audio_bytes)} bytes). "
                "Maximum is 10 MB."
            ),
        )
    if provider is None:
        # No provider configured: honest 503, never a fabricated
        # transcript. Checked after upload validation so a bad upload
        # is still a 422.
        raise HTTPException(status_code=503, detail=VOICE_NOT_CONFIGURED_MESSAGE)
    try:
        transcript = await run_in_threadpool(
            provider.transcribe, audio_bytes, file.content_type
        )
    except VoiceProviderError as exc:
        raise HTTPException(
            status_code=502, detail=f"speech-to-text failed: {exc}"
        ) from exc
    return await _process_voice_turn(
        voice_session=session,
        transcript=transcript,
        provider=provider,
        store=store,
        monitoring_store=monitoring_store,
        trade_plan_store=trade_plan_store,
        journal_store=journal_store,
        voice_store=voice_store,
        trader_audio=(
            audio_bytes,
            _AUDIO_EXTENSIONS.get(file.content_type, "webm"),
        ),
    )


@app.post("/voice/sessions/{session_id}/commands", dependencies=[Depends(require_auth), Depends(voice_rate_limit)])
async def voice_text_command(
    session_id: str,
    req: VoiceCommandRequest,
    store: StrategyStore = Depends(get_store),
    monitoring_store: MonitoringSessionStore = Depends(get_monitoring_store),
    trade_plan_store: TradePlanStore = Depends(get_trade_plan_store),
    journal_store: JournalStore = Depends(get_journal_store),
    voice_store: VoiceSessionStore = Depends(get_voice_store),
    provider: VoiceProvider | None = Depends(get_voice_provider_dep),
) -> dict:
    """Send a voice command as text (quick-command buttons).

    The same path as a spoken turn — the text is the transcript —
    without recording audio. The reply is still synthesised, so the
    trader hears it. Without a configured provider this is a 503.
    """
    session = _load_voice_session(session_id, voice_store)
    if session.status != "active":
        raise HTTPException(
            status_code=409, detail="voice session has ended"
        )
    if provider is None:
        raise HTTPException(status_code=503, detail=VOICE_NOT_CONFIGURED_MESSAGE)
    return await _process_voice_turn(
        voice_session=session,
        transcript=req.text,
        provider=provider,
        store=store,
        monitoring_store=monitoring_store,
        trade_plan_store=trade_plan_store,
        journal_store=journal_store,
        voice_store=voice_store,
    )


@app.post("/voice/sessions/{session_id}/end", dependencies=[Depends(require_auth)])
def end_voice_session(
    session_id: str,
    voice_store: VoiceSessionStore = Depends(get_voice_store),
) -> dict:
    """End a voice session. Idempotent — ending an ended session
    returns it unchanged. Recording stops with the session."""
    session = _load_voice_session(session_id, voice_store)
    if session.status == "ended":
        return session.model_dump(mode="json")
    now = datetime.now(timezone.utc).isoformat()
    session.status = "ended"
    session.ended_at = now
    session.updated_at = now
    voice_store.update(session.model_dump(mode="json"))
    return session.model_dump(mode="json")


@app.delete("/voice/sessions/{session_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_voice_session(
    session_id: str,
    voice_store: VoiceSessionStore = Depends(get_voice_store),
    journal_store: JournalStore = Depends(get_journal_store),
) -> None:
    """Delete a voice session: transcript, recordings, and the
    journal link. The journal entries themselves survive — only the
    link to this voice session is cleared."""
    if voice_store.get(session_id) is None:
        raise HTTPException(status_code=404, detail="voice session not found")
    voice_store.delete(session_id)
    journal_store.clear_voice_link(session_id)


@app.post("/voice/speak", dependencies=[Depends(require_auth), Depends(voice_rate_limit)])
async def speak_instruction(
    req: SpeakRequest,
    provider: VoiceProvider | None = Depends(get_voice_provider_dep),
) -> dict:
    """Speak one instruction out loud (spoken alerts).

    Returns the text and the synthesised audio as base64. Without a
    configured provider this is an honest 503 — never fake audio.
    """
    if provider is None:
        raise HTTPException(status_code=503, detail=VOICE_NOT_CONFIGURED_MESSAGE)
    try:
        audio_bytes, content_type = await run_in_threadpool(
            provider.synthesize, req.text
        )
    except VoiceProviderError as exc:
        raise HTTPException(
            status_code=502, detail=f"text-to-speech failed: {exc}"
        ) from exc
    return {
        "text": req.text,
        "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
        "audio_content_type": content_type,
    }


# ------------------------------------------------------------ notifications
# Phase 5: in-app notifications for monitoring events and analysis
# verdicts. Created inline where the events happen (analysis
# endpoint, monitoring tick) — not by a separate polling job. An
# optional webhook (NOTIFY_WEBHOOK_URL) forwards them; a failed
# webhook delivery never breaks the request that produced the
# notification.


@app.get("/notifications", dependencies=[Depends(require_auth)])
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Most recent notifications first (`?unread_only=1` for unread)."""
    return {
        "notifications": notification_store.list(
            limit=limit, unread_only=unread_only
        )
    }


@app.post("/notifications/{notification_id}/read", dependencies=[Depends(require_auth)])
def mark_notification_read(
    notification_id: str,
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Mark one notification read."""
    raw = notification_store.mark_read(notification_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="notification not found")
    return raw


@app.post("/notifications/read-all", dependencies=[Depends(require_auth)])
def mark_all_notifications_read(
    notification_store: NotificationStore = Depends(get_notification_store),
) -> dict:
    """Mark every notification read."""
    return {"marked_read": notification_store.mark_all_read()}


# ------------------------------------------------------------ journal
# Phase 6: the journal is the one record of every live trade.
# Entries are written by trade-plan closes, monitoring exits and
# voice logs — there is no endpoint to invent a journal entry, so
# the numbers in GET /performance can only come from real, logged
# trades. Backtest trades are never stored here.


@app.get("/journal", dependencies=[Depends(require_auth)])
def list_journal(
    strategy: str | None = Query(default=None),
    instrument: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    journal_store: JournalStore = Depends(get_journal_store),
) -> dict:
    """Journal entries, newest first — live trades only.

    ``?strategy=`` matches the plan name exactly, ``?instrument=``
    the instrument exactly. Backtest trades never appear here.
    """
    return {
        "entries": journal_store.list(
            limit=limit, strategy=strategy, instrument=instrument
        )
    }


@app.get("/journal/{entry_id}", dependencies=[Depends(require_auth)])
def get_journal_entry(
    entry_id: str,
    journal_store: JournalStore = Depends(get_journal_store),
) -> dict:
    """One journal entry by id."""
    entry = journal_store.get(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="journal entry not found")
    return entry


@app.delete("/journal/{entry_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_journal_entry(
    entry_id: str,
    journal_store: JournalStore = Depends(get_journal_store),
) -> None:
    """Delete a journal entry. The trade is then gone from
    performance too — the dashboard only ever counts what is
    logged."""
    if not journal_store.delete(entry_id):
        raise HTTPException(status_code=404, detail="journal entry not found")


# ------------------------------------------------------------ performance
# Phase 6: metrics computed only from the trader's own closed live
# journal entries. Nothing is seeded, simulated, or presented as a
# promise.


@app.get("/performance", dependencies=[Depends(require_auth)])
def get_performance(
    journal_store: JournalStore = Depends(get_journal_store),
) -> dict:
    """Live performance: metrics + cumulative-R series + breakdowns.

    Computed only from closed live journal entries (trade-plan
    closes, monitoring exits, voice logs, paper broker closes and
    trades the trader took and closed themselves). An empty journal
    returns all zeros, an empty series and the note "no trades
    logged yet" — never fabricated numbers. Backtest trades are
    never counted.
    """
    return performance_summary(journal_store.list(limit=10000))



# ------------------------------------------------------------ scorecard
# Step 5: measured accuracy of every ENTER call presented, taken
# or not. Loading the scorecard attempts resolution of unresolved
# calls against OANDA closed candles; POST /scorecard/resolve also
# accepts MT5 bridge candles from the browser. Additive endpoints;
# no existing API shape changes. See docs/SCORECARD.md.


@app.get("/scorecard", dependencies=[Depends(require_auth)])
def get_scorecard(
    scorecard_store: ScorecardStore = Depends(get_scorecard_store),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Measured ENTER-call accuracy, by slice, with sample sizes.

    Attempts OANDA resolution of unresolved calls first (a feed
    failure leaves them unresolved with the reason recorded —
    this endpoint still returns 200 with the honest state).
    Hit-rate/expectancy denominators are finally-resolved calls
    only; expired/unresolved are counted separately. Slices under
    30 resolved calls are labelled "too few to judge".
    """
    attempt = _attempt_scorecard_resolution_oanda(
        scorecard_store, oanda_feed
    )
    payload = scorecard.summarize(scorecard_store.list(limit=1000))
    payload["resolution_attempt"] = attempt
    return payload


@app.post("/scorecard/resolve", dependencies=[Depends(require_auth)])
def resolve_scorecard(
    req: ScorecardResolveRequest,
    scorecard_store: ScorecardStore = Depends(get_scorecard_store),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Resolve unresolved ENTER calls now; return the scorecard.

    With ``candles_json`` (MT5 bridge payload from the browser)
    matching calls resolve against those closed candles; without
    it, resolution runs on OANDA candles fetched server-side.
    Malformed bridge payloads are 422. Calls that still cannot
    resolve stay unresolved with their reason — never invented.
    """
    if req.candles_json:
        try:
            attempt = _attempt_scorecard_resolution_bridge(
                scorecard_store, req.candles_json
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        attempt = _attempt_scorecard_resolution_oanda(
            scorecard_store, oanda_feed
        )
    payload = scorecard.summarize(scorecard_store.list(limit=1000))
    payload["resolution_attempt"] = attempt
    return payload


# ------------------------------------------------------------ structure
# Feature 8: the structure engine runs on MT5 candles supplied in
# the request body — the backend cannot reach the bridge (it lives
# on the user's machine next to the terminal), so the frontend
# sends what getBridgeCandles returned. The response is the exact
# measured structure (swings, BOS/CHoCH, sweeps, FVGs with CE,
# order blocks with mitigation, liquidity pools, dealing range,
# Fibonacci levels) — data for the AI and the trader, never a
# verdict. No risk number is computed here.


@app.post("/structure/analyse", dependencies=[Depends(require_auth)])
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


# ------------------------------------------------------------ backtests
# Phase 6: replay a saved plan over historical candles. Deterministic
# (same plan, same candles, same result), no lookahead, fills at the
# next bar's open. Results are descriptive of the tested history
# only — past performance is not a promise — and are stored
# separately from the journal, never counted in live performance.


@app.post("/backtests", status_code=201, dependencies=[Depends(require_auth)])
def run_backtest_endpoint(
    req: BacktestCreateRequest,
    store: StrategyStore = Depends(get_store),
    backtest_store: BacktestStore = Depends(get_backtest_store),
    feed: PriceFeed | None = Depends(get_feed_provider_dep),
) -> dict:
    """Run a backtest and store the result.

    ``candle_source`` is "simulated" (deterministic simulated feed,
    labelled — for tests and demos), "live" (the configured price
    feed's candles; without a configured feed this is an honest 503,
    never a silent fall-back to simulation), or "supplied" (the
    candles in the request — the MT5 bridge candles the frontend
    fetched, which the backend cannot reach itself). ``spread_pips``
    and ``slippage_pips`` are the adverse fill costs applied by
    the engine; both are recorded on the run.
    """
    if req.strategy_id is not None:
        plan = store.get(req.strategy_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="strategy plan not found")
    else:
        plan = store.get_active()
        if plan is None:
            raise HTTPException(status_code=404, detail="no active trading plan")

    if req.candle_source == "supplied":
        if not req.candles:
            raise HTTPException(
                status_code=422,
                detail=(
                    "candle_source 'supplied' needs candles in the "
                    "request — fetch them from the MT5 bridge and send "
                    "them with the run."
                ),
            )
        if not 20 <= len(req.candles) <= 500:
            raise HTTPException(
                status_code=422,
                detail=(
                    "supplied candles must be between 20 and 500 "
                    f"(got {len(req.candles)})"
                ),
            )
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
        candle_origin = "supplied"
    elif req.candle_source == "live":
        if feed is None:
            raise HTTPException(
                status_code=503, detail=FEED_NOT_CONFIGURED_MESSAGE
            )
        try:
            candles = feed.recent_candles(
                req.instrument, req.timeframe, req.candle_limit
            )
        except (UnmappableSymbolError, UnsupportedTimeframeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FeedError as exc:
            raise HTTPException(
                status_code=502, detail=f"price feed failed: {exc}"
            ) from exc
        candle_origin = "live"
    else:
        candles = SimulatedFeed().recent_candles(
            req.instrument, req.timeframe, req.candle_limit
        )
        candle_origin = "simulated"

    if not candles:
        raise HTTPException(
            status_code=422,
            detail="the price feed returned no candles for this instrument and timeframe",
        )

    result = run_backtest(
        plan,
        candles,
        instrument=req.instrument,
        timeframe=req.timeframe,
        candle_source=req.candle_source,
        candle_origin=candle_origin,
        account_balance=req.account_balance,
        risk_percent=req.risk_percent,
        pip_size=req.pip_size,
        pip_value_per_lot=req.pip_value_per_lot,
        spread_pips=req.spread_pips,
        slippage_pips=req.slippage_pips,
    )
    stored = backtest_store.create(result)
    return stored


@app.get("/backtests", dependencies=[Depends(require_auth)])
def list_backtests(
    limit: int = Query(default=20, ge=1, le=100),
    backtest_store: BacktestStore = Depends(get_backtest_store),
) -> dict:
    """Past backtest runs, newest first."""
    return {"backtests": backtest_store.list(limit=limit)}


@app.get("/backtests/{run_id}", dependencies=[Depends(require_auth)])
def get_backtest(
    run_id: str,
    backtest_store: BacktestStore = Depends(get_backtest_store),
) -> dict:
    """One backtest run by id."""
    run = backtest_store.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="backtest not found")
    return run


# ------------------------------------------------------------ feed
# Step 2: OANDA v20 read-only market data. The server fetches
# prices/candles itself, so the deployed app has exact structure
# data without the MT5 bridge (bridge stays the optional local
# source and wins when its candles are sent with an analysis).
# Every route here is a GET that only reads; unconfigured is an
# honest 503, an unmappable instrument/timeframe is a 422, and an
# upstream failure is a 502 — never a fabricated price or candle.


def _feed_or_503(oanda_feed: OandaFeed | None) -> OandaFeed:
    if oanda_feed is None:
        raise HTTPException(status_code=503, detail=FEED_NOT_CONFIGURED_MESSAGE)
    return oanda_feed


def _feed_call(fn, *args, **kwargs):
    """Run a feed call, mapping errors to honest HTTP statuses."""
    try:
        return fn(*args, **kwargs)
    except (UnmappableSymbolError, UnsupportedTimeframeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FeedError as exc:
        raise HTTPException(
            status_code=502, detail=f"OANDA feed failed: {exc}"
        ) from exc


@app.get("/news/events", dependencies=[Depends(require_auth)])
def news_events(
    instrument: str = Query(default="EUR/USD"),
    store: StrategyStore = Depends(get_store),
    news_service: NewsCalendarService = Depends(get_news_service_dep),
) -> dict:
    """Upcoming economic events + blackout state for an instrument.

    Additive endpoint (Step 3). ``status`` distinguishes ``ok``,
    ``blackout``, ``unconfigured`` (no CALENDAR_API_KEY),
    ``provider_down`` (configured but failing, incl. a plan
    without calendar access) and ``unmappable`` — unavailable
    data is never presented as an empty calendar. Event times
    are UTC; the UI renders Africa/Lagos.
    """
    plan = store.get_active()
    if plan is None:
        raise HTTPException(status_code=404, detail="no active trading plan")
    result = evaluate_for_plan(plan, instrument, service=news_service)
    body = result.to_dict()
    body["provider"] = news_service.provider.name
    body["plan"] = {
        "id": plan.id,
        "news_filter": plan.news_filter,
        "news_blackout_minutes_before": plan.news_blackout_minutes_before,
        "news_blackout_minutes_after": plan.news_blackout_minutes_after,
        "news_min_impact": plan.news_min_impact,
    }
    return body


@app.get("/feed/status", dependencies=[Depends(require_auth)])
def feed_status(
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Feed configuration status. Never returns the key or the
    full account id."""
    if oanda_feed is None:
        return {
            "provider": "oanda",
            "configured": False,
            "label": "OANDA v20 read-only feed — not configured",
            "detail": FEED_NOT_CONFIGURED_MESSAGE,
        }
    return {
        "provider": "oanda",
        "configured": True,
        "label": oanda_feed.label,
        "base_url": oanda_feed.base_url,
        "account_id_suffix": oanda_feed.account_id[-3:],
        "granularities": ["M1", "M5", "M15", "M30", "H1", "H4", "D", "W", "M"],
        "read_only": True,
    }


@app.get("/feed/price", dependencies=[Depends(require_auth)])
def feed_price(
    instrument: str = Query(min_length=1),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Live bid/ask/mid for one instrument (e.g. EURUSD, XAU/USD)."""
    feed = _feed_or_503(oanda_feed)
    quote = _feed_call(feed.latest_price, instrument)
    return {
        "instrument": quote.instrument,
        "oanda_instrument": oanda_instrument(instrument),
        "price": quote.price,
        "bid": quote.bid,
        "ask": quote.ask,
        "time": quote.time,
        "simulated": False,
        "label": quote.label,
        "source": "oanda",
    }


@app.get("/feed/candles", dependencies=[Depends(require_auth)])
def feed_candles(
    instrument: str = Query(min_length=1),
    timeframe: str = Query(default="15M", min_length=1),
    limit: int = Query(default=100, ge=1, le=5000),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Historical completed mid-price candles, oldest first.

    ``timeframe`` accepts the app spellings (15M, 1H, D1) and the
    OANDA granularities (M15, H1, D, W, M). The forming bar is
    excluded.
    """
    feed = _feed_or_503(oanda_feed)
    candles = _feed_call(feed.recent_candles, instrument, timeframe, limit)
    return {
        "instrument": instrument,
        "oanda_instrument": oanda_instrument(instrument),
        "timeframe": timeframe,
        "granularity": oanda_granularity(timeframe),
        "source": "oanda",
        "label": feed.label,
        "candles": [
            {
                "time": candle.time,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
                "complete": candle.complete,
            }
            for candle in candles
        ],
    }


@app.get("/feed/instruments", dependencies=[Depends(require_auth)])
def feed_instruments(
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Instruments available to the OANDA account."""
    feed = _feed_or_503(oanda_feed)
    return {"source": "oanda", "instruments": _feed_call(feed.instruments)}


@app.get("/feed/structure", dependencies=[Depends(require_auth)])
def feed_structure(
    instrument: str = Query(min_length=1),
    timeframe: str = Query(default="15M", min_length=1),
    limit: int = Query(default=100, ge=3, le=5000),
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Structure engine run server-side on OANDA candles.

    Same measured shape as POST /structure/analyse, plus
    ``source: "oanda"``. This is what lets the deployed app show
    exact structure with no MT5 bridge running.
    """
    feed = _feed_or_503(oanda_feed)
    candles = _feed_call(feed.recent_candles, instrument, timeframe, limit)
    try:
        result = analyse_structure(
            candles, symbol=instrument, timeframe=timeframe
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result["source"] = "oanda"
    result["oanda_instrument"] = oanda_instrument(instrument)
    result["granularity"] = oanda_granularity(timeframe)
    return result


# ------------------------------------------------------------ broker
# Read-only broker desk (Decision D2, 10 Dec 2026). The app never
# places, modifies or cancels orders: there is no execution gate,
# no order placement, no position closing, no price-tick feed.
# What stays is read-only: broker status, the paper account, the
# OANDA practice account, and open positions (paper + live).


@app.get("/broker/status", dependencies=[Depends(require_auth)])
def broker_status() -> dict:
    """Broker status (read-only): paper always available; live
    only when OANDA credentials are configured. The app never
    places, modifies or cancels orders."""
    return {
        "paper": {
            "available": True,
            "label": "PAPER — simulated execution, not a real broker",
        },
        "live": {
            "configured": OandaBroker.is_configured(),
            "label": "LIVE — real broker data (OANDA practice)",
        },
        "warning": (
            "Read-only broker desk. The app never places, modifies "
            "or cancels orders — take any trade in your own broker "
            "and record it with took-trade / close-trade."
        ),
    }


@app.get("/broker/account", dependencies=[Depends(require_auth)])
def broker_account(
    broker: str = Query(default="paper", pattern="^(paper|live)$"),
    broker_store: BrokerStore = Depends(get_broker_store),
    oanda: OandaBroker | None = Depends(get_oanda_broker_dep),
) -> dict:
    """Account summary. Paper by default (paper balances only);
    live only when OANDA credentials are configured (503 without
    them)."""
    if broker == "live":
        if oanda is None:
            raise HTTPException(
                status_code=503, detail=BROKER_NOT_CONFIGURED_MESSAGE
            )
        try:
            return oanda.get_account()
        except BrokerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return PaperBroker(broker_store).get_account()


@app.get("/broker/positions", dependencies=[Depends(require_auth)])
def list_broker_positions(
    broker: str = Query(default="paper", pattern="^(paper|live)$"),
    open_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    broker_store: BrokerStore = Depends(get_broker_store),
    oanda: OandaBroker | None = Depends(get_oanda_broker_dep),
) -> dict:
    """Positions. Paper by default; live reads the broker (503
    without credentials)."""
    if broker == "live":
        if oanda is None:
            raise HTTPException(
                status_code=503, detail=BROKER_NOT_CONFIGURED_MESSAGE
            )
        try:
            return {"positions": oanda.list_positions(limit=limit)}
        except BrokerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "positions": PaperBroker(broker_store).list_positions(
            limit=limit, open_only=open_only
        )
    }

"""Shared FastAPI dependencies and process-wide store singletons.

Phase R2 split: moved verbatim from main.py. Every router imports
these same function objects, so dependency overrides keyed on them
(tests use ``main.get_*``, re-exported from here) keep working.
No router or service is imported here — this module sits below both.
"""

import os
from analysis import (
    daily_loss_status,
    day_totals,
)
from broker import (
    BrokerNotConfiguredError,
    OandaBroker,
    get_oanda_broker,
)
from fastapi import HTTPException
from feed import (
    FeedNotConfiguredError,
    OandaFeed,
    PriceFeed,
    get_oanda_feed,
    get_price_feed,
)
from hardening import (
    kill_switch_reason,
    kill_switch_status,
)
from models import NotificationType
from news_calendar import (
    NewsCalendarService,
    evaluate_for_plan,
    get_news_service,
)
from notifications import emit_notification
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
from vision import (
    VisionNotConfiguredError,
    VisionProvider,
    get_second_vision_provider,
    get_vision_provider,
)
from voice import (
    VoiceNotConfiguredError,
    VoiceProvider,
    get_voice_provider,
)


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

"""Step 3 news-calendar guard tests — recorded fixtures only.

No live calls, no keys: FMP parsing is proven against a
recorded-shape payload via httpx MockTransport; guard behaviour
uses FixtureCalendarProvider / failing / unconfigured services.
"""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import main
import monitoring
from analysis import apply_hard_guards
from models import DEFAULT_PLAN, MonitoringSession, MonitoringState, TradingPlan
from monitoring import TickObservation
from news_calendar import (
    CalendarNotConfiguredError,
    CalendarProviderError,
    EconomicEvent,
    FailingCalendarProvider,
    FixtureCalendarProvider,
    FmpCalendarProvider,
    NewsCalendarService,
    UnmappableInstrumentError,
    currencies_for_instrument,
    parse_fmp_events,
)

UTC = timezone.utc
EVENT_AT = datetime(2026, 12, 11, 13, 30, tzinfo=UTC)  # 14:30 Lagos

CPI = EconomicEvent(
    name="CPI m/m", currency="USD", impact="high",
    starts_at=EVENT_AT, country="US", estimate=0.3, previous=0.2,
)
ECB = EconomicEvent(
    name="ECB Rate Decision", currency="EUR", impact="high",
    starts_at=EVENT_AT + timedelta(hours=2), country="EU",
)
LOW_USD = EconomicEvent(
    name="Crude Oil Inventories", currency="USD", impact="low",
    starts_at=EVENT_AT, country="US",
)


def service(events):
    return NewsCalendarService(FixtureCalendarProvider(events))


def evaluate(svc, now, **kw):
    return svc.evaluate(instrument=kw.pop("instrument", "EUR/USD"), now=now, **kw)


# --- currency mapping -------------------------------------------------

@pytest.mark.parametrize("instrument,expected", [
    ("EURUSD", ("EUR", "USD")),
    ("EUR/USD", ("EUR", "USD")),
    ("EUR_USD", ("EUR", "USD")),
    ("GBP/JPY", ("GBP", "JPY")),
    ("USD/CHF", ("USD", "CHF")),
    ("EURUSDM", ("EUR", "USD")),
    ("XAUUSD", ("USD",)),
    ("XAU/USD", ("USD",)),
    ("US30", ("USD",)),
    ("NAS100", ("USD",)),
    ("SPX500", ("USD",)),
    ("GER40", ("EUR",)),
    ("UK100", ("GBP",)),
    ("BTCUSD", ("USD",)),
])
def test_currency_mapping(instrument, expected):
    assert currencies_for_instrument(instrument) == expected


@pytest.mark.parametrize("instrument", ["", "FOO", "EUR/USD/JPY", "XYZABC", "AAPL"])
def test_unmappable_fails_clearly(instrument):
    with pytest.raises(UnmappableInstrumentError):
        currencies_for_instrument(instrument)


def test_unmappable_instrument_blocks_fail_closed():
    result = evaluate(service([CPI]), EVENT_AT, instrument="AAPL")
    assert result.status == "unmappable"
    assert result.blocked is True


# --- window maths ------------------------------------------------------

def test_blackout_boundaries_inclusive():
    svc = service([CPI])
    # Default window: [12:?? T-30m, T+15m] around 13:30 UTC.
    assert evaluate(svc, EVENT_AT - timedelta(minutes=31)).blocked is False
    assert evaluate(svc, EVENT_AT - timedelta(minutes=30)).blocked is True
    assert evaluate(svc, EVENT_AT).blocked is True
    assert evaluate(svc, EVENT_AT + timedelta(minutes=15)).blocked is True
    assert evaluate(svc, EVENT_AT + timedelta(minutes=16)).blocked is False


def test_custom_window():
    svc = service([CPI])
    kw = dict(blackout_minutes_before=5, blackout_minutes_after=60)
    assert evaluate(svc, EVENT_AT - timedelta(minutes=6), **kw).blocked is False
    assert evaluate(svc, EVENT_AT + timedelta(minutes=60), **kw).blocked is True
    assert evaluate(svc, EVENT_AT + timedelta(minutes=61), **kw).blocked is False


def test_blackout_names_event_and_utc_time():
    result = evaluate(service([CPI]), EVENT_AT)
    assert result.status == "blackout"
    reason = result.block_reason()
    assert "USD CPI m/m" in reason
    assert "13:30 UTC" in reason  # event time stays UTC in the API
    assert result.to_dict()["display_timezone"] == "Africa/Lagos"
    assert result.to_dict()["blackout_event"]["starts_at_utc"].endswith("+00:00")


def test_only_relevant_currencies_block():
    # USD event does not block EUR/GBP; EUR event does.
    svc = service([CPI, ECB])
    assert evaluate(svc, EVENT_AT, instrument="EUR/GBP").blocked is False
    assert evaluate(svc, ECB.starts_at, instrument="EUR/GBP").blocked is True
    # Gold is USD-driven.
    assert evaluate(svc, EVENT_AT, instrument="XAUUSD").blocked is True


def test_high_impact_only_by_default():
    svc = service([LOW_USD])
    assert evaluate(svc, EVENT_AT).blocked is False
    assert evaluate(svc, EVENT_AT, min_impact="low").blocked is True


def test_upcoming_events_listed():
    result = evaluate(service([CPI, ECB]), EVENT_AT - timedelta(hours=3))
    assert result.status == "ok"
    assert [e.name for e in result.upcoming] == ["CPI m/m", "ECB Rate Decision"]


# --- fail-safe ----------------------------------------------------------

def test_unconfigured_blocks_and_is_distinct():
    svc = NewsCalendarService(FmpCalendarProvider(api_key=None))
    result = evaluate(svc, EVENT_AT)
    assert result.status == "unconfigured"
    assert result.blocked is True
    assert "news data unavailable" in result.block_reason()


def test_provider_down_blocks_and_is_distinct():
    svc = NewsCalendarService(FailingCalendarProvider())
    result = evaluate(svc, EVENT_AT)
    assert result.status == "provider_down"
    assert result.blocked is True


def test_news_filter_off_never_blocks():
    for svc in (
        NewsCalendarService(FmpCalendarProvider(api_key=None)),
        NewsCalendarService(FailingCalendarProvider()),
        service([CPI]),
    ):
        result = evaluate(svc, EVENT_AT, news_filter="off")
        assert result.status == "off"
        assert result.blocked is False


def test_open_trade_warning_not_forced_exit():
    result = evaluate(service([CPI]), EVENT_AT)
    assert result.warning is not None
    assert "no forced exit" in result.warning
    assert "CPI m/m" in result.warning


def test_cache_limits_provider_calls():
    provider = FixtureCalendarProvider([CPI])
    svc = NewsCalendarService(provider, cache_ttl_seconds=3600)
    for _ in range(5):
        evaluate(svc, EVENT_AT)
    assert provider.calls == 1


# --- FMP adapter parsing (recorded shape) -------------------------------

FMP_FIXTURE = [
    {
        "date": "2026-12-11 13:30:00", "country": "US",
        "event": "CPI m/m", "currency": "USD", "previous": 0.2,
        "estimate": 0.3, "actual": None, "change": None,
        "impact": "High", "changePercentage": None,
    },
    {
        "date": "2026-12-11 15:30:00", "country": "EU",
        "event": "ECB Rate Decision", "currency": "EUR",
        "previous": 2.0, "estimate": 2.0, "actual": None,
        "change": None, "impact": "High", "changePercentage": None,
    },
    {"date": "not-a-date", "event": "Broken", "currency": "USD", "impact": "High"},
    {"date": "2026-12-11 16:00:00", "event": "", "currency": "USD"},
]


def test_parse_fmp_fixture():
    events = parse_fmp_events(FMP_FIXTURE)
    assert [e.name for e in events] == ["CPI m/m", "ECB Rate Decision"]
    assert events[0].starts_at == EVENT_AT
    assert events[0].starts_at.tzinfo == UTC
    assert events[0].impact == "high"
    assert events[0].estimate == 0.3


def test_fmp_adapter_via_mock_transport():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json=FMP_FIXTURE)

    provider = FmpCalendarProvider(
        api_key="fixture-key",
        transport=httpx.MockTransport(handler),
    )
    events = provider.fetch_events(EVENT_AT, EVENT_AT + timedelta(days=7))
    assert len(events) == 2
    assert "stable/economic-calendar" in seen["url"]
    assert "from=2026-12-11" in seen["url"]


def test_fmp_free_plan_402_is_provider_down_not_empty():
    provider = FmpCalendarProvider(
        api_key="fixture-key",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(402, json={"error": "upgrade"})
        ),
    )
    with pytest.raises(CalendarProviderError, match="does not include"):
        provider.fetch_events(EVENT_AT, EVENT_AT + timedelta(days=1))


def test_fmp_no_key_is_unconfigured():
    with pytest.raises(CalendarNotConfiguredError):
        FmpCalendarProvider(api_key=None).fetch_events(
            EVENT_AT, EVENT_AT + timedelta(days=1)
        )


# --- plan fields ---------------------------------------------------------

def test_plan_news_defaults_and_validation():
    plan = TradingPlan(id="p1")
    assert plan.news_filter == "on"
    assert plan.news_blackout_minutes_before == 30
    assert plan.news_blackout_minutes_after == 15
    assert plan.news_min_impact == "high"
    # Pre-Step-3 saved plan (no news keys) loads with defaults.
    old = TradingPlan(id="p2", **{"name": "old"})
    assert old.news_filter == "on"
    with pytest.raises(Exception):
        TradingPlan(id="p3", news_filter="maybe")
    with pytest.raises(Exception):
        TradingPlan(id="p4", news_blackout_minutes_before=-1)


# --- hard-guard composition (analysis) -----------------------------------

def _guards(status, news, open_trade=None):
    return apply_hard_guards(
        status=status, direction="BUY", engine_approved=True,
        highest_bias="bullish", trades_today=0, daily_net_r=0.0,
        plan=DEFAULT_PLAN, open_trade=open_trade, news=news,
    )


def test_enter_downgraded_to_wait_in_blackout():
    news = evaluate(service([CPI]), EVENT_AT)
    final, reasons = _guards("ENTER_BUY", news)
    assert final == "WAIT"
    assert any("CPI m/m" in r for r in reasons)


def test_wait_never_upgraded_by_news_guard():
    news = evaluate(service([]), EVENT_AT)  # ok, no events
    final, _ = _guards("WAIT", news)
    assert final == "WAIT"
    news_blocked = evaluate(service([CPI]), EVENT_AT)
    final, _ = _guards("WAIT", news_blocked)
    assert final == "WAIT"


def test_open_trade_gets_warning_status_unchanged():
    news = evaluate(service([CPI]), EVENT_AT)
    final, reasons = _guards("HOLD", news, open_trade={"direction": "BUY"})
    assert final == "HOLD"
    assert any("no forced exit" in r for r in reasons)


def test_unavailable_news_downgrades_enter():
    news = evaluate(NewsCalendarService(FailingCalendarProvider()), EVENT_AT)
    final, reasons = _guards("ENTER_SELL", news)
    assert final == "WAIT"
    assert any("news data unavailable" in r for r in reasons)


# --- monitoring loop ------------------------------------------------------

def _session(state=MonitoringState.WAITING, **kw):
    return MonitoringSession(
        id="s1", created_at="2026-12-11T00:00:00+00:00",
        updated_at="2026-12-11T00:00:00+00:00",
        strategy_id=DEFAULT_PLAN.id, strategy_name=DEFAULT_PLAN.name,
        instrument="EUR/USD", timeframe="15M", state=state,
        feed_mode="simulated", feed_label="SIMULATED", **kw,
    )


def _confirming_obs():
    return TickObservation(
        price=1.0850, direction="BUY", entry=1.0850,
        stop_loss=1.0830, take_profit=1.0890,
        conditions={
            c: (True, "ok") for c in DEFAULT_PLAN.entry_conditions
        },
    )


def test_monitoring_confirmation_blocked_in_blackout():
    news = evaluate(service([CPI]), EVENT_AT)
    updated = monitoring.advance(
        _session(), DEFAULT_PLAN, _confirming_obs(), news=news
    )
    assert updated.state is MonitoringState.WAITING
    latest = updated.instruction_log[-1]
    assert latest.rule == "news blackout guard"
    assert "CPI m/m" in latest.instruction
    assert "WAIT" in latest.instruction


def test_monitoring_confirmation_allowed_when_clear():
    news = evaluate(service([]), EVENT_AT)
    updated = monitoring.advance(
        _session(), DEFAULT_PLAN, _confirming_obs(), news=news
    )
    assert updated.state is MonitoringState.CONFIRMATION


def test_monitoring_open_confirmation_withdrawn_in_blackout():
    news = evaluate(service([]), EVENT_AT)
    confirmed = monitoring.advance(
        _session(), DEFAULT_PLAN, _confirming_obs(), news=news
    )
    assert confirmed.state is MonitoringState.CONFIRMATION
    blocked = evaluate(service([CPI]), EVENT_AT)
    updated = monitoring.advance(
        confirmed, DEFAULT_PLAN, TickObservation(price=1.0850), news=blocked
    )
    assert updated.state is MonitoringState.WAITING
    assert "CPI m/m" in updated.instruction_log[-1].instruction


def test_monitoring_open_trade_warns_never_exits():
    news = evaluate(service([]), EVENT_AT)
    confirmed = monitoring.advance(
        _session(), DEFAULT_PLAN, _confirming_obs(), news=news
    )
    in_trade = monitoring.confirm_entry(confirmed)
    blocked = evaluate(service([CPI]), EVENT_AT)
    updated = monitoring.advance(
        in_trade, DEFAULT_PLAN, TickObservation(price=1.0855), news=blocked
    )
    assert updated.state is MonitoringState.MANAGING  # not EXITED
    assert any(
        "no forced exit" in r
        for r in updated.instruction_log[-1].reasons
    )


# --- API ------------------------------------------------------------------

@pytest.fixture()
def client():
    return TestClient(main.app)


def _override_news(svc):
    main.app.dependency_overrides[main.get_news_service_dep] = lambda: svc


def test_news_events_endpoint_unconfigured_vs_down(client):
    _override_news(NewsCalendarService(FmpCalendarProvider(api_key=None)))
    body = client.get("/news/events?instrument=EUR/USD").json()
    assert body["status"] == "unconfigured"
    assert body["blocked"] is True
    assert body["upcoming_events"] == []

    _override_news(NewsCalendarService(FailingCalendarProvider()))
    body = client.get("/news/events?instrument=EUR/USD").json()
    assert body["status"] == "provider_down"
    assert body["blocked"] is True


def test_news_events_endpoint_ok_lists_upcoming(client):
    future = EconomicEvent(
        name="NFP", currency="USD", impact="high",
        starts_at=datetime.now(UTC) + timedelta(hours=3), country="US",
    )
    _override_news(service([future]))
    body = client.get("/news/events?instrument=XAUUSD").json()
    assert body["status"] == "ok"
    assert body["currencies"] == ["USD"]
    assert body["upcoming_events"][0]["name"] == "NFP"
    assert body["display_timezone"] == "Africa/Lagos"
    assert body["plan"]["news_blackout_minutes_before"] == 30


def test_confirm_entry_blocked_when_news_unavailable(client):
    # Calendar available: reach CONFIRMATION.
    _override_news(service([]))
    created = client.post(
        "/monitoring/sessions", json={"instrument": "EUR/USD"}
    ).json()["session"]
    tick = client.post(
        f"/monitoring/sessions/{created['id']}/tick",
        json={
            "price": 1.0850, "direction": "BUY", "entry": 1.0850,
            "stop_loss": 1.0830, "take_profit": 1.0890,
            "conditions": [
                {"rule": c, "passed": True, "evidence": "ok"}
                for c in DEFAULT_PLAN.entry_conditions
            ],
        },
    ).json()
    assert tick["state"] == "CONFIRMATION"
    # Calendar goes down before the trader confirms: fail closed.
    _override_news(NewsCalendarService(FailingCalendarProvider()))
    response = client.post(
        f"/monitoring/sessions/{created['id']}/confirm-entry"
    )
    assert response.status_code == 409
    assert "news data unavailable" in response.json()["detail"]

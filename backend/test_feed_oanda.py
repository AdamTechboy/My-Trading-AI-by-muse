"""Tests for Step 2: the OANDA v20 read-only feed (feed.py).

All provider responses are recorded fixtures in OANDA's v20
shapes, served through httpx.MockTransport — no live calls, no
real keys (the token below is a fixture placeholder, not a
credential). The tests prove: symbol/timeframe mapping with
clear failure on the unmappable, pricing/candles/instruments
parsing, completed-candles-only, retries, the candle cache, the
honest 503 when unconfigured, the /feed/* endpoints, and the
structure source priority (bridge > OANDA > screenshots only).

Run with:  python3 -m pytest backend/test_feed_oanda.py -v
"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

import feed as feed_module
import main
from feed import (
    Candle,
    FeedError,
    FeedNotConfiguredError,
    OandaFeed,
    UnmappableSymbolError,
    UnsupportedTimeframeError,
    get_price_feed,
    oanda_granularity,
    oanda_instrument,
)
from store import (
    AnalysisStore,
    JournalStore,
    MonitoringSessionStore,
    NotificationStore,
    StrategyStore,
    TradePlanStore,
)
from test_structured_analysis import BUY, PNG_1X1
from vision_mock import MockVisionProvider

FIXTURE_TOKEN = "fixture-token-not-a-real-key"
FIXTURE_ACCOUNT = "101-001-0000000-001"

# Recorded v20 shapes (values invented for the fixture).
PRICING_FIXTURE = {
    "time": "2026-12-11T08:00:00.000000000Z",
    "prices": [
        {
            "type": "PRICE",
            "instrument": "EUR_USD",
            "time": "2026-12-11T08:00:00.000000000Z",
            "status": "tradeable",
            "tradeable": True,
            "bids": [{"price": "1.08694", "liquidity": 10000000}],
            "asks": [{"price": "1.08708", "liquidity": 10000000}],
            "closeoutBid": "1.08694",
            "closeoutAsk": "1.08708",
        },
        {
            "type": "PRICE",
            "instrument": "XAU_USD",
            "time": "2026-12-11T08:00:00.000000000Z",
            "status": "tradeable",
            "tradeable": True,
            "bids": [{"price": "2650.10", "liquidity": 1000}],
            "asks": [{"price": "2650.50", "liquidity": 1000}],
            "closeoutBid": "2650.10",
            "closeoutAsk": "2650.50",
        },
    ],
}

INSTRUMENTS_FIXTURE = {
    "instruments": [
        {
            "name": "EUR_USD",
            "type": "CURRENCY",
            "displayName": "EUR/USD",
            "pipLocation": -4,
            "minimumTradeSize": "1",
        },
        {
            "name": "XAU_USD",
            "type": "METAL",
            "displayName": "Gold",
            "pipLocation": -2,
            "minimumTradeSize": "1",
        },
    ]
}


def candles_fixture(count=6, *, last_complete=False):
    candles = []
    price = 1.0800
    for i in range(count):
        open_price = price
        close = round(price + (0.0010 if i % 2 == 0 else -0.0006), 5)
        candles.append(
            {
                "time": f"2026-12-11T{8 + i:02d}:00:00.000000000Z",
                "volume": 100 + i,
                "complete": True if i < count - 1 else last_complete,
                "mid": {
                    "o": f"{open_price:.5f}",
                    "h": f"{max(open_price, close) + 0.0004:.5f}",
                    "l": f"{min(open_price, close) - 0.0004:.5f}",
                    "c": f"{close:.5f}",
                },
            }
        )
        price = close
    return {"instrument": "EUR_USD", "granularity": "M15", "candles": candles}


def make_feed(handler, **kwargs):
    kwargs.setdefault("sleep", lambda _seconds: None)
    return OandaFeed(
        api_key=FIXTURE_TOKEN,
        account_id=FIXTURE_ACCOUNT,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def fixture_handler(requests):
    def handler(request):
        requests.append(request)
        path = request.url.path
        if path.endswith("/pricing"):
            return httpx.Response(200, json=PRICING_FIXTURE)
        if path.endswith("/instruments"):
            return httpx.Response(200, json=INSTRUMENTS_FIXTURE)
        if path.endswith("/candles"):
            count = int(request.url.params.get("count", "6"))
            return httpx.Response(200, json=candles_fixture(count))
        return httpx.Response(404, json={"errorMessage": "not found"})

    return handler


# ----------------------------------------------------------------------
# Mapping
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "symbol,expected",
    [
        ("EURUSD", "EUR_USD"),
        ("EUR/USD", "EUR_USD"),
        ("eur/usd", "EUR_USD"),
        ("EUR_USD", "EUR_USD"),
        ("XAUUSD", "XAU_USD"),
        ("XAU/USD", "XAU_USD"),
        ("GBPJPY", "GBP_JPY"),
        ("USD/CHF", "USD_CHF"),
        ("US30", "US30_USD"),
        ("NAS100", "NAS100_USD"),
        ("SPX500", "SPX500_USD"),
        ("GER40", "DE30_EUR"),
        ("BTCUSD", "BTC_USD"),
        ("USD/CNH", "USD_CNH"),
    ],
)
def test_symbol_mapping(symbol, expected):
    assert oanda_instrument(symbol) == expected


@pytest.mark.parametrize(
    "symbol", ["", "EURUSDM", "FOOBAR", "EUR", "123456", "EUR/USD/JPY", "XYZ_ABC"]
)
def test_unmappable_symbol_fails_clearly(symbol):
    with pytest.raises(UnmappableSymbolError):
        oanda_instrument(symbol)


@pytest.mark.parametrize(
    "timeframe,expected",
    [
        ("M1", "M1"), ("1M", "M1"),
        ("M5", "M5"), ("5M", "M5"),
        ("M15", "M15"), ("15M", "M15"),
        ("M30", "M30"), ("30M", "M30"),
        ("H1", "H1"), ("1H", "H1"),
        ("H4", "H4"), ("4H", "H4"),
        ("D", "D"), ("D1", "D"), ("1D", "D"),
        ("W", "W"), ("W1", "W"), ("1W", "W"),
        ("M", "M"), ("MN", "M"),
    ],
)
def test_timeframe_mapping(timeframe, expected):
    assert oanda_granularity(timeframe) == expected


@pytest.mark.parametrize("timeframe", ["", "M2", "2H", "M10", "tick"])
def test_unsupported_timeframe_fails_clearly(timeframe):
    with pytest.raises(UnsupportedTimeframeError):
        oanda_granularity(timeframe)


# ----------------------------------------------------------------------
# Pricing / instruments / candles parsing
# ----------------------------------------------------------------------


def test_latest_price_bid_ask_mid_and_read_only_get():
    requests = []
    feed = make_feed(fixture_handler(requests))
    quote = feed.latest_price("EURUSD")
    assert quote.bid == pytest.approx(1.08694)
    assert quote.ask == pytest.approx(1.08708)
    assert quote.price == pytest.approx((1.08694 + 1.08708) / 2)
    assert quote.simulated is False
    assert quote.source == "oanda"
    assert "practice" in quote.label
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    assert request.url.path == f"/v3/accounts/{FIXTURE_ACCOUNT}/pricing"
    assert request.url.params["instruments"] == "EUR_USD"
    assert request.headers["Authorization"] == f"Bearer {FIXTURE_TOKEN}"


def test_latest_prices_multiple_instruments_in_order():
    feed = make_feed(fixture_handler([]))
    quotes = feed.latest_prices(["XAU/USD", "EUR/USD"])
    assert [q.instrument for q in quotes] == ["XAU/USD", "EUR/USD"]
    assert quotes[0].bid == pytest.approx(2650.10)


def test_not_tradeable_price_is_an_error_not_a_guess():
    payload = json.loads(json.dumps(PRICING_FIXTURE))
    payload["prices"][0]["tradeable"] = False
    payload["prices"][0]["status"] = "non-tradeable"
    feed = make_feed(lambda request: httpx.Response(200, json=payload))
    with pytest.raises(FeedError, match="not tradeable"):
        feed.latest_price("EUR/USD")


def test_empty_pricing_response_is_an_error():
    feed = make_feed(
        lambda request: httpx.Response(200, json={"prices": []})
    )
    with pytest.raises(FeedError):
        feed.latest_price("EUR/USD")


def test_instruments_list():
    requests = []
    feed = make_feed(fixture_handler(requests))
    instruments = feed.instruments()
    assert [item["name"] for item in instruments] == ["EUR_USD", "XAU_USD"]
    assert instruments[0]["display_name"] == "EUR/USD"
    assert requests[0].method == "GET"
    assert requests[0].url.path == f"/v3/accounts/{FIXTURE_ACCOUNT}/instruments"


def test_candles_completed_only_oldest_first():
    requests = []
    feed = make_feed(fixture_handler(requests))
    candles = feed.recent_candles("EUR/USD", "15M", 5)
    # 6 requested (limit + forming bar), forming bar dropped.
    assert requests[0].url.params["count"] == "6"
    assert requests[0].url.params["granularity"] == "M15"
    assert requests[0].url.params["price"] == "M"
    assert requests[0].url.path == "/v3/instruments/EUR_USD/candles"
    assert len(candles) == 5
    assert all(candle.complete for candle in candles)
    assert candles[0].time < candles[-1].time
    assert candles[0].open == pytest.approx(1.0800)
    assert candles[0].volume == 100


def test_candles_include_incomplete_when_asked():
    feed = make_feed(fixture_handler([]))
    candles = feed.recent_candles(
        "EUR/USD", "M15", 6, include_incomplete=True
    )
    assert len(candles) == 6
    assert candles[-1].complete is False


def test_candles_all_timeframes_map_to_granularity():
    seen = []

    def handler(request):
        seen.append(request.url.params["granularity"])
        return httpx.Response(200, json=candles_fixture(4, last_complete=True))

    feed = make_feed(handler, cache_ttl_seconds=0)
    for timeframe in ["M1", "M5", "M15", "M30", "H1", "H4", "D", "W", "M"]:
        feed.recent_candles("EUR/USD", timeframe, 3)
    assert seen == ["M1", "M5", "M15", "M30", "H1", "H4", "D", "W", "M"]


def test_malformed_candle_is_an_error():
    payload = candles_fixture(3, last_complete=True)
    del payload["candles"][0]["mid"]
    feed = make_feed(lambda request: httpx.Response(200, json=payload))
    with pytest.raises(FeedError, match="could not be read"):
        feed.recent_candles("EUR/USD", "15M", 3)


# ----------------------------------------------------------------------
# Retries, cache, configuration
# ----------------------------------------------------------------------


def test_retries_on_500_then_succeeds():
    attempts = {"count": 0}

    def handler(request):
        attempts["count"] += 1
        if attempts["count"] < 3:
            return httpx.Response(500, text="upstream hiccup")
        return httpx.Response(200, json=PRICING_FIXTURE)

    feed = make_feed(handler)
    assert feed.latest_price("EUR/USD").bid == pytest.approx(1.08694)
    assert attempts["count"] == 3


def test_retries_on_429_and_transport_error():
    attempts = {"count": 0}

    def handler(request):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, text="slow down")
        if attempts["count"] == 2:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=PRICING_FIXTURE)

    feed = make_feed(handler)
    assert feed.latest_price("EUR/USD").ask == pytest.approx(1.08708)
    assert attempts["count"] == 3


def test_no_retry_on_401_surfaces_reason():
    attempts = {"count": 0}

    def handler(request):
        attempts["count"] += 1
        return httpx.Response(
            401, json={"errorMessage": "Insufficient authorization"}
        )

    feed = make_feed(handler)
    with pytest.raises(FeedError, match="401"):
        feed.latest_price("EUR/USD")
    assert attempts["count"] == 1


def test_candle_cache_avoids_repeat_calls_until_ttl():
    requests = []
    now = {"t": 1000.0}
    feed = make_feed(
        fixture_handler(requests),
        cache_ttl_seconds=20.0,
        clock=lambda: now["t"],
    )
    first = feed.recent_candles("EUR/USD", "15M", 5)
    second = feed.recent_candles("EUR/USD", "15M", 5)
    assert len(requests) == 1
    assert first == second and first is not second
    now["t"] += 21.0
    feed.recent_candles("EUR/USD", "15M", 5)
    assert len(requests) == 2


def test_unconfigured_from_env_raises(monkeypatch):
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    with pytest.raises(FeedNotConfiguredError):
        OandaFeed.from_env()
    assert OandaFeed.is_configured() is False


def test_get_price_feed_prefers_oanda_then_generic(monkeypatch):
    feed_module.clear_price_feed_cache()
    monkeypatch.delenv("OANDA_API_KEY", raising=False)
    monkeypatch.delenv("OANDA_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("FEED_API_KEY", raising=False)
    with pytest.raises(FeedNotConfiguredError):
        get_price_feed()
    monkeypatch.setenv("FEED_API_KEY", "generic-fixture")
    assert type(get_price_feed()).__name__ == "RestFeedAdapter"
    monkeypatch.setenv("OANDA_API_KEY", FIXTURE_TOKEN)
    monkeypatch.setenv("OANDA_ACCOUNT_ID", FIXTURE_ACCOUNT)
    chosen = get_price_feed()
    assert isinstance(chosen, OandaFeed)
    # Process-wide instance: the candle cache survives requests.
    assert get_price_feed() is chosen
    feed_module.clear_price_feed_cache()


# ----------------------------------------------------------------------
# /feed/* endpoints + structure priority
# ----------------------------------------------------------------------


def zigzag_candles(count=100):
    candles = []
    price = 1.0800
    for i in range(count):
        open_price = price
        close = round(price + (0.0012 if i % 3 else -0.0008), 5)
        candles.append(
            Candle(
                time=f"2026-12-11T{i // 4:02d}:{(i % 4) * 15:02d}:00Z",
                open=open_price,
                high=round(max(open_price, close) + 0.0004, 5),
                low=round(min(open_price, close) - 0.0004, 5),
                close=close,
                volume=100,
                complete=True,
            )
        )
        price = close
    return candles


class FakeOandaFeed:
    label = "LIVE — OANDA v20 read-only feed (practice)"
    base_url = "https://api-fxpractice.oanda.com"
    account_id = FIXTURE_ACCOUNT

    def __init__(self, *, fail=False):
        self.fail = fail
        self.candle_calls = []

    def latest_price(self, instrument):
        oanda_instrument(instrument)  # raises on unmappable
        from feed import PriceQuote

        return PriceQuote(
            instrument=instrument,
            price=1.08701,
            simulated=False,
            label=self.label,
            bid=1.08694,
            ask=1.08708,
            time="2026-12-11T08:00:00Z",
            source="oanda",
        )

    def recent_candles(self, instrument, timeframe, limit=20):
        self.candle_calls.append((instrument, timeframe, limit))
        oanda_instrument(instrument)
        oanda_granularity(timeframe)
        if self.fail:
            raise FeedError("OANDA feed returned HTTP 503: fixture")
        return zigzag_candles(limit)

    def instruments(self):
        return [{"name": "EUR_USD", "type": "CURRENCY", "display_name": "EUR/USD"}]


@pytest.fixture()
def env(tmp_path):
    runtime = tmp_path / "runtime"
    stores = {
        "strategies": StrategyStore(
            seed_path=tmp_path / "seed.json",
            runtime_path=runtime / "strategies.json",
        ),
        "analyses": AnalysisStore(runtime_path=runtime / "analyses.json"),
        "notifications": NotificationStore(
            runtime_path=runtime / "notifications.json"
        ),
        "journal": JournalStore(runtime_path=runtime / "journal.json"),
        "trade_plans": TradePlanStore(
            runtime_path=runtime / "trade_plans.json"
        ),
        "sessions": MonitoringSessionStore(
            runtime_path=runtime / "sessions.json"
        ),
    }
    provider = MockVisionProvider(BUY)
    main.app.dependency_overrides[main.get_store] = lambda: stores["strategies"]
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: stores["analyses"]
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: stores["notifications"]
    )
    main.app.dependency_overrides[main.get_journal_store] = (
        lambda: stores["journal"]
    )
    main.app.dependency_overrides[main.get_trade_plan_store] = (
        lambda: stores["trade_plans"]
    )
    main.app.dependency_overrides[main.get_monitoring_store] = (
        lambda: stores["sessions"]
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    main.app.dependency_overrides[main.get_oanda_feed_dep] = lambda: None
    with TestClient(main.app) as client:
        yield {"client": client, "provider": provider, **stores}
    main.app.dependency_overrides.clear()


def use_feed(fake):
    main.app.dependency_overrides[main.get_oanda_feed_dep] = lambda: fake


def test_feed_endpoints_503_when_unconfigured(env):
    client = env["client"]
    status = client.get("/feed/status")
    assert status.status_code == 200
    assert status.json()["configured"] is False
    for path in [
        "/feed/price?instrument=EURUSD",
        "/feed/candles?instrument=EURUSD",
        "/feed/instruments",
        "/feed/structure?instrument=EURUSD",
    ]:
        resp = client.get(path)
        assert resp.status_code == 503, (path, resp.text)
        assert "not configured" in resp.json()["detail"]


def test_feed_endpoints_with_configured_feed(env):
    use_feed(FakeOandaFeed())
    client = env["client"]
    status = client.get("/feed/status").json()
    assert status["configured"] is True
    assert status["read_only"] is True
    assert FIXTURE_ACCOUNT not in json.dumps(status)

    price = client.get("/feed/price", params={"instrument": "EURUSD"})
    assert price.status_code == 200, price.text
    assert price.json()["oanda_instrument"] == "EUR_USD"
    assert price.json()["bid"] == pytest.approx(1.08694)

    candles = client.get(
        "/feed/candles",
        params={"instrument": "XAU/USD", "timeframe": "1H", "limit": 10},
    )
    assert candles.status_code == 200, candles.text
    assert candles.json()["granularity"] == "H1"
    assert len(candles.json()["candles"]) == 10

    structure = client.get(
        "/feed/structure", params={"instrument": "EUR/USD", "timeframe": "15M"}
    )
    assert structure.status_code == 200, structure.text
    body = structure.json()
    assert body["source"] == "oanda"
    assert body["candle_count"] == 100
    assert "bias" in body

    instruments = client.get("/feed/instruments")
    assert instruments.json()["instruments"][0]["name"] == "EUR_USD"


def test_feed_endpoints_422_on_unmappable(env):
    use_feed(FakeOandaFeed())
    client = env["client"]
    resp = client.get("/feed/price", params={"instrument": "FOOBAR"})
    assert resp.status_code == 422
    resp = client.get(
        "/feed/candles",
        params={"instrument": "EURUSD", "timeframe": "M2"},
    )
    assert resp.status_code == 422


def post_chart(env, **data):
    return env["client"].post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data=data,
    )


def test_analysis_falls_back_to_oanda_structure(env):
    fake = FakeOandaFeed()
    use_feed(fake)
    resp = post_chart(env)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["structure_source"] == "oanda"
    assert body["structure"]["source"] == "oanda"
    assert body["structure"]["symbol"] == "EUR/USD"
    # Plan timeframes both measured; primary is the first (15M).
    assert set(body["structure"]["timeframe_structures"]) == {"15M", "5M"}
    assert fake.candle_calls == [
        ("EUR/USD", "15M", 100),
        ("EUR/USD", "5M", 100),
    ]
    assert "MEASURED MARKET STRUCTURE" in env["provider"].last_prompt


def test_bridge_candles_win_over_oanda(env):
    fake = FakeOandaFeed()
    use_feed(fake)
    bridge = {
        "symbol": "EURUSD",
        "timeframe": "M15",
        "candles": [
            {
                "time": candle.time,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
            }
            for candle in zigzag_candles(30)
        ],
    }
    resp = post_chart(env, candles_json=json.dumps(bridge))
    assert resp.status_code == 200, resp.text
    assert resp.json()["structure_source"] == "mt5_bridge"
    assert fake.candle_calls == []


def test_oanda_failure_degrades_to_screenshots_only(env):
    use_feed(FakeOandaFeed(fail=True))
    resp = post_chart(env)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["structure"] is None
    assert body["structure_source"] is None
    assert "screenshots only" in body["structure_error"]


def test_no_feed_no_bridge_is_screenshots_only(env):
    resp = post_chart(env)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["structure"] is None
    assert body["structure_source"] is None
    assert body["structure_error"] is None

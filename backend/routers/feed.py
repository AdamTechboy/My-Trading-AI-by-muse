"""Feed router (Phase R2): OANDA read-only feed routes plus the
read-only broker desk (separate router object, original
route-table position; Decision D2 — never places orders).
Moved verbatim from main.py.
"""

from auth import require_auth
from broker import (
    BROKER_NOT_CONFIGURED_MESSAGE,
    BrokerError,
    OandaBroker,
    PaperBroker,
)
from deps import (
    get_broker_store,
    get_oanda_broker_dep,
    get_oanda_feed_dep,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
from feed import (
    FEED_NOT_CONFIGURED_MESSAGE,
    FeedError,
    OandaFeed,
    UnmappableSymbolError,
    UnsupportedTimeframeError,
    oanda_granularity,
    oanda_instrument,
)
from store import BrokerStore
from structure import analyse_structure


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

router = APIRouter()

@router.get("/feed/status", dependencies=[Depends(require_auth)])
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


@router.get("/feed/price", dependencies=[Depends(require_auth)])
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


@router.get("/feed/candles", dependencies=[Depends(require_auth)])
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


@router.get("/feed/instruments", dependencies=[Depends(require_auth)])
def feed_instruments(
    oanda_feed: OandaFeed | None = Depends(get_oanda_feed_dep),
) -> dict:
    """Instruments available to the OANDA account."""
    feed = _feed_or_503(oanda_feed)
    return {"source": "oanda", "instruments": _feed_call(feed.instruments)}


@router.get("/feed/structure", dependencies=[Depends(require_auth)])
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

broker_router = APIRouter()

# ------------------------------------------------------------ broker
# Read-only broker desk (Decision D2, 10 Dec 2026). The app never
# places, modifies or cancels orders: there is no execution gate,
# no order placement, no position closing, no price-tick feed.
# What stays is read-only: broker status, the paper account, the
# OANDA practice account, and open positions (paper + live).


@broker_router.get("/broker/status", dependencies=[Depends(require_auth)])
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


@broker_router.get("/broker/account", dependencies=[Depends(require_auth)])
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


@broker_router.get("/broker/positions", dependencies=[Depends(require_auth)])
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

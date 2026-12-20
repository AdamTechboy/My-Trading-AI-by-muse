"""Backtest router (Phase R2). Moved verbatim from main.py."""

from auth import require_auth
from backtest import run_backtest
from deps import (
    get_backtest_store,
    get_feed_provider_dep,
    get_store,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
from feed import (
    Candle,
    FEED_NOT_CONFIGURED_MESSAGE,
    FeedError,
    PriceFeed,
    SimulatedFeed,
    UnmappableSymbolError,
    UnsupportedTimeframeError,
)
from models import BacktestCreateRequest
from store import (
    BacktestStore,
    StrategyStore,
)


router = APIRouter()

# ------------------------------------------------------------ backtests
# Phase 6: replay a saved plan over historical candles. Deterministic
# (same plan, same candles, same result), no lookahead, fills at the
# next bar's open. Results are descriptive of the tested history
# only — past performance is not a promise — and are stored
# separately from the journal, never counted in live performance.


@router.post("/backtests", status_code=201, dependencies=[Depends(require_auth)])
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


@router.get("/backtests", dependencies=[Depends(require_auth)])
def list_backtests(
    limit: int = Query(default=20, ge=1, le=100),
    backtest_store: BacktestStore = Depends(get_backtest_store),
) -> dict:
    """Past backtest runs, newest first."""
    return {"backtests": backtest_store.list(limit=limit)}


@router.get("/backtests/{run_id}", dependencies=[Depends(require_auth)])
def get_backtest(
    run_id: str,
    backtest_store: BacktestStore = Depends(get_backtest_store),
) -> dict:
    """One backtest run by id."""
    run = backtest_store.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="backtest not found")
    return run

"""Scorecard router (Phase R2). Capture/resolution logic lives in
services/scorecard_service.py. Moved verbatim from main.py.
"""

import scorecard
from auth import require_auth
from deps import (
    get_oanda_feed_dep,
    get_scorecard_store,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)
from feed import OandaFeed
from models import ScorecardResolveRequest
from services.scorecard_service import (
    _attempt_scorecard_resolution_bridge,
    _attempt_scorecard_resolution_oanda,
)
from store import ScorecardStore


router = APIRouter()

# ------------------------------------------------------------ scorecard
# Step 5: measured accuracy of every ENTER call presented, taken
# or not. Loading the scorecard attempts resolution of unresolved
# calls against OANDA closed candles; POST /scorecard/resolve also
# accepts MT5 bridge candles from the browser. Additive endpoints;
# no existing API shape changes. See docs/SCORECARD.md.


@router.get("/scorecard", dependencies=[Depends(require_auth)])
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


@router.post("/scorecard/resolve", dependencies=[Depends(require_auth)])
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

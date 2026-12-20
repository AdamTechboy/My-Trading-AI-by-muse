"""News router (Phase R2): GET /news/events. Moved verbatim
from main.py.
"""

from auth import require_auth
from deps import (
    get_news_service_dep,
    get_store,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
from news_calendar import (
    NewsCalendarService,
    evaluate_for_plan,
)
from store import StrategyStore


router = APIRouter()

@router.get("/news/events", dependencies=[Depends(require_auth)])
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

"""Performance router (Phase R2). Moved verbatim from main.py."""

from auth import require_auth
from deps import get_journal_store
from fastapi import (
    APIRouter,
    Depends,
)
from performance import performance_summary
from store import JournalStore


router = APIRouter()

# ------------------------------------------------------------ performance
# Phase 6: metrics computed only from the trader's own closed live
# journal entries. Nothing is seeded, simulated, or presented as a
# promise.


@router.get("/performance", dependencies=[Depends(require_auth)])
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

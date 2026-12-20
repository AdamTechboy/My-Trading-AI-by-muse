"""Journal router (Phase R2). Moved verbatim from main.py."""

from auth import require_auth
from deps import get_journal_store
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
from store import JournalStore


router = APIRouter()

# ------------------------------------------------------------ journal
# Phase 6: the journal is the one record of every live trade.
# Entries are written by trade-plan closes, monitoring exits and
# voice logs — there is no endpoint to invent a journal entry, so
# the numbers in GET /performance can only come from real, logged
# trades. Backtest trades are never stored here.


@router.get("/journal", dependencies=[Depends(require_auth)])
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


@router.get("/journal/{entry_id}", dependencies=[Depends(require_auth)])
def get_journal_entry(
    entry_id: str,
    journal_store: JournalStore = Depends(get_journal_store),
) -> dict:
    """One journal entry by id."""
    entry = journal_store.get(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="journal entry not found")
    return entry


@router.delete("/journal/{entry_id}", status_code=204, dependencies=[Depends(require_auth)])
def delete_journal_entry(
    entry_id: str,
    journal_store: JournalStore = Depends(get_journal_store),
) -> None:
    """Delete a journal entry. The trade is then gone from
    performance too — the dashboard only ever counts what is
    logged."""
    if not journal_store.delete(entry_id):
        raise HTTPException(status_code=404, detail="journal entry not found")

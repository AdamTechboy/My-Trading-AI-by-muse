"""Health router (Phase R2). Moved verbatim from main.py."""

from auth import auth_configured
from deps import (
    _kill_switch,
    get_safety_store,
)
from fastapi import (
    APIRouter,
    Depends,
)
from hardening import health_report
from store import SafetyStore


router = APIRouter()

# ---------------------------------------------------------------- health

@router.get("/health")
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

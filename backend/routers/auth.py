"""Auth router (Phase R2): login/logout/me. Cookie behaviour is
exactly as Phase R1 left it. Moved verbatim from main.py.
"""

import os
from auth import (
    LoginRequest,
    auth_configured,
    cookie_max_age,
    issue_session_cookie,
    require_auth,
    session_cookie_params,
    verify_password,
)
from deps import get_safety_store
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Response,
)
from store import SafetyStore


router = APIRouter()

# ---------------------------------------------------------------- auth
# Step 1: single-user password login. A signed httpOnly cookie
# (30 days) gates every API route except /health and these /auth/*
# endpoints. The password and the cookie signing secret are server
# environment variables only (APP_PASSWORD / APP_PASSWORD_HASH and
# APP_COOKIE_SECRET) — never in the repo, never in the client.
# Phase R1: through the /api proxy the cookie is first-party on
# the frontend origin (Path=/, SameSite=Lax, Secure in prod); the
# frontend still guards itself client-side via GET /api/auth/me
# (see frontend/app/page.tsx).
# Login is 503 when the server is not configured, so a missing
# password can never be "logged in" around.

@router.post("/auth/login")
def login(
    req: LoginRequest,
    response: Response,
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Log in with the server password and receive the session cookie.

    The password is verified and discarded — it is never logged and
    never appears in the response. A wrong password is a 401 with no
    cookie; an unconfigured server is a 503.
    """
    if not auth_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Authentication is not configured on this server "
                "(APP_PASSWORD and APP_COOKIE_SECRET must be set)."
            ),
        )
    # Login lockout (Step 6): 5 failures -> 15 minutes, persisted
    # so a restart does not reset it. Single-user, so the lock is
    # global; the message reveals nothing about the password.
    import time as _time

    max_failures = int(os.environ.get("LOGIN_MAX_FAILED_ATTEMPTS", "5"))
    lockout_minutes = float(os.environ.get("LOGIN_LOCKOUT_MINUTES", "15"))
    lock = safety_store.login_lockout()
    locked_until = lock.get("locked_until")
    if locked_until and _time.time() < float(locked_until):
        retry = int(float(locked_until) - _time.time()) + 1
        raise HTTPException(
            status_code=429,
            detail=(
                "Too many failed login attempts — login is locked. "
                f"Retry in {retry} seconds."
            ),
            headers={"Retry-After": str(retry)},
        )
    if not verify_password(req.password):
        safety_store.record_login_failure(
            max_failures=max_failures,
            lockout_seconds=lockout_minutes * 60,
            now_epoch=_time.time(),
        )
        raise HTTPException(status_code=401, detail="Wrong password.")
    safety_store.clear_login_failures()
    params = session_cookie_params()
    response.set_cookie(
        key="trading_ai_session",
        value=issue_session_cookie(),
        max_age=cookie_max_age(),
        path="/",
        httponly=True,
        secure=params["secure"],
        samesite=params["samesite"],
    )
    return {"authenticated": True}


@router.post("/auth/logout")
def logout(response: Response) -> dict:
    """Clear the session cookie. Deliberately ungated: a stale or
    invalid cookie must always be clearable."""
    params = session_cookie_params()
    response.delete_cookie(
        key="trading_ai_session",
        path="/",
        httponly=True,
        secure=params["secure"],
        samesite=params["samesite"],
    )
    return {"authenticated": False}


@router.get("/auth/me", dependencies=[Depends(require_auth)])
def auth_me() -> dict:
    """Ask "am I logged in?" — 200 with a valid session cookie, 401
    without one. The frontend shell calls this on mount."""
    return {"authenticated": True}

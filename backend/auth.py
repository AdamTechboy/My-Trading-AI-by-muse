"""Single-user password authentication (Step 1).

The product is a private, single-user trading co-pilot. There are no
accounts and no multi-user model: one password, set by the operator
as a server environment variable, gates every page and every API
route (except ``GET /health`` and the ``/auth/*`` endpoints
themselves).

How it works
------------
* The password is verified against ``APP_PASSWORD_HASH`` (preferred:
  the SHA-256 hex of the password) or ``APP_PASSWORD`` (the password
  itself), whichever is configured. The comparison is constant-time
  (``hmac.compare_digest``). The password value is never logged,
  never returned in a response, and never stored in the repo.
* A successful login issues a signed, httpOnly cookie
  (``trading_ai_session``, 30 days by default). The cookie is signed
  with ``itsdangerous.URLSafeTimedSerializer`` using a separate
  server secret, ``APP_COOKIE_SECRET``. The signature covers the
  payload and an embedded timestamp, so tampering and expiry are both
  detected server-side. No token or secret is ever stored in the
  browser beyond this opaque cookie.
* ``require_auth`` is a FastAPI dependency applied to every protected
  route. It reads the cookie, verifies the signature and expiry, and
  raises 401 when the cookie is missing, tampered, or expired. When
  the server is not configured (no password or no cookie secret) the
  gate fails closed: every protected route is 401 and ``/auth/login``
  is 503.

Cookie attributes
-----------------
* ``HttpOnly`` always; ``Secure`` and ``SameSite`` come from the
  environment so local development and production can differ.
  Since Phase R1 the browser calls ``/api/*`` on the frontend's
  own origin and Next.js rewrites proxy to this backend, so the
  cookie is FIRST-PARTY in production too: ``COOKIE_SECURE=true``
  + ``COOKIE_SAMESITE=Lax`` (Lax, not Strict: Strict gains little
  here — no state-changing GETs, JSON content-type blocks simple
  cross-site form posts — and risks login loops in embedded
  browsers/PWA launches). Local defaults stay ``Secure=false`` +
  ``Lax`` over plain HTTP. ``SameSite=None`` remains supported
  only for direct-API mode (browser calling this backend
  cross-origin, e.g. local dev with NEXT_PUBLIC_API_URL set);
  browsers reject ``None`` without ``Secure``, so the code forces
  ``Secure`` on in that case.
* ``COOKIE_MAX_AGE_SECONDS`` overrides the 30-day session length
  (operator knob; also used by the expiry test).

Why there is no middleware or token in the frontend
---------------------------------------------------
Before Phase R1 the cookie was set on the backend's origin
(Render), invisible to the frontend origin (Vercel). Since R1
the /api proxy makes it first-party on the frontend origin, so
middleware COULD check it — but the guard deliberately stays
client-side (app shell calls ``GET /api/auth/me`` on mount,
``lib/api.ts`` redirects to ``/login`` on any 401): one guard
shape that also works in direct-API local dev, and no behaviour
change bundled into R1. See ``frontend/app/page.tsx``.
"""

import hashlib
import hmac
import os

from fastapi import Request, HTTPException
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel

COOKIE_NAME = "trading_ai_session"
_COOKIE_SALT = "trading-ai-session"
DEFAULT_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 days


class LoginRequest(BaseModel):
    """POST /auth/login body. The password is checked and discarded."""

    password: str


def _cookie_secret() -> str | None:
    secret = os.environ.get("APP_COOKIE_SECRET", "").strip()
    return secret or None


def _password_hash() -> str | None:
    value = os.environ.get("APP_PASSWORD_HASH", "").strip().lower()
    return value or None


def _password_plain() -> str | None:
    value = os.environ.get("APP_PASSWORD", "")
    return value or None


def auth_configured() -> bool:
    """True when a password and a cookie secret are both configured.

    Read at call time (not import time) so tests and operators can
    set the environment before the server starts handling requests.
    """
    return (
        _password_hash() is not None or _password_plain() is not None
    ) and _cookie_secret() is not None


def verify_password(candidate: str) -> bool:
    """Constant-time password check against the configured secret.

    ``APP_PASSWORD_HASH`` (SHA-256 hex) wins when set; otherwise the
    candidate is compared directly against ``APP_PASSWORD``. Returns
    False when nothing is configured — login must never succeed
    without a configured password.
    """
    expected_hash = _password_hash()
    if expected_hash is not None:
        candidate_hash = hashlib.sha256(
            candidate.encode("utf-8")
        ).hexdigest()
        return hmac.compare_digest(candidate_hash, expected_hash)
    expected = _password_plain()
    if expected is None:
        return False
    return hmac.compare_digest(candidate, expected)


def cookie_max_age() -> int:
    """Session length in seconds (default 30 days)."""
    raw = os.environ.get("COOKIE_MAX_AGE_SECONDS", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            return DEFAULT_MAX_AGE_SECONDS
        if value > 0:
            return value
    return DEFAULT_MAX_AGE_SECONDS


def session_cookie_params() -> dict:
    """Secure / SameSite attributes for the session cookie.

    Defaults suit local development (plain HTTP, Lax). Production
    (Phase R1 /api proxy, first-party cookie) sets
    COOKIE_SECURE=true + COOKIE_SAMESITE=Lax. SameSite=None is
    only for direct-API cross-origin mode; without Secure it is
    rejected by browsers, so it forces Secure on.
    """
    secure = os.environ.get("COOKIE_SECURE", "").strip().lower() == "true"
    samesite = os.environ.get("COOKIE_SAMESITE", "Lax").strip().lower()
    if samesite not in ("lax", "strict", "none"):
        samesite = "lax"
    if samesite == "none":
        secure = True
    return {"secure": secure, "samesite": samesite}


def _serializer() -> URLSafeTimedSerializer | None:
    secret = _cookie_secret()
    if secret is None:
        return None
    return URLSafeTimedSerializer(secret, salt=_COOKIE_SALT)


def issue_session_cookie() -> str:
    """Sign a fresh session cookie value. Raises when unconfigured."""
    serializer = _serializer()
    if serializer is None:
        raise RuntimeError("APP_COOKIE_SECRET is not configured")
    return serializer.dumps({"v": 1, "u": "owner"})


def verify_session_cookie(value: str, max_age: int | None = None) -> bool:
    """True when the cookie value is a genuine, unexpired session.

    A missing cookie secret, a bad signature, an expired timestamp,
    or a payload that is not ours all verify as False — the gate
    fails closed.
    """
    serializer = _serializer()
    if serializer is None:
        return False
    try:
        data = serializer.loads(
            value,
            max_age=cookie_max_age() if max_age is None else max_age,
        )
    except (BadSignature, SignatureExpired):
        return False
    return isinstance(data, dict) and data.get("v") == 1


def require_auth(request: Request) -> bool:
    """FastAPI dependency: the signed session cookie must verify.

    Applied (via ``dependencies=[Depends(require_auth)]``) to every
    protected route. Raises 401 when the cookie is missing, tampered
    with, expired, or the server has no cookie secret configured.
    """
    value = request.cookies.get(COOKIE_NAME)
    if value is None or not verify_session_cookie(value):
        raise HTTPException(
            status_code=401,
            detail="Not authenticated — please log in.",
        )
    return True

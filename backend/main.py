"""Trading AI backend — FastAPI app assembly (Phase R2).

This module is wiring only: app creation, CORS + docs-gate middleware,
lifespan, and router inclusion. Route handlers live in ``routers/`` by
domain (auth, safety, plans, analysis, sessions, feed, news, journal,
performance, scorecard, backtest, voice, selftest, health); domain
logic that must be callable without HTTP lives in ``services/``
(analysis, scorecard, session, voice); shared dependencies and the
process-wide store singletons live in ``deps.py``. CRUD routers call
their store (repository layer in ``store.py``) directly — a service
wrapper there would be pass-through theatre; services exist only
where real orchestration separates HTTP from domain logic.

Phase R2 is a pure split of the former 4,711-line main.py: same
routes in the same order, same responses, no behaviour change.
Routers are included below in the original route-table order; where
one domain file holds two router objects (plans, analysis/sessions/
feed), each is included at its original position.

Broker desk (Decision D2, 10 Dec 2026): read-only about brokers —
never places, modifies or cancels orders. Storage is Postgres via
``DATABASE_URL`` in production (refuses to start without it, see
``db.py``); risk numbers come only from ``risk_engine.py``.
"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from auth import require_auth  # re-exported: tests override main.require_auth
from db import database_url, default_repository, ensure_storage_configured
from deps import (  # re-exported: tests key dependency_overrides on main.get_*
    get_ai_usage_store,
    get_analysis_store,
    get_backtest_store,
    get_broker_store,
    get_feed_provider_dep,
    get_journal_store,
    get_monitoring_store,
    get_news_service_dep,
    get_notification_store,
    get_oanda_feed_dep,
    get_safety_store,
    get_scorecard_store,
    get_second_vision_provider_dep,
    get_store,
    get_trade_plan_store,
    get_vision_provider_dep,
    get_vision_provider_or_error_dep,
    get_voice_provider_dep,
    get_voice_store,
)
from hardening import DOCS_PATHS, docs_enabled
from session_worker import start_worker, stop_worker
from routers import (
    analysis,
    auth,
    backtest,
    feed,
    health,
    journal,
    news,
    performance,
    plans,
    safety,
    scorecard,
    selftest,
    sessions,
    voice,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup gate for storage (Postgres step).

    In production mode without ``DATABASE_URL`` the app refuses
    to start — ``ensure_storage_configured`` raises a RuntimeError
    naming the missing variable, so a misconfigured deploy fails
    loudly instead of serving requests with nowhere to persist
    them. With ``DATABASE_URL`` set, building the default
    repository runs the pending migrations first (see ``db.py``).
    In dev/test with no URL this is a no-op (in-memory fake).
    """
    ensure_storage_configured()
    if database_url() is not None:
        default_repository()
    # Phase R3: server-side session worker (asyncio task). Sessions
    # advance tab-closed; worker errors never crash the API, and
    # shutdown is graceful. SESSION_WORKER_ENABLED=false disables.
    await start_worker(app)
    try:
        yield
    finally:
        await stop_worker(app)


app = FastAPI(
    title="Trading AI API",
    description=(
        "Personal AI trading assistant. Analyses charts against the "
        "trader's own saved plan. Not financial advice."
    ),
    version="0.8.0",
    lifespan=lifespan,
)

# CORS: since Phase R1 the deployed browser path is same-origin
# (/api/* on the Vercel domain, proxied by Next.js rewrites), so
# CORS is NOT needed for production login/API calls. It stays for
# direct-API mode (local dev browser -> localhost:8000, or
# NEXT_PUBLIC_API_URL set). Restrict via CORS_ORIGINS
# (comma-separated); keep the Vercel origin listed only if direct
# mode is ever used against production.
_cors_origins = [
    o.strip()
    for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _docs_gate(request: Request, call_next):
    """Step 6: API docs blocked in production (404, not a hint).

    ``API_DOCS_ENABLED=true|false`` overrides; unset = dev on,
    production off. Checked per request so the env flag is the
    documented switch, not a rebuild.
    """
    if request.url.path in DOCS_PATHS and not docs_enabled():
        return Response(status_code=404)
    return await call_next(request)

# Router wiring — original route-table order (Phase R2 proof: the
# method+path+name inventory is identical before and after the split).
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(safety.router)
app.include_router(plans.strategies_router)
app.include_router(analysis.router)
app.include_router(selftest.router)
app.include_router(plans.trade_plans_router)
app.include_router(sessions.router)
app.include_router(voice.router)
app.include_router(sessions.notifications_router)
app.include_router(journal.router)
app.include_router(performance.router)
app.include_router(scorecard.router)
app.include_router(analysis.structure_router)
app.include_router(backtest.router)
app.include_router(news.router)
app.include_router(feed.router)
app.include_router(feed.broker_router)

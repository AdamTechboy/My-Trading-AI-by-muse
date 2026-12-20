"""Self-test router (Phase R2): POST /analysis/self-test.
Moved verbatim from main.py.
"""

from ai_usage import AiCostCapError
from auth import require_auth
from deps import (
    _kill_switch,
    get_ai_usage_store,
    get_safety_store,
    get_vision_provider_or_error_dep,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)
from fastapi.concurrency import run_in_threadpool
from hardening import self_test_rate_limit
from selftest import run_self_test
from store import (
    AiUsageStore,
    SafetyStore,
)
from vision import (
    NOT_CONFIGURED_MESSAGE,
    VisionParseError,
    VisionProviderError,
)


router = APIRouter()

@router.post(
    "/analysis/self-test",
    dependencies=[Depends(require_auth), Depends(self_test_rate_limit)],
)
async def analysis_self_test(
    provider_dep: tuple = Depends(get_vision_provider_or_error_dep),
    ai_usage_store: AiUsageStore = Depends(get_ai_usage_store),
    safety_store: SafetyStore = Depends(get_safety_store),
) -> dict:
    """Provider self-test (Step 7): one real call, synthetic chart.

    Proves the pipeline end to end (env key+model, image, structured
    output, spend tracking). The verdict is on a SYNTHETIC chart —
    pipeline proof only, never a signal; nothing is journalled,
    scorecard-captured or turned into a plan. Primary provider only
    (a second opinion on a synthetic chart would double the cost).
    ``AI_DAILY_COST_CAP`` is checked before the call and the call is
    recorded in today's spend (role="self-test"), like a real call.
    The kill switch does NOT block it — it blocks new-entry
    instructions, and this verdict never becomes one; its state is
    reported in the response instead. Rate limit is stricter than
    analysis (3/min default) because each run spends real credit.

    503 = unconfigured (names the exact missing env var, no call
    made); 429 = daily cost cap (no call made); 502 = provider
    error or unreadable structured verdict (call attempted and
    recorded). CLI equivalent: ``backend/scripts/selftest.py``.
    """
    provider, config_error = provider_dep
    if provider is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Self-test cannot run — vision provider is not "
                f"configured: {config_error or NOT_CONFIGURED_MESSAGE} "
                "No AI call was made."
            ),
        )
    try:
        result = await run_in_threadpool(
            run_self_test, provider, ai_usage_store
        )
    except AiCostCapError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except VisionParseError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "Self-test: the model answered but the structured "
                f"verdict was unreadable: {exc} The call was "
                "recorded in today's spend counter."
            ),
        ) from exc
    except VisionProviderError as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Self-test: provider call failed: {exc} The "
                "attempt was recorded in today's spend counter."
            ),
        ) from exc
    result["kill_switch"] = _kill_switch(safety_store)
    return result

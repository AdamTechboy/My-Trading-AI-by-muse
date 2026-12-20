"""CLI provider self-test (Step 7) — run from the Render shell or locally.

One analysis call on the bundled SYNTHETIC sample chart through the
real configured primary provider, printing verdict / latency / cost
estimate. Proves the pipeline (key + model env, image, structured
output, spend tracking); the verdict is NOT a live signal.

Usage (env vars already set on Render; locally export them first —
the backend does not auto-load .env):

    cd backend
    python scripts/selftest.py

Exit codes:
    0  success — provider answered, structured verdict parsed
    2  unconfigured — a required env var is missing (named, never
       its value); no call was made
    3  blocked by AI_DAILY_COST_CAP — no call was made
    4  provider error — the call was attempted and failed
    5  unreadable verdict — the model answered but the structured
       output did not match the schema

The model name (from env) IS printed: this runs in the owner's own
terminal, the model name is not a secret, and knowing which model
answered is the point of the test. Keys are never printed. The call
is recorded in the daily spend counter (role="self-test") and counts
against AI_DAILY_COST_CAP, exactly like the in-app Self-test button.
Only the primary provider is called (see backend/selftest.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running as ``python scripts/selftest.py`` from backend/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_usage import AiCostCapError  # noqa: E402
from db import database_url, is_production  # noqa: E402
from selftest import SYNTHETIC_WARNING, run_self_test  # noqa: E402
from store import AiUsageStore  # noqa: E402
from vision import (  # noqa: E402
    VisionNotConfiguredError,
    VisionParseError,
    VisionProviderError,
    get_vision_provider,
)

EXIT_OK = 0
EXIT_UNCONFIGURED = 2
EXIT_COST_CAP = 3
EXIT_PROVIDER_ERROR = 4
EXIT_UNREADABLE = 5


def main(argv: list[str] | None = None) -> int:
    print("Trading AI provider self-test")
    print(SYNTHETIC_WARNING)

    # In production the spend counter must live in Postgres, or the
    # cap check would read a counter the app never sees. Refuse
    # honestly instead of running untracked.
    if is_production() and not database_url():
        print(
            "UNCONFIGURED: DATABASE_URL is not set. In production "
            "the self-test records spend in Postgres (same counter "
            "as the app); set DATABASE_URL first. No call was made."
        )
        return EXIT_UNCONFIGURED

    try:
        provider = get_vision_provider()
    except VisionNotConfiguredError as exc:
        # Message names the exact missing env var, never a value.
        print(f"UNCONFIGURED: {exc}")
        print("No call was made.")
        return EXIT_UNCONFIGURED

    print(
        f"Provider: {provider.provider_name}  "
        f"Model (from env): {provider.model}"
    )
    print("Running one analysis on the synthetic sample chart…")

    try:
        result = run_self_test(provider, AiUsageStore())
    except AiCostCapError as exc:
        print(f"BLOCKED: {exc}")
        return EXIT_COST_CAP
    except VisionParseError as exc:
        print(
            "UNREADABLE VERDICT: the model answered but the "
            f"structured output did not parse: {exc}"
        )
        print("The call was recorded in today's spend counter.")
        return EXIT_UNREADABLE
    except VisionProviderError as exc:
        print(f"PROVIDER ERROR: {exc}")
        print("The attempt was recorded in today's spend counter.")
        return EXIT_PROVIDER_ERROR

    print(f"Verdict (synthetic chart): {result['verdict']} "
          f"({result['direction']}, confidence "
          f"{result['confidence']})")
    print(f"Spoken instruction: {result['spoken_instruction']}")
    print(f"Latency: {result['latency_ms']} ms")
    print(
        f"Tokens: input {result['input_tokens']}, "
        f"output {result['output_tokens']}"
    )
    print(
        f"Estimated cost: ${result['estimated_cost_usd']:.6f} "
        f"({result['estimate_note']})"
    )
    today = result["ai_usage_today"]
    print(
        f"Today's tracked spend: ${today['estimated_cost_usd']:.4f} "
        f"over {today['calls']} call(s)"
        + (
            f", cap ${today['daily_cap_usd']:.4f}"
            if today["daily_cap_usd"] is not None
            else ", no AI_DAILY_COST_CAP set"
        )
    )
    print(result["second_provider"])
    print("Pipeline OK. " + SYNTHETIC_WARNING)
    return EXIT_OK


if __name__ == "__main__":
    # Never echo env values; argv is ignored (no flags by design).
    sys.exit(main(sys.argv[1:]))

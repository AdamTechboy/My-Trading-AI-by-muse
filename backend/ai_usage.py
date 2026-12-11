"""AI spend tracking + hard daily cost cap (Step 4).

Every vision call is tracked: provider, env-configured model,
input/output tokens (from the provider's own usage block),
latency, and a cost **estimate**. The estimate uses per-1K-token
prices from the environment when set —

* ``OPENAI_INPUT_PRICE_PER_1K_USD`` / ``OPENAI_OUTPUT_PRICE_PER_1K_USD``
* ``ANTHROPIC_INPUT_PRICE_PER_1K_USD`` /
  ``ANTHROPIC_OUTPUT_PRICE_PER_1K_USD``

— falling back to the clearly-labelled estimate table below.
Either way the figure is an estimate for the cap and the counter,
never presented as the exact provider bill (the provider's own
billing page is the bill).

``AI_DAILY_COST_CAP`` (USD, optional) is a hard cap: before each
call the estimated cost of that call is added to today's tracked
spend, and a call that would exceed the cap is refused with a
clear message — it is never made. Unset means no cap (spend is
still tracked). The counter persists through the Postgres store
layer (``store.AiUsageStore``, ``app_meta``), so a backend restart
does not reset today's spend.
"""

from __future__ import annotations

import os

#: Fallback per-1K-token prices (USD) used ONLY when the env
#: prices above are unset. These are rough order-of-magnitude
#: estimates so the cap still bites; set the env prices to your
#: provider's published per-token prices for a tighter estimate.
ESTIMATE_PRICES_PER_1K_USD = {
    "openai": {"input": 0.005, "output": 0.015},
    "anthropic": {"input": 0.003, "output": 0.015},
}

ESTIMATE_NOTE = (
    "Estimated cost only (per-token prices from env, or the "
    "labelled estimate table in backend/ai_usage.py) — not the "
    "provider's exact bill."
)

# Pre-call token estimate, used only for the cap check before a
# call is made: prompt characters / 4, plus a fixed allowance per
# chart image, plus a fixed output allowance. Deliberately
# conservative (over-estimates) so the cap stops calls early
# rather than late; the tracked spend after the call uses the
# provider's reported token counts.
_ESTIMATED_IMAGE_TOKENS = 1500
_ESTIMATED_OUTPUT_TOKENS = 1000


class AiCostCapError(Exception):
    """Today's estimated AI spend would exceed AI_DAILY_COST_CAP."""


def daily_cap_from_env() -> float | None:
    """AI_DAILY_COST_CAP in USD, or None when unset/invalid/<=0."""
    raw = os.environ.get("AI_DAILY_COST_CAP", "").strip()
    if not raw:
        return None
    try:
        cap = float(raw)
    except ValueError:
        return None
    return cap if cap > 0 else None


def prices_per_1k(provider_name: str) -> tuple[float, float, str]:
    """(input, output, source) USD per 1K tokens for one provider.

    Env prices win (source ``"env"``); otherwise the labelled
    estimate table (source ``"estimate_table"``); unknown
    providers (tests' mock) price at the higher table row so the
    cap still bites.
    """
    prefix = (provider_name or "").strip().upper()
    env_in = _env_price(f"{prefix}_INPUT_PRICE_PER_1K_USD")
    env_out = _env_price(f"{prefix}_OUTPUT_PRICE_PER_1K_USD")
    if env_in is not None and env_out is not None:
        return env_in, env_out, "env"
    table = ESTIMATE_PRICES_PER_1K_USD.get(
        (provider_name or "").strip().lower()
    )
    if table is None:
        table = max(
            ESTIMATE_PRICES_PER_1K_USD.values(),
            key=lambda row: row["input"] + row["output"],
        )
    return table["input"], table["output"], "estimate_table"


def _env_price(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def estimate_cost_usd(
    provider_name: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> float:
    """Estimated USD cost of one call from its token counts.

    Missing token counts (provider reported none) estimate as 0
    for that side — the tracked figure is then a floor, which the
    estimate note already says.
    """
    price_in, price_out, _source = prices_per_1k(provider_name)
    cost = (input_tokens or 0) / 1000.0 * price_in
    cost += (output_tokens or 0) / 1000.0 * price_out
    return round(cost, 6)


def estimated_call_cost_usd(
    provider_name: str, *, prompt: str, image_count: int
) -> float:
    """Conservative pre-call cost estimate for the cap check."""
    est_input = len(prompt) // 4 + _ESTIMATED_IMAGE_TOKENS * max(
        1, image_count
    )
    return estimate_cost_usd(
        provider_name, est_input, _ESTIMATED_OUTPUT_TOKENS
    )


def check_daily_cap(
    *,
    spent_today_usd: float,
    estimated_call_usd: float,
    cap_usd: float | None,
) -> None:
    """Refuse a call that would exceed the hard daily cap.

    Checked BEFORE the call is made. Raises :class:`AiCostCapError`
    with a clear, named message; returns None when there is no cap
    or the call fits under it.
    """
    if cap_usd is None:
        return
    if spent_today_usd + estimated_call_usd > cap_usd:
        raise AiCostCapError(
            "WAIT — daily AI cost cap reached: estimated spend "
            f"today ${spent_today_usd:.4f} + estimated next call "
            f"${estimated_call_usd:.4f} would exceed "
            f"AI_DAILY_COST_CAP ${cap_usd:.4f}. No AI call was "
            "made. Raise AI_DAILY_COST_CAP on the backend or wait "
            "for tomorrow (UTC). Costs are estimates, not the "
            "provider's exact bill."
        )

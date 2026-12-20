# Multi-model second opinion (Step 4)

Two vision providers can read the chart: a **primary** that reads
every chart, and an optional **second** that must confirm a
proposed entry before it stands. One model proposing ENTER is no
longer enough when a second provider is configured — both must
agree, or the answer is WAIT.

## Providers

Adapters live in `backend/vision.py` behind the existing
`VisionProvider` protocol:

- `OpenAIProvider` — OpenAI-compatible chat completions (the
  original behaviour; `OpenAICompatibleVisionProvider` alias kept).
- `AnthropicProvider` — Anthropic's native Messages API: base64
  image blocks + forced tool use (`tool_choice` naming the
  `trading_analysis` tool).

Configuration is environment-only. **Model names come from env
vars only — never hard-coded in code, tests or fixtures** (tests
use the fake value `test-model`).

| Variable | Meaning |
| --- | --- |
| `ANALYSIS_PRIMARY_PROVIDER` | `openai` (default) or `anthropic`. Put the **strongest vision model available to you** in the primary slot: it reads every chart. |
| `ANALYSIS_SECOND_PROVIDER` | Optional, same values. Unset = single-model mode. |
| `OPENAI_API_KEY` + `OPENAI_VISION_MODEL` | Both required when OpenAI is primary or second. `OPENAI_BASE_URL` optional. |
| `ANTHROPIC_API_KEY` + `ANTHROPIC_MODEL` | Both required when Anthropic is primary or second. `ANTHROPIC_BASE_URL`, `ANTHROPIC_MAX_TOKENS` optional. |

A configured provider missing its key or model env var fails
clearly: the primary is HTTP 503 naming the missing variable; a
configured-but-broken second provider downgrades ENTER/GET_READY
to WAIT naming it. There is never a hard-coded fallback model and
never a fabricated reading.

## Ensemble rules

- The second model gets the **same images and prompt** as the
  primary, and is called **only** when the guarded primary status
  is `ENTER_BUY` / `ENTER_SELL` / `GET_READY`. WAIT, NO_SETUP and
  management statuses never trigger (or pay for) a second call.
- Deterministic guards, the risk-engine veto and the news guard
  run first and override both models. The ensemble only ever
  downgrades: agreement can never upgrade a guard-blocked WAIT
  to ENTER.
- ENTER stands only when both models agree on direction **and**
  entry / stop / target are each within tolerance:
  **0.25 × ATR(14)**. The ATR is measured deterministically from
  candles by the structure engine (`structure.compute_atr`,
  exposed as `atr_14`) — MT5 bridge candles first, then
  server-fetched OANDA candles. It is never AI-invented.
  When no candles were available (screenshots only), the
  documented deterministic fallback tolerance is
  0.25 × the primary proposal's risk distance `|entry − stop|`
  (`tolerance_basis: "risk_distance_fallback"` in the response).
- GET_READY is confirmed when the second model also says
  GET_READY (or proposes an entry — GET_READY still stands, the
  ensemble never upgrades).
- Disagreement, a missing level, the second model saying
  WAIT/NO_SETUP, the second model being down, or the daily cost
  cap blocking the second call all downgrade to **WAIT —
  "models disagree"** with the reason named. Both readings are
  stored with the analysis record (`ensemble.primary_reading` /
  `ensemble.second_reading`, Postgres store layer).

The response gains additive fields: `ensemble`, `ai_calls`,
`ai_usage_today`. Existing fields are unchanged.

## Spend tracking + hard daily cap

Every call is tracked: provider, env-configured model,
input/output tokens (from the provider's usage block), latency,
and a cost **estimate**. Per-1K-token prices come from env
(`OPENAI_INPUT_PRICE_PER_1K_USD`, `OPENAI_OUTPUT_PRICE_PER_1K_USD`,
`ANTHROPIC_INPUT_PRICE_PER_1K_USD`,
`ANTHROPIC_OUTPUT_PRICE_PER_1K_USD`) or, when unset, the
clearly-labelled estimate table in `backend/ai_usage.py`. The
figure is an estimate for the cap and counter — **never the
provider's exact bill**.

`AI_DAILY_COST_CAP` (USD, optional) is a hard cap, checked
**before** each call: if today's tracked estimated spend plus the
estimated cost of the next call would exceed the cap, the call is
not made. A blocked primary call is HTTP 503 with a clear
message; a blocked second call downgrades to WAIT. The daily
counter persists in Postgres (`app_meta` via
`store.AiUsageStore`), so a backend restart does not reset it.
`GET /ai-usage/today` returns the counter; the cockpit/settings spend display
shows it ("AI spend today" panel).

## Honesty / Not done

Production reality (20 Dec 2026): Anthropic is not set on Render,
so the second opinion is mock-tested only; the OpenAI primary is
configured but its credits are exhausted (self-test HTTP 429
`credit_balance_exhausted`), and `AI_DAILY_COST_CAP` is not yet
set — set it before the next analysis run once credits are added.
Without an Anthropic key + model in the backend env, the second
opinion stays mock-tested only. To enable it live, set on Render:
`ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`,
`ANALYSIS_PRIMARY_PROVIDER`, `ANALYSIS_SECOND_PROVIDER`,
`OPENAI_VISION_MODEL` (now required — no default), and
`AI_DAILY_COST_CAP`. No API key belongs in the repo, the client,
or chat.

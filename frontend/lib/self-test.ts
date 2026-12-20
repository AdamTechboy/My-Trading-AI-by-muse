// Provider self-test display helpers (Step 7).
//
// The backend runs ONE real analysis call on a synthetic sample
// chart. The verdict proves the pipeline, never trading quality —
// every label built here carries that warning, so the result can
// never be mistaken for a live signal. Pure functions, tested in
// self-test.test.ts.

export interface SelfTestResult {
  ok: boolean;
  synthetic: boolean;
  warning: string;
  verdict: string;
  direction: string;
  symbol: string;
  timeframe: string;
  spoken_instruction: string;
  confidence: number;
  provider: string;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  latency_ms: number | null;
  estimated_cost_usd: number;
  estimate_note: string;
  second_provider: string;
  ai_usage_today: {
    calls: number;
    estimated_cost_usd: number;
    daily_cap_usd: number | null;
  };
  kill_switch?: { kill_switch: boolean };
}

/** Headline for a finished self-test — warning first, always. */
export function selfTestHeadline(result: SelfTestResult): string {
  return (
    `Pipeline OK — model returned ${result.verdict} on the ` +
    `synthetic sample chart. Not a live signal; do not trade on it.`
  );
}

/** Detail lines: provider, latency, tokens, cost estimate. */
export function selfTestDetailLines(result: SelfTestResult): string[] {
  const lines = [
    `Provider: ${result.provider}` +
      (result.model ? ` · model ${result.model} (from env)` : ""),
    result.latency_ms !== null
      ? `Latency: ${result.latency_ms} ms`
      : "Latency: not reported",
    `Tokens: ${result.input_tokens ?? "—"} in / ` +
      `${result.output_tokens ?? "—"} out`,
    `Estimated cost: $${result.estimated_cost_usd.toFixed(6)} ` +
      `(estimate only — not the provider's exact bill)`,
    `Today's tracked spend: ` +
      `$${result.ai_usage_today.estimated_cost_usd.toFixed(4)} ` +
      `across ${result.ai_usage_today.calls} call(s)` +
      (result.ai_usage_today.daily_cap_usd !== null
        ? `, daily cap $${result.ai_usage_today.daily_cap_usd.toFixed(4)}`
        : ", no AI_DAILY_COST_CAP set"),
    `Second provider: ${result.second_provider}`,
  ];
  if (result.kill_switch?.kill_switch) {
    lines.push(
      "Kill switch is ON — new entries are stopped. The self-test " +
        "still ran because its verdict never becomes an instruction."
    );
  }
  return lines;
}

/** Plain-language label for a failed self-test, by HTTP status. */
export function selfTestErrorLabel(
  status: number | null,
  detail: string
): string {
  if (status === 503) {
    return `Not configured — ${detail}`;
  }
  if (status === 429) {
    return `Blocked — ${detail}`;
  }
  if (status === 502) {
    return `Provider problem — ${detail}`;
  }
  return detail;
}

// AI spend counter display helpers (Step 4).
//
// The backend tracks every vision call (tokens, latency, cost
// ESTIMATE) and enforces AI_DAILY_COST_CAP before each call.
// These helpers only format what the backend returns — the figure
// is an estimate, never the provider's exact bill, and the label
// says so. Pure functions — tested in ai-usage.test.ts.

export interface AiUsageToday {
  date: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  daily_cap_usd: number | null;
  remaining_usd: number | null;
  estimate_note: string;
}

export function formatUsd(value: number): string {
  return `$${value.toFixed(4)}`;
}

/** One-line counter label for the Monitoring tab. */
export function aiUsageLabel(usage: AiUsageToday): string {
  const base =
    `AI spend today (${usage.date} UTC): ` +
    `${formatUsd(usage.estimated_cost_usd)} estimated across ` +
    `${usage.calls} call${usage.calls === 1 ? "" : "s"} ` +
    `(${usage.input_tokens} in / ${usage.output_tokens} out tokens)`;
  if (usage.daily_cap_usd === null) {
    return `${base}. No daily cap set (AI_DAILY_COST_CAP). Estimate only — not the provider's exact bill.`;
  }
  const remaining =
    usage.remaining_usd !== null
      ? `, ${formatUsd(Math.max(0, usage.remaining_usd))} remaining`
      : "";
  const capped =
    usage.remaining_usd !== null && usage.remaining_usd <= 0
      ? " Cap reached — further AI calls are refused until tomorrow (UTC)."
      : "";
  return `${base}. Daily cap ${formatUsd(usage.daily_cap_usd)}${remaining}.${capped} Estimate only — not the provider's exact bill.`;
}

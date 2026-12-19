// Scorecard display helpers (Step 5).
//
// The scorecard is the ONLY probability the app displays: a
// measured hit rate over finally-resolved ENTER calls, always
// shown with its sample size. These helpers format backend
// numbers; they compute no statistics of their own and never
// invent a rate when there are no resolved calls.

export interface ScorecardGroup {
  calls: number;
  resolved: number;
  expired: number;
  unresolved: number;
  hits: number;
  hit_rate: number | null;
  hit_rate_wilson_95: { low: number; high: number } | null;
  expectancy_r: number | null;
  total_r: number;
  sample_size: number;
  too_few_to_judge: boolean;
  sample_label: string;
}

export interface ScorecardCallLike {
  instrument: string;
  resolution_timeframe: string;
  resolution_status: string;
}

/** "62.5% (25/40 resolved)" — or an honest dash with no sample. */
export function formatHitRate(group: ScorecardGroup): string {
  if (group.hit_rate === null || group.resolved === 0) {
    return "— (no resolved calls yet)";
  }
  return `${(group.hit_rate * 100).toFixed(1)}% (${group.hits}/${group.resolved} resolved)`;
}

/** Wilson 95% interval as "95% CI 47.2–76.1%", or "" when absent. */
export function formatHitRateInterval(group: ScorecardGroup): string {
  const interval = group.hit_rate_wilson_95;
  if (!interval) return "";
  return `95% CI ${(interval.low * 100).toFixed(1)}–${(interval.high * 100).toFixed(1)}%`;
}

/** "+0.42R per resolved call", or an honest dash. */
export function formatExpectancy(group: ScorecardGroup): string {
  if (group.expectancy_r === null || group.resolved === 0) {
    return "— (no resolved calls yet)";
  }
  const sign = group.expectancy_r > 0 ? "+" : "";
  return `${sign}${group.expectancy_r.toFixed(2)}R per resolved call`;
}

/**
 * Sample-size honesty badge. Under the backend's minimum the
 * label is "too few to judge" — the rate may still be shown, but
 * never without this next to it.
 */
export function sampleBadge(group: ScorecardGroup): string {
  if (group.too_few_to_judge) {
    return `too few to judge (n=${group.sample_size} resolved)`;
  }
  return `measured sample (n=${group.sample_size} resolved)`;
}

const OUTCOME_LABELS: Record<string, string> = {
  sl: "Stop loss first",
  tp1: "TP1 hit (full exit)",
  tp2: "TP1 then TP2",
  tp1_then_stop: "TP1, then breakeven stop",
  expired_open: "Expired unresolved in window",
  unresolved: "Unresolved",
};

export function outcomeLabel(outcome: string | null): string {
  if (!outcome) return OUTCOME_LABELS.unresolved;
  return OUTCOME_LABELS[outcome] ?? outcome;
}

/** Human duration for time-to-resolution: "53m", "3h 20m", "2d 4h". */
export function formatResolutionTime(
  seconds: number | null | undefined
): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) {
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.round((seconds % 3600) / 60);
    return minutes ? `${hours}h ${minutes}m` : `${hours}h`;
  }
  const days = Math.floor(seconds / 86400);
  const hours = Math.round((seconds % 86400) / 3600);
  return hours ? `${days}d ${hours}h` : `${days}d`;
}

/**
 * Distinct (instrument, timeframe) pairs with unresolved calls —
 * what the Scorecard tab fetches MT5 bridge candles for, since
 * the backend cannot reach the bridge itself.
 */
export function unresolvedGroups(
  calls: ScorecardCallLike[]
): { instrument: string; timeframe: string }[] {
  const seen = new Set<string>();
  const groups: { instrument: string; timeframe: string }[] = [];
  for (const call of calls) {
    if (call.resolution_status !== "unresolved") continue;
    const key = `${call.instrument}|${call.resolution_timeframe}`;
    if (seen.has(key)) continue;
    seen.add(key);
    groups.push({
      instrument: call.instrument,
      timeframe: call.resolution_timeframe,
    });
  }
  return groups;
}

/**
 * App timeframe spelling -> MT5 bridge label. The app writes
 * "15M" / "1H" (number first); the bridge expects "M15" / "H1"
 * (letter first). Unknown spellings pass through upper-cased —
 * the bridge then answers with its own clear error.
 */
export function bridgeTimeframe(timeframe: string): string {
  const tf = timeframe.trim().toUpperCase();
  const numberFirst = /^(\d+)([MH])$/.exec(tf);
  if (numberFirst) return `${numberFirst[2]}${numberFirst[1]}`;
  if (tf === "D") return "D1";
  if (tf === "W") return "W1";
  if (tf === "M" || tf === "MN") return "MN1";
  return tf;
}

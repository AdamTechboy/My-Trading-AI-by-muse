// Tests for lib/scorecard.ts display helpers (Step 5).
// The helpers format measured backend numbers only — a slice with
// no resolved calls must show an honest dash, never 0% or a
// predicted rate, and small samples must carry the label.

import assert from "node:assert/strict";
import test from "node:test";

import {
  bridgeTimeframe,
  formatExpectancy,
  formatHitRate,
  formatHitRateInterval,
  formatResolutionTime,
  outcomeLabel,
  sampleBadge,
  unresolvedGroups,
  type ScorecardGroup,
} from "./scorecard.ts";

function group(overrides: Partial<ScorecardGroup>): ScorecardGroup {
  return {
    calls: 40,
    resolved: 40,
    expired: 0,
    unresolved: 0,
    hits: 25,
    hit_rate: 0.625,
    hit_rate_wilson_95: { low: 0.472, high: 0.761 },
    expectancy_r: 0.42,
    total_r: 16.8,
    sample_size: 40,
    too_few_to_judge: false,
    sample_label: "measured sample",
    ...overrides,
  };
}

test("hit rate shows percent with resolved denominator", () => {
  assert.equal(formatHitRate(group({})), "62.5% (25/40 resolved)");
});

test("no resolved calls shows a dash, never an invented rate", () => {
  const empty = group({
    calls: 3, resolved: 0, unresolved: 3, hits: 0,
    hit_rate: null, hit_rate_wilson_95: null,
    expectancy_r: null, sample_size: 0, too_few_to_judge: true,
    sample_label: "too few to judge",
  });
  assert.equal(formatHitRate(empty), "— (no resolved calls yet)");
  assert.equal(formatExpectancy(empty), "— (no resolved calls yet)");
  assert.equal(formatHitRateInterval(empty), "");
});

test("expectancy and interval formatting", () => {
  assert.equal(
    formatExpectancy(group({})),
    "+0.42R per resolved call"
  );
  assert.equal(
    formatExpectancy(group({ expectancy_r: -0.31 })),
    "-0.31R per resolved call"
  );
  assert.equal(formatHitRateInterval(group({})), "95% CI 47.2–76.1%");
});

test("sample badge labels small samples too few to judge", () => {
  assert.equal(
    sampleBadge(group({ sample_size: 7, too_few_to_judge: true })),
    "too few to judge (n=7 resolved)"
  );
  assert.equal(sampleBadge(group({})), "measured sample (n=40 resolved)");
});

test("outcome labels", () => {
  assert.equal(outcomeLabel("sl"), "Stop loss first");
  assert.equal(outcomeLabel("tp2"), "TP1 then TP2");
  assert.equal(outcomeLabel("tp1_then_stop"), "TP1, then breakeven stop");
  assert.equal(outcomeLabel(null), "Unresolved");
});

test("resolution time formatting", () => {
  assert.equal(formatResolutionTime(53 * 60), "53m");
  assert.equal(formatResolutionTime(3 * 3600 + 20 * 60), "3h 20m");
  assert.equal(formatResolutionTime(2 * 86400 + 4 * 3600), "2d 4h");
  assert.equal(formatResolutionTime(null), "—");
});

test("unresolved groups dedupe by instrument and timeframe", () => {
  const groups = unresolvedGroups([
    { instrument: "EUR/USD", resolution_timeframe: "15M",
      resolution_status: "unresolved" },
    { instrument: "EUR/USD", resolution_timeframe: "15M",
      resolution_status: "unresolved" },
    { instrument: "EUR/USD", resolution_timeframe: "5M",
      resolution_status: "resolved" },
    { instrument: "GBP/USD", resolution_timeframe: "15M",
      resolution_status: "unresolved" },
  ]);
  assert.deepEqual(groups, [
    { instrument: "EUR/USD", timeframe: "15M" },
    { instrument: "GBP/USD", timeframe: "15M" },
  ]);
});

test("bridge timeframe conversion", () => {
  assert.equal(bridgeTimeframe("15M"), "M15");
  assert.equal(bridgeTimeframe("5M"), "M5");
  assert.equal(bridgeTimeframe("1H"), "H1");
  assert.equal(bridgeTimeframe("4H"), "H4");
  assert.equal(bridgeTimeframe("M15"), "M15");
  assert.equal(bridgeTimeframe("D1"), "D1");
  assert.equal(bridgeTimeframe("D"), "D1");
});

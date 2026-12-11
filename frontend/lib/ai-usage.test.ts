// Step 4: daily AI spend counter label. Plain node:
// `node --test lib/ai-usage.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import { aiUsageLabel, formatUsd, type AiUsageToday } from "./ai-usage.ts";

const base: AiUsageToday = {
  date: "2026-12-11",
  calls: 3,
  input_tokens: 3000,
  output_tokens: 900,
  estimated_cost_usd: 0.0421,
  daily_cap_usd: null,
  remaining_usd: null,
  estimate_note: "estimate",
};

test("label shows estimated spend, calls and tokens, no cap", () => {
  const label = aiUsageLabel(base);
  assert.match(label, /\$0\.0421 estimated across 3 calls/);
  assert.match(label, /3000 in \/ 900 out tokens/);
  assert.match(label, /No daily cap set/);
  assert.match(label, /not the provider's exact bill/);
});

test("label shows cap and remaining when a cap is set", () => {
  const label = aiUsageLabel({
    ...base,
    daily_cap_usd: 5,
    remaining_usd: 4.9579,
  });
  assert.match(label, /Daily cap \$5\.0000, \$4\.9579 remaining/);
});

test("label names cap reached state", () => {
  const label = aiUsageLabel({
    ...base,
    estimated_cost_usd: 5.01,
    daily_cap_usd: 5,
    remaining_usd: -0.01,
  });
  assert.match(label, /Cap reached/);
  assert.match(label, /refused until tomorrow/);
});

test("formatUsd keeps 4 decimals for small estimates", () => {
  assert.equal(formatUsd(0), "$0.0000");
  assert.equal(formatUsd(1.5), "$1.5000");
});

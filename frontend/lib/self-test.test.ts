// Step 7: provider self-test labels. Plain node:
// `node --test lib/self-test.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import {
  selfTestDetailLines,
  selfTestErrorLabel,
  selfTestHeadline,
  type SelfTestResult,
} from "./self-test.ts";

const result: SelfTestResult = {
  ok: true,
  synthetic: true,
  warning: "Synthetic sample chart — pipeline test only.",
  verdict: "WAIT",
  direction: "NONE",
  symbol: "SYNTHETIC",
  timeframe: "15M",
  spoken_instruction: "Self-test on a synthetic chart — wait.",
  confidence: 60,
  provider: "openai",
  model: "test-model",
  input_tokens: 1200,
  output_tokens: 300,
  latency_ms: 4200,
  estimated_cost_usd: 0.0105,
  estimate_note: "estimate",
  second_provider: "not called — primary only",
  ai_usage_today: { calls: 1, estimated_cost_usd: 0.0105, daily_cap_usd: 5 },
  kill_switch: { kill_switch: false },
};

test("headline carries the not-a-signal warning", () => {
  const headline = selfTestHeadline(result);
  assert.match(headline, /Pipeline OK/);
  assert.match(headline, /WAIT/);
  assert.match(headline, /synthetic sample chart/);
  assert.match(headline, /Not a live signal; do not trade on it/);
});

test("detail lines show latency, tokens and cost estimate honesty", () => {
  const lines = selfTestDetailLines(result).join("\n");
  assert.match(lines, /Latency: 4200 ms/);
  assert.match(lines, /1200 in \/ 300 out/);
  assert.match(lines, /\$0\.010500 \(estimate only/);
  assert.match(lines, /daily cap \$5\.0000/);
  assert.match(lines, /Second provider: not called/);
  assert.doesNotMatch(lines, /Kill switch is ON/);
});

test("kill switch on is reported, not hidden", () => {
  const lines = selfTestDetailLines({
    ...result,
    kill_switch: { kill_switch: true },
  }).join("\n");
  assert.match(lines, /Kill switch is ON/);
});

test("error labels distinguish unconfigured, cap and provider", () => {
  assert.match(
    selfTestErrorLabel(503, "OPENAI_VISION_MODEL is not set"),
    /^Not configured — OPENAI_VISION_MODEL/
  );
  assert.match(selfTestErrorLabel(429, "cap reached"), /^Blocked —/);
  assert.match(
    selfTestErrorLabel(502, "provider call failed"),
    /^Provider problem —/
  );
  assert.equal(selfTestErrorLabel(null, "offline"), "offline");
});

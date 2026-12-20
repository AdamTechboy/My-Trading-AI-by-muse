import assert from "node:assert/strict";
import test from "node:test";

import { factSummary, hasConflicts, type DataFirst } from "./data-first.ts";

const backed: DataFirst = {
  mode: "data_backed",
  reliability: "data_backed",
  banner: null,
  facts: {
    source: "oanda",
    symbol: "EUR/USD",
    timeframe: "15M",
    candle_count: 100,
    candles_end: "2026-12-20T12:00:00Z",
    freshness: "fresh",
    current_price: 1.091,
    atr_14: 0.001,
    bias: "bullish",
  },
  conflicts: [],
  notes: [],
  engine_reading: {
    bias: "bullish",
    last_break: "BOS BUY at 1.09",
    current_price: 1.091,
    open_fvgs: 1,
    unmitigated_order_blocks: 1,
    sweeps: 0,
  },
  ai_reading: {
    status: "ENTER_BUY",
    direction: "BUY",
    narrative: "",
    entry: 1.0908,
    stop_loss: 1.0888,
    take_profits: [1.0948],
  },
  screenshot_checklist: null,
};

test("fact summary names source, bars, bias, freshness", () => {
  const line = factSummary(backed);
  assert.match(line ?? "", /OANDA candles/);
  assert.match(line ?? "", /100 closed bars/);
  assert.match(line ?? "", /bias bullish/);
  assert.match(line ?? "", /freshness fresh/);
});

test("screenshot-only summary and banner flag", () => {
  const shot: DataFirst = {
    ...backed,
    mode: "screenshot_only",
    reliability: "lower",
    banner: "Screenshot-only — lower reliability",
  };
  assert.equal(factSummary(shot), "No candle data — screenshot only.");
  assert.equal(shot.banner, "Screenshot-only — lower reliability");
});

test("hasConflicts only when conflicts exist", () => {
  assert.equal(hasConflicts(backed), false);
  assert.equal(hasConflicts(undefined), false);
  assert.equal(
    hasConflicts({
      ...backed,
      conflicts: [
        { code: "direction_vs_bias", material: true, message: "x" },
      ],
    }),
    true
  );
});

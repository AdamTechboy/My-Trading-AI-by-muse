// Phase R6 overlay mapping tests: facts -> primitives, prices
// copied from fact fields only, screenshot-only honesty, R:R,
// export reasons + attribution.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  buildChartModel,
  CHART_ATTRIBUTION,
  exportReasonLines,
  mapCandles,
  riskRewardOf,
  toEpochSeconds,
  wrapLine,
  type StructureFacts,
} from "./chart-overlays.ts";

function fixture(): StructureFacts {
  const candles = Array.from({ length: 20 }, (_, i) => {
    const base = 1.08 + i * 0.0004;
    return {
      time: `2026-12-20T${String(9 + Math.floor(i / 4)).padStart(2, "0")}:${String((i % 4) * 15).padStart(2, "0")}:00Z`,
      open: base,
      high: base + 0.0008,
      low: base - 0.0006,
      close: base + 0.0003,
    };
  });
  return {
    symbol: "EUR/USD",
    timeframe: "15M",
    candle_count: 20,
    candles,
    current_price: candles[19].close,
    bias: "bullish",
    source: "oanda",
    swings: {
      highs: [{ bar: 6, time: candles[6].time, price: 1.0905 }],
      lows: [{ bar: 2, time: candles[2].time, price: 1.087 }],
    },
    bos_choch: [
      {
        kind: "BOS",
        direction: "BUY",
        level: 1.0905,
        bar: 12,
        time: candles[12].time,
        close: 1.091,
      },
      {
        kind: "CHoCH",
        direction: "SELL",
        level: 1.087,
        bar: 15,
        time: candles[15].time,
        close: 1.0865,
      },
    ],
    sweeps: [
      { bar: 10, time: candles[10].time, level: 1.086, direction: "BUY" },
    ],
    fair_value_gaps: [
      {
        direction: "bullish",
        low: 1.088,
        high: 1.089,
        ce: 1.0885,
        bar: 11,
        time: candles[11].time,
        status: "open",
      },
    ],
    order_blocks: [
      {
        direction: "bearish",
        low: 1.092,
        high: 1.093,
        bar: 14,
        time: candles[14].time,
        source_bar: 15,
        touches: 1,
        status: "touched",
      },
    ],
    liquidity_pools: [
      {
        kind: "equal_highs",
        level: 1.094,
        bars: [4, 8],
        count: 2,
        status: "unswept",
      },
    ],
    dealing_range: {
      low: 1.087,
      high: 1.094,
      low_bar: 2,
      high_bar: 8,
      equilibrium: 1.0905,
      current_price: candles[19].close,
      position: "discount",
    },
    fibonacci: {
      direction: "uptrend",
      low: 1.087,
      high: 1.094,
      retracements: { "0.5": 1.0905, "0.618": 1.089674 },
      golden_pocket: [1.08945, 1.089674],
      extensions: { "-0.27": 1.09589 },
      anchor: { from: 1.087, to: 1.094, note: "BOS leg" },
    },
  };
}

const levels = { entry: 1.089, stop_loss: 1.087, take_profit: 1.093 };

test("screenshot-only: no candles, no fake chart", () => {
  const model = buildChartModel({ structure: null, levels });
  assert.equal(model.hasCandles, false);
  assert.equal(model.candles.length, 0);
  assert.match(model.summary, /screenshot-only/);
  const noBars = buildChartModel({
    structure: { ...fixture(), candles: undefined },
  });
  assert.equal(noBars.hasCandles, false);
});

test("candles exact, sorted, deduped, invalid dropped", () => {
  const candles = mapCandles([
    { time: "2026-12-20T09:15:00Z", open: 2, high: 3, low: 1, close: 2.5 },
    { time: "2026-12-20T09:00:00Z", open: 1, high: 2, low: 0.5, close: 1.5 },
    { time: "2026-12-20T09:00:00Z", open: 1, high: 2, low: 0.5, close: 1.6 },
    { time: "bad", open: 1, high: 2, low: 0.5, close: 1.5 },
    { time: "2026-12-20T09:30:00Z", open: 5, high: 4, low: 1, close: 4.5 },
  ]);
  assert.equal(candles.length, 2);
  assert.equal(candles[0].close, 1.6);
  assert.ok(candles[0].time < candles[1].time);
  assert.equal(toEpochSeconds("2026-12-09T09:00"), toEpochSeconds("2026-12-09T09:00:00Z"));
});

test("every overlay kind maps from its fact field", () => {
  const structure = fixture();
  const model = buildChartModel({
    structure,
    levels,
    news: {
      status: "blackout",
      blackout_event: {
        name: "CPI",
        currency: "USD",
        impact: "high",
        starts_at_utc: structure.candles![13].time,
      },
      upcoming_events: [
        {
          name: "NFP",
          currency: "USD",
          impact: "high",
          starts_at_utc: "2026-12-21T13:30:00Z",
        },
      ],
    },
  });
  assert.equal(model.hasCandles, true);
  const kinds = new Set(model.items.map((i) => i.kind));
  for (const kind of [
    "swing_high", "swing_low", "bos", "choch", "sweep", "fvg",
    "order_block", "liquidity", "premium", "discount", "equilibrium",
    "fib", "golden_pocket", "entry", "stop_loss", "take_profit",
    "risk_box", "reward_box", "news",
  ]) {
    assert.ok(kinds.has(kind as never), `missing ${kind}`);
  }
  // Prices copied verbatim from facts.
  const byId = new Map(model.priceLines.map((l) => [l.id, l.price]));
  assert.equal(byId.get("entry"), 1.089);
  assert.equal(byId.get("liquidity-0"), 1.094);
  assert.equal(byId.get("fib-0.618"), 1.089674);
  const fvg = model.boxes.find((b) => b.kind === "fvg");
  assert.equal(fvg?.low, 1.088);
  assert.equal(fvg?.high, 1.089);
  const bos = model.markers.find((m) => m.kind === "bos");
  assert.equal(bos?.price, 1.0905);
  // Future news joins reasons but is not a marker outside the data.
  assert.equal(model.items.filter((i) => i.kind === "news").length, 2);
  assert.equal(model.markers.filter((m) => m.kind === "news").length, 1);
  // Trailing zeros preserved in labels (EUR/USD 5dp).
  assert.match(model.items.find((i) => i.id === "entry")!.label, /1\.08900/);
  assert.equal(model.sourceLabel, "OANDA candles");
});

test("R:R deterministic, degenerate levels null", () => {
  assert.equal(riskRewardOf(levels), 2);
  assert.equal(riskRewardOf({ entry: 1, stop_loss: 1, take_profit: 2 }), null);
  assert.equal(riskRewardOf(null), null);
  const model = buildChartModel({ structure: fixture(), levels });
  assert.equal(model.riskReward, 2);
  assert.match(model.summary, /R:R 1:2/);
});

test("export reasons carry every overlay + attribution", () => {
  const model = buildChartModel({ structure: fixture(), levels });
  const lines = exportReasonLines(model, "EUR/USD 15M");
  assert.equal(lines[0], "EUR/USD 15M");
  assert.equal(lines[lines.length - 1], CHART_ATTRIBUTION);
  assert.match(CHART_ATTRIBUTION, /TradingView/);
  for (const item of model.items) {
    assert.ok(lines.some((l) => l.includes(item.label)), item.id);
  }
  assert.deepEqual(wrapLine("a b c d", 3), ["a b", "c d"]);
});

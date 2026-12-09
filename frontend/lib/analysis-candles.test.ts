// Tests for lib/analysis-candles.ts (Feature 8 follow-up).
// Plain node: `node --test lib/analysis-candles.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import {
  ANALYSIS_CANDLE_COUNT,
  ANALYSIS_CANDLES_COOLDOWN_MS,
  AnalysisCandlesFetcher,
  buildCandlesJson,
  isBridgeConfigured,
  normalizeBridgeSymbol,
} from "./analysis-candles.ts";
import type { MT5Candle } from "./mt5-bridge.ts";

function candle(close: number): MT5Candle {
  return {
    time: "2026-12-09T10:00:00Z",
    open: close,
    high: close,
    low: close,
    close,
  };
}

test("normalizeBridgeSymbol strips separators and upper-cases", () => {
  assert.equal(normalizeBridgeSymbol("EUR/USD"), "EURUSD");
  assert.equal(normalizeBridgeSymbol("eurusd"), "EURUSD");
  assert.equal(normalizeBridgeSymbol(" EURUSDm "), "EURUSDM");
  assert.equal(normalizeBridgeSymbol("XAUUSD"), "XAUUSD");
  assert.equal(normalizeBridgeSymbol("GBP/JPY"), "GBPJPY");
  assert.equal(normalizeBridgeSymbol("US30"), "US30");
});

test("buildCandlesJson is the backend candles_json shape", () => {
  const candles = [candle(1.085), candle(1.086)];
  const parsed = JSON.parse(buildCandlesJson("EUR/USD", "m15", candles)) as {
    symbol: string;
    timeframe: string;
    candles: MT5Candle[];
  };
  assert.equal(parsed.symbol, "EURUSD");
  assert.equal(parsed.timeframe, "M15");
  assert.deepEqual(parsed.candles, candles);
});

test("isBridgeConfigured is false outside a browser", () => {
  assert.equal(isBridgeConfigured(), false);
});

function fakeDeps(overrides: {
  configured?: boolean;
  candles?: MT5Candle[] | Error;
  now?: () => number;
} = {}) {
  const calls: {
    url: string;
    symbol: string;
    timeframe: string;
    count: number;
  }[] = [];
  const configured = overrides.configured ?? true;
  const result = overrides.candles ?? [candle(1.085), candle(1.086), candle(1.087)];
  const fetcher = new AnalysisCandlesFetcher({
    fetchCandles: async (url, symbol, timeframe, count) => {
      calls.push({ url, symbol, timeframe, count });
      if (result instanceof Error) throw result;
      return result;
    },
    bridgeUrl: () => "http://127.0.0.1:8001",
    isConfigured: () => configured,
    now: overrides.now ?? (() => 0),
  });
  return { fetcher, calls };
}

test("fetchCandlesJson returns null without calling the bridge when not configured", async () => {
  const { fetcher, calls } = fakeDeps({ configured: false });
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  assert.equal(calls.length, 0);
});

test("fetchCandlesJson returns candles_json with a normalised symbol", async () => {
  const { fetcher, calls } = fakeDeps();
  const json = await fetcher.fetchCandlesJson("EUR/USD", "m15");
  assert.ok(json);
  const parsed = JSON.parse(json as string) as {
    symbol: string;
    timeframe: string;
    candles: MT5Candle[];
  };
  assert.equal(parsed.symbol, "EURUSD");
  assert.equal(parsed.timeframe, "M15");
  assert.equal(parsed.candles.length, 3);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://127.0.0.1:8001");
  assert.equal(calls[0].symbol, "EURUSD");
  assert.equal(calls[0].timeframe, "M15");
  assert.equal(calls[0].count, ANALYSIS_CANDLE_COUNT);
});

test("fetchCandlesJson passes a custom count through", async () => {
  const { fetcher, calls } = fakeDeps();
  await fetcher.fetchCandlesJson("EUR/USD", "M15", 50);
  assert.equal(calls[0].count, 50);
});

test("fetchCandlesJson returns null and cools down after a bridge failure", async () => {
  let nowMs = 0;
  const { fetcher, calls } = fakeDeps({
    candles: new Error("bridge down"),
    now: () => nowMs,
  });
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  assert.equal(calls.length, 1);
  // Inside the cooldown the bridge is not contacted again.
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  assert.equal(calls.length, 1);
  // After the cooldown it retries.
  nowMs = ANALYSIS_CANDLES_COOLDOWN_MS;
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  assert.equal(calls.length, 2);
});

test("fetchCandlesJson returns null for too few candles and does NOT cool down", async () => {
  const { fetcher, calls } = fakeDeps({ candles: [candle(1.085)] });
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  // The bridge answered, so every call still tries it.
  assert.equal(calls.length, 2);
});

test("fetchCandlesJson returns null for an empty candle list", async () => {
  const { fetcher, calls } = fakeDeps({ candles: [] });
  assert.equal(await fetcher.fetchCandlesJson("EUR/USD", "M15"), null);
  assert.equal(calls.length, 1);
});

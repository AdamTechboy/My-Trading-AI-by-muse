// Tests that lib/api.ts sends `candles_json` with analysis calls
// (Feature 8 follow-up). The real fetch is stubbed; no network.
// Plain node: `node --test lib/api.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import {
  analyseMultiTimeframe,
  analyseScreenshot,
} from "./api.ts";

interface CapturedCall {
  url: string;
  body: unknown;
}

function stubFetch(responseBody: unknown) {
  const calls: CapturedCall[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (url: string, options?: { body?: unknown }) => {
    calls.push({ url, body: options?.body });
    return {
      status: 200,
      ok: true,
      json: async () => responseBody,
    } as Response;
  }) as typeof fetch;
  return {
    calls,
    restore() {
      globalThis.fetch = originalFetch;
    },
  };
}

const FAKE_RESULT = { id: "a1", verdict: "NO TRADE", status: "WAIT" };

test("analyseScreenshot sends candles_json when given", async () => {
  const stub = stubFetch(FAKE_RESULT);
  try {
    await analyseScreenshot(
      new File(["x"], "chart.jpg", { type: "image/jpeg" }),
      { candles_json: '{"symbol":"EURUSD","timeframe":"M15","candles":[]}' }
    );
  } finally {
    stub.restore();
  }
  assert.equal(stub.calls.length, 1);
  assert.ok(stub.calls[0].url.endsWith("/analysis/screenshot"));
  const form = stub.calls[0].body as FormData;
  assert.ok(form instanceof FormData);
  assert.equal(
    form.get("candles_json"),
    '{"symbol":"EURUSD","timeframe":"M15","candles":[]}'
  );
  assert.ok(form.get("file") instanceof File);
});

test("analyseScreenshot omits candles_json when not given", async () => {
  const stub = stubFetch(FAKE_RESULT);
  try {
    await analyseScreenshot(
      new File(["x"], "chart.jpg", { type: "image/jpeg" }),
      {}
    );
  } finally {
    stub.restore();
  }
  const form = stub.calls[0].body as FormData;
  assert.equal(form.get("candles_json"), null);
});

test("analyseMultiTimeframe sends candles_json when given", async () => {
  const stub = stubFetch(FAKE_RESULT);
  try {
    await analyseMultiTimeframe(
      [
        {
          file: new File(["x"], "d1.jpg", { type: "image/jpeg" }),
          timeframe: "D1",
          ageSeconds: 45,
        },
      ],
      "M15",
      { candles_json: '{"symbol":"EURUSD","timeframe":"M15","candles":[]}' }
    );
  } finally {
    stub.restore();
  }
  assert.equal(stub.calls.length, 1);
  assert.ok(stub.calls[0].url.endsWith("/analysis/multi-timeframe"));
  const form = stub.calls[0].body as FormData;
  assert.equal(
    form.get("candles_json"),
    '{"symbol":"EURUSD","timeframe":"M15","candles":[]}'
  );
  assert.equal(form.get("live_timeframe"), "M15");
});

test("analyseMultiTimeframe omits candles_json when not given", async () => {
  const stub = stubFetch(FAKE_RESULT);
  try {
    await analyseMultiTimeframe(
      [
        {
          file: new File(["x"], "d1.jpg", { type: "image/jpeg" }),
          timeframe: "D1",
          ageSeconds: 45,
        },
      ],
      "M15",
      {}
    );
  } finally {
    stub.restore();
  }
  const form = stub.calls[0].body as FormData;
  assert.equal(form.get("candles_json"), null);
});

// Tests for the MT5 bridge client (Feature 7).
//
// Plain node, same style as lib/screen-monitor.test.ts:
//   npm test  ->  node --test lib/screen-monitor.test.ts lib/multi-timeframe.test.ts lib/mt5-bridge.test.ts
// No DOM, no browser: fetch and localStorage are stubbed here.

import test from "node:test";
import assert from "node:assert/strict";

import {
  BRIDGE_URL_STORAGE_KEY,
  BridgeError,
  BridgeOfflineError,
  DEFAULT_BRIDGE_URL,
  getBridgeAccount,
  getBridgeCandles,
  getBridgeHealth,
  getBridgePositions,
  getBridgeUrl,
  normalizeBridgeUrl,
  parseAccountResponse,
  parseCandlesResponse,
  parseHealthResponse,
  parsePositionsResponse,
  setBridgeUrl,
  type MT5Candle,
} from "./mt5-bridge.ts";

// ----------------------------------------------------------------------
// Stubs
// ----------------------------------------------------------------------

function stubLocalStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  const storage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, value);
    },
    removeItem: (key: string) => {
      store.delete(key);
    },
    clear: () => store.clear(),
    key: (i: number) => [...store.keys()][i] ?? null,
    get length() {
      return store.size;
    },
  };
  (globalThis as unknown as { window: unknown }).window = {
    localStorage: storage,
  };
  return store;
}

function unstubWindow() {
  delete (globalThis as unknown as { window?: unknown }).window;
}

type FetchStub = (
  input: string | URL | Request,
  init?: RequestInit
) => Promise<Response>;

function stubFetch(fn: FetchStub) {
  const previous = globalThis.fetch;
  globalThis.fetch = fn as typeof fetch;
  return () => {
    globalThis.fetch = previous;
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

// ----------------------------------------------------------------------
// URL handling
// ----------------------------------------------------------------------

test("normalizeBridgeUrl: default, trailing slashes, bad schemes", () => {
  assert.equal(normalizeBridgeUrl(""), DEFAULT_BRIDGE_URL);
  assert.equal(normalizeBridgeUrl(null), DEFAULT_BRIDGE_URL);
  assert.equal(normalizeBridgeUrl("  "), DEFAULT_BRIDGE_URL);
  assert.equal(
    normalizeBridgeUrl("http://127.0.0.1:8001/"),
    "http://127.0.0.1:8001"
  );
  assert.equal(
    normalizeBridgeUrl("  http://192.168.1.5:8001///  "),
    "http://192.168.1.5:8001"
  );
  assert.throws(() => normalizeBridgeUrl("not a url"), BridgeError);
  assert.throws(() => normalizeBridgeUrl("ftp://x:8001"), BridgeError);
});

test("getBridgeUrl/setBridgeUrl: localStorage round-trip, bad stored value", () => {
  const store = stubLocalStorage();
  try {
    assert.equal(getBridgeUrl(), DEFAULT_BRIDGE_URL);
    assert.equal(setBridgeUrl("http://192.168.1.5:8001/"), "http://192.168.1.5:8001");
    assert.equal(store.get(BRIDGE_URL_STORAGE_KEY), "http://192.168.1.5:8001");
    assert.equal(getBridgeUrl(), "http://192.168.1.5:8001");
    assert.throws(() => setBridgeUrl("garbage"), BridgeError);
    // A bad stored value falls back to the default, never crashes.
    store.set(BRIDGE_URL_STORAGE_KEY, ":::bad:::");
    assert.equal(getBridgeUrl(), DEFAULT_BRIDGE_URL);
  } finally {
    unstubWindow();
  }
});

test("getBridgeUrl: no window (SSR) returns the default", () => {
  unstubWindow();
  assert.equal(getBridgeUrl(), DEFAULT_BRIDGE_URL);
});

// ----------------------------------------------------------------------
// Shape parsers
// ----------------------------------------------------------------------

const HEALTH_OK = {
  status: "ok",
  service: "mt5-bridge",
  terminal_connected: true,
  terminal: { name: "MetaTrader 5", company: "MetaQuotes", build: 5120, connected: true },
  error: null,
};

test("parseHealthResponse: connected, disconnected, bad shape", () => {
  const ok = parseHealthResponse(HEALTH_OK);
  assert.equal(ok.terminal_connected, true);
  assert.equal(ok.terminal?.name, "MetaTrader 5");
  assert.equal(ok.terminal?.build, 5120);
  const down = parseHealthResponse({
    status: "ok",
    service: "mt5-bridge",
    terminal_connected: false,
    terminal: null,
    error: "terminal is not running",
  });
  assert.equal(down.terminal_connected, false);
  assert.equal(down.terminal, null);
  assert.equal(down.error, "terminal is not running");
  assert.throws(() => parseHealthResponse(null), BridgeError);
  assert.throws(() => parseHealthResponse({ status: 1 }), BridgeError);
  // A malformed terminal block is null, not a crash.
  assert.equal(
    parseHealthResponse({ ...HEALTH_OK, terminal: { name: 1 } }).terminal,
    null
  );
});

const CANDLES_OK = {
  symbol: "EURUSD",
  candles: {
    M15: [
      {
        time: "2026-12-09T10:00:00+00:00",
        open: 1.085,
        high: 1.086,
        low: 1.084,
        close: 1.0855,
        tick_volume: 120,
        real_volume: 0,
      },
      {
        time: "2026-12-09T10:15:00+00:00",
        open: 1.0855,
        high: 1.087,
        low: 1.085,
        close: 1.0865,
        tick_volume: 98,
        real_volume: 0,
      },
    ],
  },
};

test("parseCandlesResponse: valid candles, wrong timeframe, bad rows", () => {
  const candles: MT5Candle[] = parseCandlesResponse(CANDLES_OK, "M15");
  assert.equal(candles.length, 2);
  assert.equal(candles[0].time, "2026-12-09T10:00:00+00:00");
  assert.equal(candles[0].open, 1.085);
  assert.equal(candles[1].close, 1.0865);
  assert.equal(candles[0].tick_volume, 120);
  // Same backend Candle field shape the structure engine will use.
  assert.deepEqual(Object.keys(candles[0]).sort(), [
    "close",
    "high",
    "low",
    "open",
    "real_volume",
    "tick_volume",
    "time",
  ]);
  assert.throws(() => parseCandlesResponse(CANDLES_OK, "H1"), BridgeError);
  assert.throws(() => parseCandlesResponse({ candles: {} }, "M15"), BridgeError);
  assert.throws(() => parseCandlesResponse(null, "M15"), BridgeError);
  assert.throws(
    () =>
      parseCandlesResponse(
        { candles: { M15: [{ time: "x", open: "nope" }] } },
        "M15"
      ),
    BridgeError
  );
});

test("parseAccountResponse / parsePositionsResponse: valid and bad", () => {
  const account = parseAccountResponse({
    login: 12345,
    balance: 10000,
    equity: 10050.5,
    margin: 100,
    free_margin: 9950.5,
    currency: "USD",
    server: "Demo",
    company: "Broker",
    leverage: 100,
    name: "Trader",
  });
  assert.equal(account.balance, 10000);
  assert.equal(account.equity, 10050.5);
  assert.equal(account.currency, "USD");
  assert.throws(() => parseAccountResponse({ balance: "x" }), BridgeError);

  const positions = parsePositionsResponse({
    positions: [
      {
        ticket: 99,
        symbol: "EURUSD",
        type: "BUY",
        volume: 0.1,
        price_open: 1.085,
        price_current: 1.086,
        sl: 1.083,
        tp: 1.089,
        profit: 10,
        swap: 0,
        comment: "",
      },
    ],
  });
  assert.equal(positions.length, 1);
  assert.equal(positions[0].type, "BUY");
  assert.equal(positions[0].profit, 10);
  assert.deepEqual(parsePositionsResponse({ positions: [] }), []);
  assert.throws(
    () => parsePositionsResponse({ positions: [{ type: "HOLD" }] }),
    BridgeError
  );
  assert.throws(() => parsePositionsResponse({}), BridgeError);
});

// ----------------------------------------------------------------------
// Calls: offline fallback, HTTP errors, URL building
// ----------------------------------------------------------------------

test("getBridgeHealth: fetch failure is BridgeOfflineError, never a crash", async () => {
  const restore = stubFetch(async () => {
    throw new TypeError("fetch failed");
  });
  try {
    await assert.rejects(
      getBridgeHealth("http://127.0.0.1:8001"),
      (err: unknown) => {
        assert.ok(err instanceof BridgeOfflineError);
        assert.match((err as Error).message, /unreachable/);
        return true;
      }
    );
  } finally {
    restore();
  }
});

test("getBridgeHealth: HTTP 503 surfaces as BridgeError with the detail", async () => {
  const restore = stubFetch(async () =>
    jsonResponse({ detail: "terminal is not running" }, 503)
  );
  try {
    await assert.rejects(
      getBridgeHealth("http://127.0.0.1:8001"),
      (err: unknown) => {
        assert.ok(err instanceof BridgeError);
        assert.equal((err as BridgeError).status, 503);
        assert.equal((err as Error).message, "terminal is not running");
        return true;
      }
    );
  } finally {
    restore();
  }
});

test("getBridgeCandles: URL is built encoded, candles parsed", async () => {
  let seenUrl = "";
  const restore = stubFetch(async (input) => {
    seenUrl = String(input);
    return jsonResponse(CANDLES_OK);
  });
  try {
    const candles = await getBridgeCandles(
      "http://127.0.0.1:8001",
      "eurusd",
      "m15",
      50
    );
    assert.equal(candles.length, 2);
    assert.equal(
      seenUrl,
      "http://127.0.0.1:8001/candles?symbol=EURUSD&tfs=M15&count=50"
    );
  } finally {
    restore();
  }
});

test("getBridgeAccount / getBridgePositions: happy path through fetch", async () => {
  const restore = stubFetch(async (input) => {
    const url = String(input);
    if (url.endsWith("/account")) {
      return jsonResponse({
        login: 1,
        balance: 5000,
        equity: 5000,
        margin: 0,
        free_margin: 5000,
        currency: "USD",
        server: "Demo",
        company: "Broker",
        leverage: 100,
        name: "Trader",
      });
    }
    return jsonResponse({ positions: [] });
  });
  try {
    const account = await getBridgeAccount("http://127.0.0.1:8001");
    assert.equal(account.balance, 5000);
    const positions = await getBridgePositions("http://127.0.0.1:8001");
    assert.deepEqual(positions, []);
  } finally {
    restore();
  }
});

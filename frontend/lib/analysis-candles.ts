// Bridge candles -> analysis calls (Feature 8 follow-up).
//
// The structure engine runs on MT5 candles, and the backend cannot
// reach the bridge (it lives on the user's machine next to the
// terminal), so the browser fetches the candles and sends them with
// the analysis call as `candles_json` — the payload shape the
// backend's `parse_candles_json` accepts:
//   {"symbol": "EURUSD", "timeframe": "M15", "candles": [...]}
// The backend measures structure from those candles and inserts the
// numbers into the prompt as a "MEASURED MARKET STRUCTURE" block.
//
// The bridge is an enhancement, not a requirement. When no bridge
// URL is set, or the bridge is offline, the call goes out exactly
// as before (screenshots only) and the backend returns
// `structure: null`. Nothing here ever throws: a failed fetch
// degrades to screenshots-only.
//
// Cost guard: the bridge is only contacted when the user has set a
// bridge URL on the Broker tab (`isBridgeConfigured`), and after a
// failed fetch the bridge is not retried for 60s, so a dead bridge
// never stalls every AI call. Fewer than 3 candles cannot form
// structure (the backend would 422), so they degrade to
// screenshots-only without starting the cooldown — the bridge
// answered, it just has too little data.

import {
  BRIDGE_URL_STORAGE_KEY,
  getBridgeCandles,
  getBridgeUrl,
  type MT5Candle,
} from "./mt5-bridge.ts";

/** Candles per analysis call. 100 bars is enough for the engine's
 *  fractal swings (lookback 2) while keeping the payload small. */
export const ANALYSIS_CANDLE_COUNT = 100;

/** After a failed bridge fetch, do not retry for this long. */
export const ANALYSIS_CANDLES_COOLDOWN_MS = 60_000;

/** MT5 symbols carry no separator: "EUR/USD" -> "EURUSD". Broker
 *  suffixes survive ("EURUSDm" -> "EURUSDM") because only
 *  non-alphanumerics are stripped. */
export function normalizeBridgeSymbol(symbol: string): string {
  return symbol.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
}

/** The `candles_json` payload for one analysis call. The symbol is
 *  normalised for the bridge; the timeframe is upper-cased. */
export function buildCandlesJson(
  symbol: string,
  timeframe: string,
  candles: MT5Candle[]
): string {
  return JSON.stringify({
    symbol: normalizeBridgeSymbol(symbol),
    timeframe: timeframe.trim().toUpperCase(),
    candles,
  });
}

/** True when the user has set a bridge URL on the Broker tab. The
 *  Broker tab writes the key when its Check button runs, so a
 *  missing key means the bridge was never configured — not merely
 *  that it is offline. False outside a browser. */
export function isBridgeConfigured(): boolean {
  if (typeof window === "undefined" || !window.localStorage) {
    return false;
  }
  try {
    return window.localStorage.getItem(BRIDGE_URL_STORAGE_KEY) !== null;
  } catch {
    return false;
  }
}

export type CandlesFetchFn = (
  url: string,
  symbol: string,
  timeframe: string,
  count: number
) => Promise<MT5Candle[]>;

export interface AnalysisCandlesDeps {
  /** Fetch candles from the bridge (default: getBridgeCandles). */
  fetchCandles: CandlesFetchFn;
  /** The configured bridge URL (default: getBridgeUrl). */
  bridgeUrl: () => string;
  /** True when a bridge URL has been set (default:
   *  isBridgeConfigured). */
  isConfigured: () => boolean;
  /** Clock, for the cooldown (default: Date.now). */
  now: () => number;
}

/**
 * Best-effort bridge candles for analysis calls. One instance is
 * shared by a tab so the failure cooldown survives across calls;
 * tests construct their own with injected deps.
 */
export class AnalysisCandlesFetcher {
  private readonly fetchCandles: CandlesFetchFn;
  private readonly bridgeUrl: () => string;
  private readonly isConfigured: () => boolean;
  private readonly now: () => number;
  private lastFailureMs: number | null = null;

  constructor(deps: Partial<AnalysisCandlesDeps> = {}) {
    this.fetchCandles = deps.fetchCandles ?? getBridgeCandles;
    this.bridgeUrl = deps.bridgeUrl ?? getBridgeUrl;
    this.isConfigured = deps.isConfigured ?? isBridgeConfigured;
    this.now = deps.now ?? Date.now;
  }

  /**
   * The `candles_json` string for an analysis call, or null when
   * the bridge is not configured, is cooling down after a failure,
   * is unreachable, or returned too few candles to measure
   * structure. Never throws — null means "screenshots only".
   */
  async fetchCandlesJson(
    symbol: string,
    timeframe: string,
    count: number = ANALYSIS_CANDLE_COUNT
  ): Promise<string | null> {
    if (!this.isConfigured()) return null;
    if (
      this.lastFailureMs !== null &&
      this.now() - this.lastFailureMs < ANALYSIS_CANDLES_COOLDOWN_MS
    ) {
      return null;
    }
    let candles: MT5Candle[];
    try {
      candles = await this.fetchCandles(
        this.bridgeUrl(),
        normalizeBridgeSymbol(symbol),
        timeframe.trim().toUpperCase(),
        count
      );
    } catch {
      this.lastFailureMs = this.now();
      return null;
    }
    if (!Array.isArray(candles) || candles.length < 3) {
      return null;
    }
    return buildCandlesJson(symbol, timeframe, candles);
  }
}

/** Shared fetcher for the app's tabs. */
export const analysisCandles = new AnalysisCandlesFetcher();

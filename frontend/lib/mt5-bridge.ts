// MT5 bridge client (Feature 7).
//
// The bridge is a small read-only service running on the user's own
// machine next to the MT5 terminal (mt5-bridge/). The deployed backend
// cannot reach it, so the browser calls it directly when a bridge URL
// is set. The URL is a frontend setting stored in localStorage —
// never in the repo, never in the backend. Default
// http://127.0.0.1:8001. When the bridge is offline every call throws
// BridgeOfflineError and the app falls back to chart screenshots;
// nothing here crashes the page.
//
// SEAM FOR FEATURES 8 AND 12: `getBridgeCandles(url, symbol,
// timeframe, count)` returns candles in the backend `Candle` shape
// ({time, open, high, low, close}) — the structure engine and the
// backtest will consume them through this function, not through a
// new client.

export const DEFAULT_BRIDGE_URL = "http://127.0.0.1:8001";
export const BRIDGE_URL_STORAGE_KEY = "mt5_bridge_url";

export const BRIDGE_FETCH_TIMEOUT_MS = 5000;

export interface MT5Candle {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  tick_volume?: number | null;
  real_volume?: number | null;
}

export interface MT5BridgeTerminal {
  name: string;
  company: string;
  build: number;
  connected: boolean;
}

export interface MT5BridgeHealth {
  status: string;
  service: string;
  terminal_connected: boolean;
  terminal: MT5BridgeTerminal | null;
  error?: string | null;
}

export interface MT5Account {
  login: number;
  balance: number;
  equity: number;
  margin: number;
  free_margin: number;
  currency: string;
  server: string;
  company: string;
  leverage: number;
  name: string;
}

export interface MT5SymbolInfo {
  symbol: string;
  tick_value: number;
  tick_size: number;
  contract_size: number;
  digits: number;
  point: number;
  bid: number;
  ask: number;
  spread: number;
}

export interface MT5Position {
  ticket: number;
  symbol: string;
  type: "BUY" | "SELL";
  volume: number;
  price_open: number;
  price_current: number;
  sl: number;
  tp: number;
  profit: number;
  swap: number;
  comment: string;
}

/** The bridge could not be reached at all (not running, wrong URL). */
export class BridgeOfflineError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "BridgeOfflineError";
  }
}

/** The bridge answered with an HTTP error (terminal down, bad symbol). */
export class BridgeError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "BridgeError";
    this.status = status;
  }
}

export function isBridgeOfflineError(err: unknown): err is BridgeOfflineError {
  return err instanceof BridgeOfflineError;
}

/** Normalise a user-typed URL: trim, drop trailing slashes, require http(s). */
export function normalizeBridgeUrl(raw: string | null | undefined): string {
  const trimmed = (raw ?? "").trim().replace(/\/+$/, "");
  if (!trimmed) return DEFAULT_BRIDGE_URL;
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    throw new BridgeError(`Invalid bridge URL: ${trimmed}`, 0);
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new BridgeError(
      `Bridge URL must be http:// or https://, got ${url.protocol}`,
      0
    );
  }
  return url.toString().replace(/\/+$/, "");
}

/** The configured bridge URL (localStorage, else the default). */
export function getBridgeUrl(): string {
  if (typeof window === "undefined" || !window.localStorage) {
    return DEFAULT_BRIDGE_URL;
  }
  try {
    return normalizeBridgeUrl(
      window.localStorage.getItem(BRIDGE_URL_STORAGE_KEY)
    );
  } catch {
    return DEFAULT_BRIDGE_URL;
  }
}

/** Save a bridge URL (normalised) and return it. */
export function setBridgeUrl(raw: string): string {
  const url = normalizeBridgeUrl(raw);
  if (typeof window !== "undefined" && window.localStorage) {
    window.localStorage.setItem(BRIDGE_URL_STORAGE_KEY, url);
  }
  return url;
}

async function fetchBridge<T>(
  baseUrl: string,
  path: string,
  timeoutMs: number = BRIDGE_FETCH_TIMEOUT_MS
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let res: Response;
  try {
    res = await fetch(`${baseUrl}${path}`, { signal: controller.signal });
  } catch (err) {
    throw new BridgeOfflineError(
      `MT5 bridge unreachable at ${baseUrl} — is it running? ` +
        `(${err instanceof Error ? err.message : "fetch failed"})`
    );
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    let detail = `Bridge returned HTTP ${res.status}`;
    try {
      const body: unknown = await res.json();
      if (
        typeof body === "object" &&
        body !== null &&
        typeof (body as { detail?: unknown }).detail === "string"
      ) {
        detail = (body as { detail: string }).detail;
      }
    } catch {
      // Keep the generic message.
    }
    throw new BridgeError(detail, res.status);
  }
  return (await res.json()) as T;
}

// ----------------------------------------------------------------------
// Shape parsers (pure, tested). The bridge is the user's own machine,
// but a bad shape is still a bug, not data — throw, don't guess.
// ----------------------------------------------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function numberField(
  obj: Record<string, unknown>,
  field: string
): number {
  const value = obj[field];
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new BridgeError(`Bridge response: ${field} is not a number`, 0);
  }
  return value;
}

export function parseHealthResponse(data: unknown): MT5BridgeHealth {
  if (!isRecord(data) || typeof data.status !== "string") {
    throw new BridgeError("Bridge response: bad /health shape", 0);
  }
  const terminal = data.terminal;
  return {
    status: data.status,
    service: typeof data.service === "string" ? data.service : "",
    terminal_connected: data.terminal_connected === true,
    terminal:
      isRecord(terminal) &&
      typeof terminal.name === "string" &&
      typeof terminal.company === "string" &&
      typeof terminal.build === "number" &&
      typeof terminal.connected === "boolean"
        ? {
            name: terminal.name,
            company: terminal.company,
            build: terminal.build,
            connected: terminal.connected,
          }
        : null,
    error: typeof data.error === "string" ? data.error : null,
  };
}

export function parseCandlesResponse(
  data: unknown,
  timeframe: string
): MT5Candle[] {
  if (!isRecord(data) || !isRecord(data.candles)) {
    throw new BridgeError("Bridge response: bad /candles shape", 0);
  }
  const raw = (data.candles as Record<string, unknown>)[timeframe];
  if (!Array.isArray(raw)) {
    throw new BridgeError(
      `Bridge response: no candles for timeframe ${timeframe}`,
      0
    );
  }
  return raw.map((item) => {
    if (!isRecord(item) || typeof item.time !== "string") {
      throw new BridgeError("Bridge response: bad candle shape", 0);
    }
    return {
      time: item.time,
      open: numberField(item, "open"),
      high: numberField(item, "high"),
      low: numberField(item, "low"),
      close: numberField(item, "close"),
      tick_volume:
        typeof item.tick_volume === "number" ? item.tick_volume : null,
      real_volume:
        typeof item.real_volume === "number" ? item.real_volume : null,
    };
  });
}

export function parseAccountResponse(data: unknown): MT5Account {
  if (!isRecord(data)) {
    throw new BridgeError("Bridge response: bad /account shape", 0);
  }
  return {
    login: numberField(data, "login"),
    balance: numberField(data, "balance"),
    equity: numberField(data, "equity"),
    margin: numberField(data, "margin"),
    free_margin: numberField(data, "free_margin"),
    currency: typeof data.currency === "string" ? data.currency : "",
    server: typeof data.server === "string" ? data.server : "",
    company: typeof data.company === "string" ? data.company : "",
    leverage: numberField(data, "leverage"),
    name: typeof data.name === "string" ? data.name : "",
  };
}

export function parseSymbolResponse(data: unknown): MT5SymbolInfo {
  if (!isRecord(data)) {
    throw new BridgeError("Bridge response: bad /symbol shape", 0);
  }
  return {
    symbol: typeof data.symbol === "string" ? data.symbol : "",
    tick_value: numberField(data, "tick_value"),
    tick_size: numberField(data, "tick_size"),
    contract_size: numberField(data, "contract_size"),
    digits: numberField(data, "digits"),
    point: numberField(data, "point"),
    bid: numberField(data, "bid"),
    ask: numberField(data, "ask"),
    spread: numberField(data, "spread"),
  };
}

export function parsePositionsResponse(data: unknown): MT5Position[] {
  if (!isRecord(data) || !Array.isArray(data.positions)) {
    throw new BridgeError("Bridge response: bad /positions shape", 0);
  }
  return data.positions.map((item) => {
    if (!isRecord(item)) {
      throw new BridgeError("Bridge response: bad position shape", 0);
    }
    const type = item.type === "BUY" || item.type === "SELL" ? item.type : null;
    if (type === null) {
      throw new BridgeError("Bridge response: bad position type", 0);
    }
    return {
      ticket: numberField(item, "ticket"),
      symbol: typeof item.symbol === "string" ? item.symbol : "",
      type,
      volume: numberField(item, "volume"),
      price_open: numberField(item, "price_open"),
      price_current: numberField(item, "price_current"),
      sl: numberField(item, "sl"),
      tp: numberField(item, "tp"),
      profit: numberField(item, "profit"),
      swap: numberField(item, "swap"),
      comment: typeof item.comment === "string" ? item.comment : "",
    };
  });
}

// ----------------------------------------------------------------------
// Calls (all GET; the bridge has no write endpoints at all)
// ----------------------------------------------------------------------

export async function getBridgeHealth(
  baseUrl: string = getBridgeUrl()
): Promise<MT5BridgeHealth> {
  const data = await fetchBridge<unknown>(baseUrl, "/health");
  return parseHealthResponse(data);
}

/**
 * Candles for one timeframe, oldest first — the seam Features 8
 * (structure engine) and 12 (backtest) will use to read bridge
 * candles. Same field shape as the backend `Candle`.
 */
export async function getBridgeCandles(
  baseUrl: string,
  symbol: string,
  timeframe: string,
  count: number = 100
): Promise<MT5Candle[]> {
  const tf = timeframe.trim().toUpperCase();
  const data = await fetchBridge<unknown>(
    baseUrl,
    `/candles?symbol=${encodeURIComponent(
      symbol.trim().toUpperCase()
    )}&tfs=${encodeURIComponent(tf)}&count=${count}`
  );
  return parseCandlesResponse(data, tf);
}

export async function getBridgeAccount(
  baseUrl: string = getBridgeUrl()
): Promise<MT5Account> {
  const data = await fetchBridge<unknown>(baseUrl, "/account");
  return parseAccountResponse(data);
}

export async function getBridgeSymbol(
  baseUrl: string,
  symbol: string
): Promise<MT5SymbolInfo> {
  const data = await fetchBridge<unknown>(
    baseUrl,
    `/symbol?symbol=${encodeURIComponent(symbol.trim().toUpperCase())}`
  );
  return parseSymbolResponse(data);
}

export async function getBridgePositions(
  baseUrl: string = getBridgeUrl()
): Promise<MT5Position[]> {
  const data = await fetchBridge<unknown>(baseUrl, "/positions");
  return parsePositionsResponse(data);
}

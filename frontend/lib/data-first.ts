/**
 * Phase R4 data-first analysis types + plain-language labels.
 *
 * The backend fact layer outranks the AI reading; this module only
 * shapes what the UI shows: the screenshot-only banner, the fact
 * summary, and both readings when they conflict.
 */

export interface DataFirstConflict {
  code: string;
  material: boolean;
  message: string;
  engine?: unknown;
  ai?: unknown;
}

export interface DataFirst {
  mode: "data_backed" | "screenshot_only";
  reliability: string;
  banner: string | null;
  order_of_truth?: string[];
  facts: {
    source: string | null;
    symbol: string | null;
    timeframe: string | null;
    candle_count: number;
    candles_end: string | null;
    freshness: string;
    current_price: number | null;
    atr_14: number | null;
    bias: string | null;
  };
  conflicts: DataFirstConflict[];
  notes: { code: string; message: string }[];
  engine_reading: {
    bias: string | null;
    last_break: string | null;
    current_price: number | null;
    open_fvgs: number;
    unmitigated_order_blocks: number;
    sweeps: number;
  };
  ai_reading: {
    status: string;
    direction: string;
    narrative: string;
    entry: number | null;
    stop_loss: number | null;
    take_profits: number[];
  };
  screenshot_checklist: {
    passed: boolean;
    missing: string[];
    items: { item: string; passed: boolean; detail: string }[];
  } | null;
}

/** One-line fact summary: source, timeframe, candles, freshness. */
export function factSummary(dataFirst: DataFirst | undefined): string | null {
  if (!dataFirst) return null;
  if (dataFirst.mode === "screenshot_only") {
    return "No candle data — screenshot only.";
  }
  const f = dataFirst.facts;
  const source =
    f.source === "oanda"
      ? "OANDA candles"
      : f.source === "mt5_bridge"
        ? "MT5 bridge candles"
        : "Measured candles";
  return (
    `${source} · ${f.symbol ?? ""} ${f.timeframe ?? ""} · ` +
    `${f.candle_count} closed bars · bias ${f.bias ?? "neutral"} · ` +
    `freshness ${f.freshness}`
  );
}

export function hasConflicts(
  dataFirst: DataFirst | undefined
): dataFirst is DataFirst {
  return Boolean(dataFirst && dataFirst.conflicts.length > 0);
}

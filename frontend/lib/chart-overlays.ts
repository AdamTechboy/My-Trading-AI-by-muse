// Phase R6 — visual outcome chart overlays: pure mapping layer.
//
// Every price drawn on the cockpit chart comes from a measured
// engine fact (backend/structure.py output, carried verbatim in
// the analysis `structure` field, exact candles included) or from
// the validated trade levels — never from a model guessing pixels.
// This module turns those facts into chart primitives (candles,
// markers, price lines, boxes) plus a plain-language reason for
// each overlay, so the component only renders and the mapping is
// unit-tested without a browser.
//
// Screenshot-only analyses carry no structure: the model is empty
// and the UI shows the honest empty state instead of fake candles.

import { formatPrice } from "./price-format.ts";

export interface ChartCandleFact {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

export interface SwingFact {
  bar: number;
  time: string;
  price: number;
}

export interface BosChochFact {
  kind: string; // "BOS" | "CHoCH"
  direction: string; // "BUY" | "SELL"
  level: number;
  bar: number;
  time: string;
  close: number;
}

export interface ZoneFact {
  direction: string; // "bullish" | "bearish"
  low: number;
  high: number;
  bar: number;
  time: string;
  status: string;
  ce?: number;
  touches?: number;
  source_bar?: number;
}

export interface LiquidityFact {
  kind: string; // "equal_highs" | "equal_lows"
  level: number;
  bars: number[];
  count: number;
  status: string; // unswept | swept | broken
}

export interface StructureFacts {
  symbol: string;
  timeframe: string;
  candle_count: number;
  candles_start?: string;
  candles_end?: string;
  candles?: ChartCandleFact[];
  current_price?: number;
  bias: string;
  source?: string;
  swings?: { highs: SwingFact[]; lows: SwingFact[] };
  bos_choch?: BosChochFact[];
  sweeps?: { bar: number; time: string; level: number; direction: string }[];
  fair_value_gaps?: ZoneFact[];
  order_blocks?: ZoneFact[];
  liquidity_pools?: LiquidityFact[];
  dealing_range?: {
    low: number;
    high: number;
    low_bar: number;
    high_bar: number;
    equilibrium: number;
    current_price: number;
    position: string;
  } | null;
  fibonacci?: {
    direction: string;
    low: number;
    high: number;
    retracements: Record<string, number>;
    golden_pocket: [number, number];
    extensions: Record<string, number>;
    anchor?: { from: number; to: number; note: string };
  } | null;
}

export interface ChartLevels {
  entry: number;
  stop_loss: number;
  take_profit: number;
  take_profit_2?: number | null;
}

export interface ChartNewsEvent {
  name: string;
  currency: string;
  impact: string;
  starts_at_utc: string;
}

export interface ChartNews {
  status?: string;
  blackout_event?: ChartNewsEvent | null;
  upcoming_events?: ChartNewsEvent[];
}

export type OverlayKind =
  | "swing_high"
  | "swing_low"
  | "bos"
  | "choch"
  | "sweep"
  | "fvg"
  | "order_block"
  | "liquidity"
  | "premium"
  | "discount"
  | "equilibrium"
  | "fib"
  | "golden_pocket"
  | "entry"
  | "stop_loss"
  | "take_profit"
  | "risk_box"
  | "reward_box"
  | "news";

export interface OverlayItem {
  id: string;
  kind: OverlayKind;
  label: string;
  reason: string;
  color: string;
}

export interface ChartMarker extends OverlayItem {
  time: number; // epoch seconds
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown" | "circle" | "square";
  price: number | null;
}

export interface ChartPriceLine extends OverlayItem {
  price: number;
  lineStyle: "solid" | "dashed" | "dotted";
  lineWidth: 1 | 2;
}

export interface ChartBox extends OverlayItem {
  fromTime: number; // epoch seconds
  toTime: number | null; // null = extends to chart right edge
  low: number;
  high: number;
  fill: string; // translucent fill colour
}

export interface ChartCandle {
  time: number; // epoch seconds
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface ChartModel {
  hasCandles: boolean;
  candles: ChartCandle[];
  markers: ChartMarker[];
  priceLines: ChartPriceLine[];
  boxes: ChartBox[];
  /** Every overlay, for the reasons list + export. */
  items: OverlayItem[];
  /** Deterministic R:R from entry/stop/target, null without levels. */
  riskReward: number | null;
  /** Screen-reader / export summary of the key levels. */
  summary: string;
  sourceLabel: string;
}

export const CHART_COLORS = {
  buy: "#34d399",
  sell: "#fb7185",
  accent: "#22d3ee",
  wait: "#fbbf24",
  violet: "#c084fc",
  muted: "#8ba2ba",
  fib: "#67e8f9",
} as const;

/** TradingView Lightweight Charts attribution (licence requirement). */
export const CHART_ATTRIBUTION =
  "Chart by TradingView Lightweight Charts™";

export function sourceLabel(source?: string | null): string {
  if (source === "oanda") return "OANDA candles";
  if (source === "mt5_bridge") return "MT5 bridge candles";
  if (source === "simulated") return "Simulated candles";
  if (source === "feed") return "Server feed candles";
  return "Measured candles";
}

/** Parse a candle/fact time to epoch seconds; null when unreadable. */
export function toEpochSeconds(time: unknown): number | null {
  if (typeof time === "number" && Number.isFinite(time)) {
    // Seconds vs milliseconds: candle epochs are seconds.
    return time > 1e12 ? Math.floor(time / 1000) : Math.floor(time);
  }
  if (typeof time !== "string" || !time.trim()) return null;
  const raw = time.trim();
  // Backend candle times may lack a timezone ("2026-12-09T09:00");
  // treat them as UTC so ordering/spacing stays exact.
  const iso = /(?:Z|[+-]\d{2}:?\d{2})$/.test(raw) ? raw : `${raw}Z`;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : Math.floor(ms / 1000);
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** Exact candles, sorted + deduped; invalid bars dropped, never repaired. */
export function mapCandles(facts?: ChartCandleFact[] | null): ChartCandle[] {
  if (!Array.isArray(facts)) return [];
  const byTime = new Map<number, ChartCandle>();
  for (const fact of facts) {
    const time = toEpochSeconds(fact?.time);
    if (
      time === null ||
      !finite(fact.open) ||
      !finite(fact.high) ||
      !finite(fact.low) ||
      !finite(fact.close) ||
      fact.high < Math.max(fact.open, fact.close) ||
      fact.low > Math.min(fact.open, fact.close)
    ) {
      continue;
    }
    byTime.set(time, {
      time,
      open: fact.open,
      high: fact.high,
      low: fact.low,
      close: fact.close,
    });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

/** Deterministic R:R; null when levels are missing or degenerate. */
export function riskRewardOf(levels?: ChartLevels | null): number | null {
  if (!levels) return null;
  const risk = Math.abs(levels.entry - levels.stop_loss);
  const reward = Math.abs(levels.take_profit - levels.entry);
  if (!finite(risk) || !finite(reward) || risk <= 0) return null;
  return Math.round((reward / risk) * 100) / 100;
}

export interface ChartModelInput {
  structure?: StructureFacts | null;
  levels?: ChartLevels | null;
  news?: ChartNews | null;
  instrument?: string | null;
  source?: string | null;
}

const MAX_SWING_MARKERS = 14;
const MAX_ZONE_BOXES = 12;

/**
 * Build the full overlay model from engine facts. Overlay prices
 * are copied from fact fields only; reasons are short and name the
 * measured value so a tap explains itself.
 */
export function buildChartModel(input: ChartModelInput): ChartModel {
  const structure = input.structure ?? null;
  const instrument = input.instrument ?? structure?.symbol ?? null;
  const fmt = (price: number) => formatPrice(price, instrument);
  const candles = mapCandles(structure?.candles);
  const hasCandles = candles.length >= 3;
  const markers: ChartMarker[] = [];
  const priceLines: ChartPriceLine[] = [];
  const boxes: ChartBox[] = [];
  const items: OverlayItem[] = [];
  const add = <T extends OverlayItem>(list: T[], item: T): T => {
    list.push(item);
    items.push({
      id: item.id,
      kind: item.kind,
      label: item.label,
      reason: item.reason,
      color: item.color,
    });
    return item;
  };

  if (!hasCandles || !structure) {
    return {
      hasCandles: false,
      candles: [],
      markers,
      priceLines,
      boxes,
      items,
      riskReward: riskRewardOf(input.levels),
      summary: "No candle data — screenshot-only. No chart drawn.",
      sourceLabel: sourceLabel(input.source ?? structure?.source),
    };
  }

  const firstTime = candles[0].time;
  const lastTime = candles[candles.length - 1].time;
  const barTime = (bar: number, time?: string): number | null =>
    toEpochSeconds(time) ?? candles[bar]?.time ?? null;

  // --- swings ------------------------------------------------------
  const swingHighs = (structure.swings?.highs ?? []).slice(-MAX_SWING_MARKERS);
  const swingLows = (structure.swings?.lows ?? []).slice(-MAX_SWING_MARKERS);
  swingHighs.forEach((swing, i) => {
    const time = barTime(swing.bar, swing.time);
    if (time === null || !finite(swing.price)) return;
    add(markers, {
      id: `swing-high-${swing.bar}-${i}`,
      kind: "swing_high",
      label: `Swing high ${fmt(swing.price)}`,
      reason: `Confirmed swing high at ${fmt(swing.price)} (bar ${swing.bar}).`,
      color: CHART_COLORS.sell,
      time,
      position: "aboveBar",
      shape: "circle",
      price: swing.price,
    });
  });
  swingLows.forEach((swing, i) => {
    const time = barTime(swing.bar, swing.time);
    if (time === null || !finite(swing.price)) return;
    add(markers, {
      id: `swing-low-${swing.bar}-${i}`,
      kind: "swing_low",
      label: `Swing low ${fmt(swing.price)}`,
      reason: `Confirmed swing low at ${fmt(swing.price)} (bar ${swing.bar}).`,
      color: CHART_COLORS.buy,
      time,
      position: "belowBar",
      shape: "circle",
      price: swing.price,
    });
  });

  // --- BOS / CHoCH ---------------------------------------------------
  (structure.bos_choch ?? []).forEach((event, i) => {
    const time = barTime(event.bar, event.time);
    if (time === null || !finite(event.level)) return;
    const buy = event.direction === "BUY";
    const kind = event.kind === "CHoCH" ? "choch" : "bos";
    add(markers, {
      id: `${kind}-${event.bar}-${i}`,
      kind,
      label: `${event.kind} ${buy ? "up" : "down"} ${fmt(event.level)}`,
      reason:
        `${event.kind} ${buy ? "bullish" : "bearish"}: body closed at ` +
        `${fmt(event.close)} beyond ${fmt(event.level)} (bar ${event.bar}).`,
      color: buy ? CHART_COLORS.buy : CHART_COLORS.sell,
      time,
      position: buy ? "belowBar" : "aboveBar",
      shape: buy ? "arrowUp" : "arrowDown",
      price: event.level,
    });
  });

  // --- liquidity sweeps ---------------------------------------------
  (structure.sweeps ?? []).forEach((sweep, i) => {
    const time = barTime(sweep.bar, sweep.time);
    if (time === null || !finite(sweep.level)) return;
    add(markers, {
      id: `sweep-${sweep.bar}-${i}`,
      kind: "sweep",
      label: `Sweep ${fmt(sweep.level)}`,
      reason: `Liquidity swept at ${fmt(sweep.level)} (bar ${sweep.bar}), closed back inside.`,
      color: CHART_COLORS.wait,
      time,
      position: sweep.direction === "BUY" ? "belowBar" : "aboveBar",
      shape: "square",
      price: sweep.level,
    });
  });

  // --- FVG + order-block boxes ---------------------------------------
  const zoneBox = (
    zone: ZoneFact,
    kind: "fvg" | "order_block",
    i: number,
  ) => {
    const from = barTime(zone.bar, zone.time);
    if (from === null || !finite(zone.low) || !finite(zone.high)) return;
    const bullish = zone.direction === "bullish";
    const name = kind === "fvg" ? "FVG" : "Order block";
    add(boxes, {
      id: `${kind}-${zone.bar}-${i}`,
      kind,
      label: `${bullish ? "Bullish" : "Bearish"} ${name} ${fmt(zone.low)}–${fmt(zone.high)}`,
      reason:
        `${bullish ? "Bullish" : "Bearish"} ${name.toLowerCase()} ` +
        `${fmt(zone.low)}–${fmt(zone.high)}, status ${zone.status}` +
        (kind === "fvg" && finite(zone.ce)
          ? `, CE ${fmt(zone.ce)}`
          : "") +
        (kind === "order_block" && typeof zone.touches === "number"
          ? `, ${zone.touches} touch${zone.touches === 1 ? "" : "es"}`
          : "") +
        ` (bar ${zone.bar}).`,
      color: bullish ? CHART_COLORS.buy : CHART_COLORS.sell,
      fromTime: from,
      toTime: null,
      low: Math.min(zone.low, zone.high),
      high: Math.max(zone.low, zone.high),
      fill: bullish ? "rgba(52,211,153,0.13)" : "rgba(251,113,133,0.13)",
    });
  };
  (structure.fair_value_gaps ?? [])
    .slice(-MAX_ZONE_BOXES)
    .forEach((zone, i) => zoneBox(zone, "fvg", i));
  (structure.order_blocks ?? [])
    .slice(-MAX_ZONE_BOXES)
    .forEach((zone, i) => zoneBox(zone, "order_block", i));

  // --- liquidity lines -------------------------------------------------
  (structure.liquidity_pools ?? []).forEach((pool, i) => {
    if (!finite(pool.level)) return;
    const highs = pool.kind === "equal_highs";
    add(priceLines, {
      id: `liquidity-${i}`,
      kind: "liquidity",
      label: `${highs ? "Equal highs" : "Equal lows"} ${fmt(pool.level)}`,
      reason:
        `${pool.count} equal ${highs ? "highs" : "lows"} at ` +
        `${fmt(pool.level)} — liquidity pool, ${pool.status}.`,
      color: CHART_COLORS.wait,
      price: pool.level,
      lineStyle: pool.status === "unswept" ? "dashed" : "dotted",
      lineWidth: 1,
    });
  });

  // --- premium / discount ----------------------------------------------
  const range = structure.dealing_range;
  if (range && finite(range.low) && finite(range.high) && range.high > range.low) {
    add(boxes, {
      id: "premium-zone",
      kind: "premium",
      label: `Premium ${fmt(range.equilibrium)}–${fmt(range.high)}`,
      reason: `Premium half of the dealing range. Price now: ${range.position}. Selling zone, not buying.`,
      color: CHART_COLORS.sell,
      fromTime: firstTime,
      toTime: null,
      low: range.equilibrium,
      high: range.high,
      fill: "rgba(251,113,133,0.06)",
    });
    add(boxes, {
      id: "discount-zone",
      kind: "discount",
      label: `Discount ${fmt(range.low)}–${fmt(range.equilibrium)}`,
      reason: `Discount half of the dealing range. Price now: ${range.position}. Buying zone, not selling.`,
      color: CHART_COLORS.buy,
      fromTime: firstTime,
      toTime: null,
      low: range.low,
      high: range.equilibrium,
      fill: "rgba(52,211,153,0.06)",
    });
    add(priceLines, {
      id: "equilibrium",
      kind: "equilibrium",
      label: `Equilibrium ${fmt(range.equilibrium)}`,
      reason: `50% of dealing range ${fmt(range.low)}–${fmt(range.high)}.`,
      color: CHART_COLORS.muted,
      price: range.equilibrium,
      lineStyle: "dotted",
      lineWidth: 1,
    });
  }

  // --- anchored fib ------------------------------------------------------
  const fib = structure.fibonacci;
  if (fib) {
    const anchorNote = ""; // anchor detail lives in the fact layer; keep reasons short
    for (const [ratio, price] of Object.entries(fib.retracements ?? {})) {
      if (!finite(price)) continue;
      add(priceLines, {
        id: `fib-${ratio}`,
        kind: "fib",
        label: `Fib ${ratio} ${fmt(price)}`,
        reason: `Fib ${ratio} retracement at ${fmt(price)} of swing ${fmt(fib.low)}–${fmt(fib.high)}.${anchorNote}`,
        color: CHART_COLORS.fib,
        price,
        lineStyle: "dotted",
        lineWidth: 1,
      });
    }
    for (const [ratio, price] of Object.entries(fib.extensions ?? {})) {
      if (!finite(price)) continue;
      add(priceLines, {
        id: `fib-ext-${ratio}`,
        kind: "fib",
        label: `Fib ext ${ratio} ${fmt(price)}`,
        reason: `Fib extension ${ratio} at ${fmt(price)} of swing ${fmt(fib.low)}–${fmt(fib.high)}.${anchorNote}`,
        color: CHART_COLORS.violet,
        price,
        lineStyle: "dotted",
        lineWidth: 1,
      });
    }
    const [pocketLow, pocketHigh] = fib.golden_pocket ?? [];
    if (finite(pocketLow) && finite(pocketHigh)) {
      add(boxes, {
        id: "golden-pocket",
        kind: "golden_pocket",
        label: `Golden pocket ${fmt(pocketLow)}–${fmt(pocketHigh)}`,
        reason: `Golden pocket (0.618–0.65) ${fmt(pocketLow)}–${fmt(pocketHigh)}.${anchorNote}`,
        color: CHART_COLORS.wait,
        fromTime: firstTime,
        toTime: null,
        low: Math.min(pocketLow, pocketHigh),
        high: Math.max(pocketLow, pocketHigh),
        fill: "rgba(251,191,36,0.10)",
      });
    }
  }

  // --- entry / SL / TP + R:R box -----------------------------------------
  const levels = input.levels ?? null;
  const rr = riskRewardOf(levels);
  if (levels && finite(levels.entry)) {
    add(priceLines, {
      id: "entry",
      kind: "entry",
      label: `Entry ${fmt(levels.entry)}`,
      reason: `Validated entry ${fmt(levels.entry)}.`,
      color: CHART_COLORS.accent,
      price: levels.entry,
      lineStyle: "solid",
      lineWidth: 2,
    });
    if (finite(levels.stop_loss)) {
      add(priceLines, {
        id: "stop-loss",
        kind: "stop_loss",
        label: `Stop loss ${fmt(levels.stop_loss)}`,
        reason: `Validated stop loss ${fmt(levels.stop_loss)}.`,
        color: CHART_COLORS.sell,
        price: levels.stop_loss,
        lineStyle: "solid",
        lineWidth: 2,
      });
      add(boxes, {
        id: "risk-box",
        kind: "risk_box",
        label: `Risk ${fmt(Math.min(levels.entry, levels.stop_loss))}–${fmt(Math.max(levels.entry, levels.stop_loss))}`,
        reason: `Risk zone entry ${fmt(levels.entry)} to stop ${fmt(levels.stop_loss)}${rr !== null ? `, R:R 1:${rr}` : ""}.`,
        color: CHART_COLORS.sell,
        fromTime: lastTime,
        toTime: null,
        low: Math.min(levels.entry, levels.stop_loss),
        high: Math.max(levels.entry, levels.stop_loss),
        fill: "rgba(251,113,133,0.16)",
      });
    }
    if (finite(levels.take_profit)) {
      add(priceLines, {
        id: "take-profit",
        kind: "take_profit",
        label: `Take profit ${fmt(levels.take_profit)}`,
        reason: `Validated take profit ${fmt(levels.take_profit)}${rr !== null ? `, R:R 1:${rr}` : ""}.`,
        color: CHART_COLORS.buy,
        price: levels.take_profit,
        lineStyle: "solid",
        lineWidth: 2,
      });
      add(boxes, {
        id: "reward-box",
        kind: "reward_box",
        label: `Reward ${fmt(Math.min(levels.entry, levels.take_profit))}–${fmt(Math.max(levels.entry, levels.take_profit))}`,
        reason: `Reward zone entry ${fmt(levels.entry)} to target ${fmt(levels.take_profit)}${rr !== null ? `, R:R 1:${rr}` : ""}.`,
        color: CHART_COLORS.buy,
        fromTime: lastTime,
        toTime: null,
        low: Math.min(levels.entry, levels.take_profit),
        high: Math.max(levels.entry, levels.take_profit),
        fill: "rgba(52,211,153,0.16)",
      });
    }
    if (finite(levels.take_profit_2)) {
      add(priceLines, {
        id: "take-profit-2",
        kind: "take_profit",
        label: `Take profit 2 ${fmt(levels.take_profit_2 as number)}`,
        reason: `Validated take profit 2 ${fmt(levels.take_profit_2 as number)}.`,
        color: CHART_COLORS.buy,
        price: levels.take_profit_2 as number,
        lineStyle: "dashed",
        lineWidth: 1,
      });
    }
  }

  // --- news markers --------------------------------------------------------
  const newsEvents: ChartNewsEvent[] = [];
  if (input.news?.blackout_event) newsEvents.push(input.news.blackout_event);
  for (const event of input.news?.upcoming_events ?? []) {
    if (!newsEvents.some((e) => e.starts_at_utc === event.starts_at_utc && e.name === event.name)) {
      newsEvents.push(event);
    }
  }
  newsEvents.slice(0, 8).forEach((event, i) => {
    const time = toEpochSeconds(event.starts_at_utc);
    if (time === null) return;
    // Markers only render inside the candle range; future events
    // still join the reasons list/export via items.
    const inRange = time >= firstTime && time <= lastTime;
    const item: ChartMarker = {
      id: `news-${i}`,
      kind: "news",
      label: `News ${event.currency} ${event.name}`,
      reason: `${event.impact} impact ${event.currency} ${event.name} at ${event.starts_at_utc}.`,
      color: CHART_COLORS.wait,
      time,
      position: "aboveBar",
      shape: "square",
      price: null,
    };
    if (inRange) {
      add(markers, item);
    } else {
      items.push({
        id: item.id,
        kind: item.kind,
        label: item.label,
        reason: item.reason,
        color: item.color,
      });
    }
  });

  markers.sort((a, b) => a.time - b.time);

  const summaryParts = [
    `${structure.symbol} ${structure.timeframe}, ${candles.length} bars, bias ${structure.bias}.`,
  ];
  if (finite(structure.current_price)) {
    summaryParts.push(`Last close ${fmt(structure.current_price)}.`);
  }
  if (levels && finite(levels.entry)) {
    summaryParts.push(
      `Entry ${fmt(levels.entry)}, stop ${fmt(levels.stop_loss)}, target ${fmt(levels.take_profit)}${rr !== null ? `, R:R 1:${rr}` : ""}.`,
    );
  }
  if (range) summaryParts.push(`Price in ${range.position}.`);

  return {
    hasCandles: true,
    candles,
    markers,
    priceLines,
    boxes,
    items,
    riskReward: rr,
    summary: summaryParts.join(" "),
    sourceLabel: sourceLabel(input.source ?? structure.source),
  };
}

/** Reasons block printed under the chart in the PNG export. */
export function exportReasonLines(model: ChartModel, title: string): string[] {
  const lines = [title, model.summary];
  for (const item of model.items) {
    lines.push(`• ${item.label} — ${item.reason}`);
  }
  lines.push(CHART_ATTRIBUTION);
  return lines;
}

/** Wrap one export line to a max character width (canvas text). */
export function wrapLine(line: string, maxChars: number): string[] {
  if (line.length <= maxChars) return [line];
  const words = line.split(/\s+/);
  const out: string[] = [];
  let current = "";
  for (const word of words) {
    if (current && current.length + 1 + word.length > maxChars) {
      out.push(current);
      current = word;
    } else {
      current = current ? `${current} ${word}` : word;
    }
  }
  if (current) out.push(current);
  return out;
}

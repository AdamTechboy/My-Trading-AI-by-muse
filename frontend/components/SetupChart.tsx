"use client";

// Phase R6 — visual outcome chart (cockpit Analyse + Live).
//
// Candles + overlays come only from measured engine facts
// (lib/chart-overlays.ts maps them; prices are never model pixel
// guesses). TradingView Lightweight Charts is dynamically imported
// client-only so it stays out of the initial bundle; attribution
// logo stays on and the attribution line prints under the chart
// and in every PNG export. Screenshot-only = honest empty state,
// never fake candles. Tap a marker, line, box or overlay chip to
// read its reason.

import { useEffect, useMemo, useRef, useState } from "react";
import type {
  IChartApi,
  ISeriesApi,
  UTCTimestamp,
} from "lightweight-charts";

import {
  buildChartModel,
  CHART_ATTRIBUTION,
  exportReasonLines,
  wrapLine,
  type ChartBox,
  type ChartLevels,
  type ChartNews,
  type OverlayItem,
  type StructureFacts,
} from "../lib/chart-overlays";
import { formatPrice } from "../lib/price-format";

export interface SetupChartProps {
  structure?: StructureFacts | null;
  levels?: ChartLevels | null;
  news?: ChartNews | null;
  instrument?: string | null;
  source?: string | null;
  /**
   * Theme overrides. Default: read the app CSS variables
   * (--surface/--muted/--line/--buy/--sell) at chart creation, so
   * the coming dark/light toggle only flips variables. Dark values
   * below are fallbacks when a variable is missing.
   */
  theme?: Partial<ChartTheme>;
}

export interface ChartTheme {
  background: string;
  text: string;
  grid: string;
  border: string;
  up: string;
  down: string;
}

const DARK_THEME: ChartTheme = {
  background: "#0a1220",
  text: "#a9bccd",
  grid: "rgba(125,170,220,0.08)",
  border: "rgba(125,170,220,0.25)",
  up: "#34d399",
  down: "#fb7185",
};

function resolveTheme(
  element: HTMLElement,
  overrides?: Partial<ChartTheme>,
): ChartTheme {
  const styles = getComputedStyle(element);
  const variable = (name: string, fallback: string) =>
    styles.getPropertyValue(name).trim() || fallback;
  return {
    background: variable("--surface", DARK_THEME.background),
    text: variable("--muted", DARK_THEME.text),
    grid: variable("--line", DARK_THEME.grid),
    border: variable("--line-strong", DARK_THEME.border),
    up: variable("--buy", DARK_THEME.up),
    down: variable("--sell", DARK_THEME.down),
    ...overrides,
  };
}

interface BoxRect {
  id: string;
  left: number;
  top: number;
  width: number;
  height: number;
}

const NON_TAP_BOXES = new Set(["premium", "discount", "golden_pocket"]);

export default function SetupChart(props: SetupChartProps) {
  const model = useMemo(
    () =>
      buildChartModel({
        structure: props.structure,
        levels: props.levels,
        news: props.news,
        instrument: props.instrument,
        source: props.source,
      }),
    [props.structure, props.levels, props.news, props.instrument, props.source],
  );
  const [selected, setSelected] = useState<OverlayItem | null>(null);
  const [rects, setRects] = useState<BoxRect[]>([]);
  const [exportError, setExportError] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const modelKeyRef = useRef<string>("");
  const modelRef = useRef(model);
  modelRef.current = model;
  const themeRef = useRef<ChartTheme>(DARK_THEME);
  const [themeTick, setThemeTick] = useState(0);

  // Dark/light toggle (next step) flips CSS variables / data-theme;
  // re-read them and rebuild the chart when that happens.
  useEffect(() => {
    const observer = new MutationObserver(() => {
      modelKeyRef.current = "";
      setThemeTick((tick) => tick + 1);
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "class", "style"],
    });
    return () => observer.disconnect();
  }, []);

  const title = props.structure
    ? `${props.structure.symbol} ${props.structure.timeframe}`
    : (props.instrument ?? "Setup");

  useEffect(() => {
    if (!model.hasCandles || !containerRef.current) return;
    const key = JSON.stringify(model);
    if (key === modelKeyRef.current && chartRef.current) return;
    modelKeyRef.current = key;
    let cancelled = false;
    let cleanup: (() => void) | null = null;

    void (async () => {
      const lc = await import("lightweight-charts");
      if (cancelled || !containerRef.current) return;
      const container = containerRef.current;
      const theme = resolveTheme(container, props.theme);
      themeRef.current = theme;
      chartRef.current?.remove();
      const chart = lc.createChart(container, {
        autoSize: true,
        layout: {
          background: { color: theme.background },
          textColor: theme.text,
          fontFamily: "ui-sans-serif, system-ui, sans-serif",
          fontSize: 11,
          // Licence: attribution logo stays visible.
          attributionLogo: true,
        },
        grid: {
          vertLines: { color: theme.grid },
          horzLines: { color: theme.grid },
        },
        localization: {
          priceFormatter: (price: number) =>
            formatPrice(price, props.instrument ?? props.structure?.symbol),
        },
        timeScale: { timeVisible: true, secondsVisible: false },
        rightPriceScale: { borderColor: theme.border },
        crosshair: { mode: lc.CrosshairMode.Normal },
      });
      chartRef.current = chart;
      const series: ISeriesApi<"Candlestick"> = chart.addSeries(
        lc.CandlestickSeries,
        {
          upColor: theme.up,
          downColor: theme.down,
          borderUpColor: theme.up,
          borderDownColor: theme.down,
          wickUpColor: theme.up,
          wickDownColor: theme.down,
          priceFormat: {
            type: "custom",
            minMove: 0.00001,
            formatter: (price: number) =>
              formatPrice(price, props.instrument ?? props.structure?.symbol),
          },
        },
      );
      series.setData(
        model.candles.map((candle) => ({
          ...candle,
          time: candle.time as UTCTimestamp,
        })),
      );
      lc.createSeriesMarkers(
        series,
        model.markers.map((marker) => ({
          id: marker.id,
          time: marker.time as UTCTimestamp,
          position: marker.position,
          shape: marker.shape,
          color: marker.color,
          text:
            marker.kind === "bos" || marker.kind === "choch"
              ? marker.label.split(" ").slice(0, 2).join(" ")
              : marker.kind === "news"
                ? "News"
                : undefined,
          size: marker.kind === "bos" || marker.kind === "choch" ? 1.4 : 1,
        })),
      );
      for (const line of model.priceLines) {
        series.createPriceLine({
          id: line.id,
          price: line.price,
          color: line.color,
          lineWidth: line.lineWidth,
          lineStyle:
            line.lineStyle === "solid"
              ? lc.LineStyle.Solid
              : line.lineStyle === "dashed"
                ? lc.LineStyle.Dashed
                : lc.LineStyle.Dotted,
          axisLabelVisible: ["entry", "stop_loss", "take_profit", "liquidity", "equilibrium"].includes(line.kind),
          title: line.label.split(" ").slice(0, -1).join(" ") || line.label,
        });
      }
      // Last ~60 bars + right offset so risk/reward boxes show.
      chart.timeScale().setVisibleLogicalRange({
        from: Math.max(0, model.candles.length - 60),
        to: model.candles.length + 10,
      });

      const updateRects = () => {
        const width = container.clientWidth;
        const priceScaleWidth = chart.priceScale("right").width();
        const next: BoxRect[] = [];
        for (const box of model.boxes) {
          const x1 = chart
            .timeScale()
            .timeToCoordinate(box.fromTime as UTCTimestamp);
          const x2 =
            box.toTime === null
              ? width - priceScaleWidth
              : chart.timeScale().timeToCoordinate(box.toTime as UTCTimestamp);
          const yHigh = series.priceToCoordinate(box.high);
          const yLow = series.priceToCoordinate(box.low);
          if (x1 === null || x2 === null || yHigh === null || yLow === null) {
            continue;
          }
          next.push({
            id: box.id,
            left: Math.min(x1, x2),
            top: Math.min(yHigh, yLow),
            width: Math.max(6, Math.abs(x2 - x1)),
            height: Math.max(4, Math.abs(yLow - yHigh)),
          });
        }
        setRects(next);
      };
      const raf = requestAnimationFrame(updateRects);
      chart.timeScale().subscribeVisibleLogicalRangeChange(updateRects);
      const observer = new ResizeObserver(updateRects);
      observer.observe(container);

      const onClick = (param: { hoveredObjectId?: unknown }) => {
        const id =
          typeof param.hoveredObjectId === "string"
            ? param.hoveredObjectId
            : null;
        if (!id) return;
        const item = modelRef.current.items.find((i) => i.id === id);
        if (item) setSelected(item);
      };
      chart.subscribeClick(onClick);

      cleanup = () => {
        cancelAnimationFrame(raf);
        observer.disconnect();
        chart.timeScale().unsubscribeVisibleLogicalRangeChange(updateRects);
        chart.unsubscribeClick(onClick);
        chart.remove();
        if (chartRef.current === chart) chartRef.current = null;
        modelKeyRef.current = "";
      };
    })();

    return () => {
      cancelled = true;
      cleanup?.();
    };
    // model identity is guarded by modelKeyRef content key above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, themeTick, props.theme]);

  async function exportPng() {
    setExportError(null);
    const chart = chartRef.current;
    const container = containerRef.current;
    if (!chart || !container) {
      setExportError("Chart not ready yet.");
      return;
    }
    try {
      const shot = chart.takeScreenshot(true);
      const scaleX = shot.width / Math.max(1, container.clientWidth);
      const scaleY = shot.height / Math.max(1, container.clientHeight);
      const lines = exportReasonLines(model, `${title} — ${model.sourceLabel}`);
      const fontSize = Math.max(13, Math.round(shot.width / 58));
      const lineHeight = Math.round(fontSize * 1.45);
      const maxChars = Math.max(
        40,
        Math.floor(shot.width / (fontSize * 0.52)),
      );
      const wrapped = lines.flatMap((line) => wrapLine(line, maxChars));
      const textHeight = wrapped.length * lineHeight + fontSize * 2;
      const canvas = document.createElement("canvas");
      canvas.width = shot.width;
      canvas.height = shot.height + textHeight;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("Canvas unavailable");
      ctx.fillStyle = themeRef.current.background;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(shot, 0, 0);
      // Boxes are HTML overlays on screen; draw them into the
      // export at the same coordinates so prices match the screen.
      const rectById = new Map(rects.map((r) => [r.id, r]));
      for (const box of model.boxes as ChartBox[]) {
        const rect = rectById.get(box.id);
        if (!rect) continue;
        ctx.fillStyle = box.fill;
        ctx.strokeStyle = box.color;
        ctx.lineWidth = Math.max(1, scaleX);
        ctx.setLineDash([5 * scaleX, 4 * scaleX]);
        ctx.fillRect(
          rect.left * scaleX,
          rect.top * scaleY,
          rect.width * scaleX,
          rect.height * scaleY,
        );
        ctx.strokeRect(
          rect.left * scaleX,
          rect.top * scaleY,
          rect.width * scaleX,
          rect.height * scaleY,
        );
      }
      ctx.setLineDash([]);
      ctx.fillStyle = themeRef.current.text;
      ctx.font = `${fontSize}px ui-sans-serif, system-ui, sans-serif`;
      wrapped.forEach((line, i) => {
        ctx.fillText(
          line,
          fontSize,
          shot.height + fontSize * 1.6 + i * lineHeight,
        );
      });
      const blob = await new Promise<Blob | null>((resolve) =>
        canvas.toBlob(resolve, "image/png"),
      );
      if (!blob) throw new Error("PNG export failed");
      const filename = `setup-${title.replace(/[^A-Za-z0-9]+/g, "-")}.png`;
      const file = new File([blob], filename, { type: "image/png" });
      if (
        typeof navigator !== "undefined" &&
        "canShare" in navigator &&
        navigator.canShare({ files: [file] })
      ) {
        await navigator.share({ files: [file], title });
        return;
      }
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return;
      setExportError(
        err instanceof Error ? err.message : "PNG export failed",
      );
    }
  }

  if (!model.hasCandles) {
    return (
      <div className="setup-chart setup-chart-empty" role="note">
        <strong>No candle data — screenshot-only</strong>
        <span>Chart needs measured candles. Nothing drawn from the screenshot.</span>
      </div>
    );
  }

  const boxById = new Map(model.boxes.map((b) => [b.id, b]));

  return (
    <section className="setup-chart" aria-label={`Setup chart ${title}`}>
      <div className="setup-chart-head">
        <span>
          <strong>{title}</strong> · {model.sourceLabel} ·{" "}
          {model.candles.length} bars
          {model.riskReward !== null ? ` · R:R 1:${model.riskReward}` : ""}
        </span>
        <button type="button" className="chip-link" onClick={exportPng}>
          Export PNG
        </button>
      </div>
      <p className="sr-only">{model.summary}</p>
      <div className="setup-chart-stage">
        <div ref={containerRef} className="setup-chart-canvas" />
        {rects.map((rect) => {
          const box = boxById.get(rect.id);
          if (!box) return null;
          const tappable = !NON_TAP_BOXES.has(box.kind);
          return (
            <button
              key={rect.id}
              type="button"
              aria-label={box.label}
              title={box.label}
              disabled={!tappable}
              onClick={() => setSelected(box)}
              className="setup-chart-box"
              style={{
                left: rect.left,
                top: rect.top,
                width: rect.width,
                height: Math.max(rect.height, tappable ? 18 : rect.height),
                background: box.fill,
                borderColor: box.color,
                pointerEvents: tappable ? "auto" : "none",
              }}
            >
              {tappable && rect.width > 64 ? (
                <span style={{ color: box.color }}>
                  {box.kind === "fvg"
                    ? "FVG"
                    : box.kind === "order_block"
                      ? "OB"
                      : box.kind === "risk_box"
                        ? "Risk"
                        : box.kind === "reward_box"
                          ? "Reward"
                          : ""}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
      {selected ? (
        <div className="setup-chart-reason" role="status">
          <span>
            <strong style={{ color: selected.color }}>{selected.label}</strong>
            {" — "}
            {selected.reason}
          </span>
          <button
            type="button"
            className="chip-link"
            onClick={() => setSelected(null)}
            aria-label="Close overlay reason"
          >
            ✕
          </button>
        </div>
      ) : (
        <p className="setup-chart-hint">Tap a marker, line or box for its reason.</p>
      )}
      <div className="setup-chart-chips" aria-label="Chart overlays">
        {model.items.map((item) => (
          <button
            key={item.id}
            type="button"
            className="setup-chart-chip"
            style={{ borderColor: item.color, color: item.color }}
            onClick={() => setSelected(item)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {exportError && (
        <p className="alert alert-warning" role="alert">
          Export failed — {exportError}
        </p>
      )}
      <p className="setup-chart-attribution">{CHART_ATTRIBUTION}</p>
    </section>
  );
}

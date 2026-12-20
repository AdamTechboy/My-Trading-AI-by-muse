# Chart overlays (Phase R6)

The cockpit setup chart (Analyse result + Live session) renders
the analysed setup with TradingView Lightweight Charts™
(attribution logo on, attribution line under the chart and in
every export).

## Prices come only from engines

- `backend/structure.py:analyse_structure` now carries the exact
  `candles` it measured (additive field, volume only when the
  source carried it). The chart draws those bars and nothing else.
- Overlays map from measured facts in
  `frontend/lib/chart-overlays.ts` (pure, unit-tested): swing
  highs/lows, BOS/CHoCH markers, liquidity sweeps, FVG and
  order-block boxes, equal-highs/lows liquidity lines,
  premium/discount shading + equilibrium, anchored Fibonacci
  retracements/extensions + golden pocket, validated
  entry/stop-loss/take-profit lines with risk/reward boxes and
  deterministic R:R, and news-event markers when calendar data
  exists (blackout + upcoming; future events join the reasons
  list, markers render inside the candle range).
- Entry/SL/TP are the validated levels only. Model-drawn zones,
  `levels_to_draw` and fib anchors from vision are **not** drawn —
  no price on the chart comes from a model guessing pixels.
- Screenshot-only analysis has no candles: honest empty state
  "No candle data — screenshot-only", never fake candles. There is
  no annotated-screenshot feature in the app, so nothing is
  labelled approximate; the screenshot itself is never drawn on.

## Interaction

- Tap/click a marker, price line or box — or its chip in the
  overlay strip — to read its short reason (measured value named).
- Export PNG: chart screenshot + boxes composited at the same
  coordinates + every overlay reason listed under the chart +
  attribution. Shares via Web Share when the phone supports file
  sharing, otherwise downloads.
- Screen readers get a text summary of symbol/timeframe/bars/
  bias/last close/entry/stop/target/R:R/position.

## Performance and theme

- `lightweight-charts` is dynamically imported client-only
  (lazy chunk, not in cockpit first-load JS); resize via
  autoSize + ResizeObserver; bottom nav/sticky controls are
  outside the chart stage.
- Theme-aware for the dark/light/system toggle (built and live, head 75bcb159): chart colours are
  read from CSS variables (`--surface`, `--muted`, `--line`,
  `--line-strong`, `--buy`, `--sell`) with dark fallbacks, an
  optional `theme` prop overrides, and a `data-theme`/class change
  on `<html>` rebuilds the chart. The toggle itself is a separate
  step after R6 — flipping variables is all it needs.
- Live session chart source order: latest frame structure, else
  the worker-persisted structure (survives tab closure), levels
  from frame → open trade → session levels. Simulated sessions
  are labelled "Simulated candles".

## Limits

- Production feed/calendar are unconfigured and OpenAI credits
  are exhausted, so live proof awaits keys/credits; mapping is
  fixture-tested and screenshot-proven with engine-shaped data.
- News markers need calendar data; none in production today.

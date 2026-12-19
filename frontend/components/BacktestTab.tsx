"use client";

import { formatPrice } from "../lib/price-format";

import { useCallback, useEffect, useState } from "react";
import {
  getBacktest,
  listBacktests,
  listStrategies,
  runBacktest,
  type BacktestRun,
  type TradingPlan,
} from "../lib/api";
import {
  getBridgeCandles,
  getBridgeUrl,
  isBridgeOfflineError,
} from "../lib/mt5-bridge";

const inputStyle: React.CSSProperties = {
  width: "100%",
  padding: "8px",
  boxSizing: "border-box",
  fontSize: 15,
};

const labelStyle: React.CSSProperties = {
  display: "block",
  marginBottom: 12,
  fontSize: 14,
};

const buttonStyle: React.CSSProperties = {
  padding: "8px 14px",
  fontSize: 14,
  cursor: "pointer",
};

function formatR(value: number): string {
  return `${value > 0 ? "+" : ""}${value}R`;
}

export default function BacktestTab() {
  const [strategies, setStrategies] = useState<TradingPlan[]>([]);
  const [strategyId, setStrategyId] = useState("");
  const [instrument, setInstrument] = useState("EUR/USD");
  const [timeframe, setTimeframe] = useState("15M");
  const [candleSource, setCandleSource] = useState<
    "simulated" | "live" | "supplied"
  >("simulated");
  const [candleLimit, setCandleLimit] = useState("100");
  // Feature 12: adverse fill costs. The defaults are typical
  // retail EUR/USD costs — shown and editable, never hidden.
  const [spreadPips, setSpreadPips] = useState("1.0");
  const [slippagePips, setSlippagePips] = useState("0.5");
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  const [runs, setRuns] = useState<BacktestRun[]>([]);
  const [runsLoaded, setRunsLoaded] = useState(false);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [selected, setSelected] = useState<BacktestRun | null>(null);

  const loadRuns = useCallback(async () => {
    try {
      setRuns(await listBacktests());
      setRunsError(null);
    } catch (err) {
      setRunsError(
        err instanceof Error ? err.message : "Could not load past backtests."
      );
    } finally {
      setRunsLoaded(true);
    }
  }, []);

  useEffect(() => {
    loadRuns();
    listStrategies()
      .then((plans) => {
        setStrategies(plans);
        const active = plans.find((p) => p.active);
        if (active) setStrategyId(active.id);
      })
      .catch(() => {
        // The run form still works — the backend defaults to the
        // active plan when no plan is chosen.
      });
  }, [loadRuns]);

  async function handleRun() {
    setRunning(true);
    setRunError(null);
    try {
      // Feature 12: bridge candles come from the MT5 bridge on the
      // trader's own machine — the backend cannot reach it, so the
      // frontend fetches them and sends them with the run. The
      // bridge being offline is a plain error, never a silent
      // fall-back to simulation.
      let candles;
      if (candleSource === "supplied") {
        try {
          candles = await getBridgeCandles(
            getBridgeUrl(),
            instrument.trim(),
            timeframe.trim(),
            Number(candleLimit)
          );
        } catch (err) {
          if (isBridgeOfflineError(err)) {
            throw new Error(
              "MT5 bridge offline — start the bridge service next to " +
                "the MT5 terminal, or pick simulated or live candles."
            );
          }
          throw err;
        }
      }
      const run = await runBacktest({
        strategy_id: strategyId || null,
        instrument: instrument.trim(),
        timeframe: timeframe.trim(),
        candle_source: candleSource,
        candles,
        candle_limit: Number(candleLimit),
        spread_pips: Number(spreadPips),
        slippage_pips: Number(slippagePips),
      });
      setRuns((prev) => [run, ...prev]);
      setSelected(run);
    } catch (err) {
      setRunError(
        err instanceof Error ? err.message : "Could not run the backtest."
      );
    } finally {
      setRunning(false);
    }
  }

  async function handleSelect(run: BacktestRun) {
    if (selected?.id === run.id) {
      setSelected(null);
      return;
    }
    try {
      setSelected(await getBacktest(run.id));
    } catch {
      // The list copy already has the full run record.
      setSelected(run);
    }
  }

  return (
    <div>
      <p>
        Replay a saved plan over historical candles and see what its
        rules would have done — bar by bar, with no lookahead and
        fills at the next bar&apos;s open. These are backtest results:
        descriptive of the tested history only, never a promise, and
        never counted as live performance.
      </p>

      <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
        <label style={{ ...labelStyle, flex: 1, minWidth: 160 }}>
          Strategy plan
          <select
            style={inputStyle}
            value={strategyId}
            onChange={(e) => setStrategyId(e.target.value)}
          >
            <option value="">Active plan</option>
            {strategies.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
                {s.active ? " (active)" : ""}
              </option>
            ))}
          </select>
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
          Instrument
          <input
            style={inputStyle}
            value={instrument}
            onChange={(e) => setInstrument(e.target.value)}
          />
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
          Timeframe
          <input
            style={inputStyle}
            value={timeframe}
            onChange={(e) => setTimeframe(e.target.value)}
          />
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 160 }}>
          Candle source
          <select
            style={inputStyle}
            value={candleSource}
            onChange={(e) =>
              setCandleSource(
                e.target.value as "simulated" | "live" | "supplied"
              )
            }
          >
            <option value="simulated">
              Simulated — not live market data
            </option>
            <option value="live">Live feed candles</option>
            <option value="supplied">MT5 bridge candles</option>
          </select>
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
          Candle limit (20–500)
          <input
            style={inputStyle}
            type="number"
            min={20}
            max={500}
            value={candleLimit}
            onChange={(e) => setCandleLimit(e.target.value)}
          />
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
          Spread (pips)
          <input
            style={inputStyle}
            type="number"
            min={0}
            max={50}
            step={0.1}
            value={spreadPips}
            onChange={(e) => setSpreadPips(e.target.value)}
          />
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
          Slippage (pips)
          <input
            style={inputStyle}
            type="number"
            min={0}
            max={50}
            step={0.1}
            value={slippagePips}
            onChange={(e) => setSlippagePips(e.target.value)}
          />
        </label>
      </div>
      <p style={{ fontSize: 13, color: "#555" }}>
        {candleSource === "simulated"
          ? "Simulated candles are deterministic test data — labelled as simulation, never live market data."
          : candleSource === "live"
            ? "Live candles come from the configured price feed (FEED_API_KEY). Without it, the run is refused — it never falls back to simulation silently."
            : "MT5 bridge candles are fetched from the bridge on your machine (Broker page sets its URL). The backend cannot reach the bridge, so the candles travel with the run request. If the bridge is offline the run is refused."}
      </p>
      <p style={{ fontSize: 13, color: "#555" }}>
        The entry fills worse than the next bar&apos;s open by the
        spread plus slippage, and every exit fills worse by the
        slippage — the cost of actually getting in and out. Zero
        costs are an explicit choice, not an omission.
      </p>

      {runError && (
        <p className="alert alert-error" role="alert">
          <strong>Could not run the backtest:</strong> {runError}
        </p>
      )}
      <button
        type="button"
        className="btn-primary btn-block"
        disabled={running}
        onClick={handleRun}
      >
        {running ? "Running…" : "Run backtest"}
      </button>

      {selected && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>
            Backtest: {selected.strategy_name} · {selected.instrument}{" "}
            {selected.timeframe}
          </h3>
          <p style={{ fontSize: 13, color: "#555" }}>
            {selected.candle_count} candles (
            {selected.candle_origin === "simulated"
              ? "SIMULATED — not live market data"
              : selected.candle_origin === "supplied"
                ? "MT5 bridge candles"
                : "live feed candles"}
            ) · {selected.candles_start ?? "—"} to{" "}
            {selected.candles_end ?? "—"} · spread{" "}
            {selected.spread_pips} pips · slippage{" "}
            {selected.slippage_pips} pips · run{" "}
            {new Date(selected.created_at).toLocaleString()}
          </p>
          <p>
            <strong>
              Rule engine only, not the AI&apos;s live judgment.
            </strong>{" "}
            {selected.note}
          </p>

          <h4>Metrics (this backtest only)</h4>
          <ul>
            <li>
              Trades: {selected.metrics.total_trades} · Wins:{" "}
              {selected.metrics.wins} · Losses: {selected.metrics.losses}
            </li>
            <li>
              Win rate:{" "}
              {(selected.metrics.win_rate * 100).toFixed(1)}% · Total:{" "}
              {formatR(selected.metrics.total_r)} · Average:{" "}
              {formatR(selected.metrics.average_r)}
            </li>
            <li>
              Max drawdown:{" "}
              {formatR(-selected.metrics.max_drawdown_r)} · Max
              consecutive losses: {selected.metrics.max_consecutive_losses}
            </li>
          </ul>

          {selected.unevaluated_conditions.length > 0 && (
            <p style={{ color: "#b06000" }}>
              <strong>Conditions the engine cannot detect</strong> (they
              never triggered a trade):{" "}
              {selected.unevaluated_conditions.join(", ")}
            </p>
          )}

          <h4>Trades</h4>
          {selected.trades.length === 0 && (
            <p style={{ fontSize: 14, color: "#555" }}>
              No trades — the plan&apos;s conditions never fired on
              these candles, or every setup was vetoed by the risk
              engine. See the signals below for why.
            </p>
          )}
          {selected.trades.length > 0 && (
            <ul>
              {selected.trades.map((trade, i) => (
                <li key={`${trade.entry_bar}-${i}`}>
                  <strong>{trade.direction}</strong> · entry bar{" "}
                  {trade.entry_bar} ({trade.entry_time}) at {formatPrice(trade.entry, selected.instrument)} ·
                  stop loss {formatPrice(trade.stop_loss, selected.instrument)} · take profit{" "}
                  {formatPrice(trade.take_profit, selected.instrument)} · exit bar {trade.exit_bar} at{" "}
                  {formatPrice(trade.exit_price, selected.instrument)} ({trade.exit_reason}) ·{" "}
                  {formatR(trade.outcome_r)}
                  {trade.fill_cost_pips > 0 &&
                    ` · fill cost ${trade.fill_cost_pips} pips`}
                  {trade.partial_taken &&
                    ` · partial 50% at TP1 (${formatPrice(trade.partial_price, selected.instrument)}, ${formatR(trade.partial_r)})`}
                </li>
              ))}
            </ul>
          )}

          <h4>Signals</h4>
          {selected.signals.length === 0 && (
            <p style={{ fontSize: 14, color: "#555" }}>
              No signals on these candles.
            </p>
          )}
          {selected.signals.length > 0 && (
            <ul>
              {selected.signals.map((signal, i) => (
                <li key={`${signal.bar}-${i}`}>
                  Bar {signal.bar} · {signal.direction} ·{" "}
                  <strong>{signal.outcome}</strong>
                  {signal.reasons.length > 0 &&
                    ` — ${signal.reasons.join("; ")}`}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div style={{ marginTop: 24 }}>
        <details className="details-card">
          <summary>Past backtests</summary>
          <div className="details-body">
        {runsError && (
          <p style={{ color: "#d93025" }}>
            <strong>Could not load past backtests:</strong> {runsError}
          </p>
        )}
        {!runsLoaded && <p className="loading-note">Loading past backtests…</p>}
        {runsLoaded && runs.length === 0 && !runsError && (
          <p className="empty-state">No backtests yet. Run one above.</p>
        )}
        {runs.length > 0 && (
          <ul style={{ listStyle: "none", padding: 0 }}>
            {runs.map((run) => (
              <li key={run.id} style={{ marginBottom: 8 }}>
                <button
                  type="button"
                  onClick={() => handleSelect(run)}
                  aria-pressed={selected?.id === run.id}
                  style={{ width: "100%", textAlign: "left", justifyContent: "flex-start" }}
                >
                  <strong>{run.strategy_name}</strong> · {run.instrument}{" "}
                  {run.timeframe} · {run.candle_count} candles ·{" "}
                  {run.candle_origin} · {run.trades.length} trades ·{" "}
                  {formatR(run.metrics.total_r)} ·{" "}
                  {new Date(run.created_at).toLocaleString()}
                </button>
              </li>
            ))}
          </ul>
        )}
          </div>
        </details>
      </div>
    </div>
  );
}

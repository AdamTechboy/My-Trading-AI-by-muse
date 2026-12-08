"use client";

import { useCallback, useEffect, useState } from "react";
import NotificationsPanel from "./NotificationsPanel";
import {
  confirmMonitoringEntry,
  createMonitoringSession,
  declineMonitoringEntry,
  getActiveStrategy,
  getMonitoringSession,
  listAnalyses,
  listMonitoringSessions,
  listStrategies,
  listTradePlans,
  monitoringTick,
  resetMonitoringSession,
  stopMonitoringSession,
  type AnalysisRecord,
  type MonitoringSession,
  type TradePlan,
  type TradingPlan,
} from "../lib/api";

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

const STATE_STYLE: Record<string, React.CSSProperties> = {
  IDLE: { background: "#f1f3f4", border: "1px solid #5f6368" },
  WATCHING: { background: "#e8f0fe", border: "1px solid #1a73e8" },
  WAITING: { background: "#fef7e0", border: "1px solid #f9ab00" },
  CONFIRMATION: { background: "#e6f4ea", border: "1px solid #188038" },
  IN_TRADE: { background: "#e6f4ea", border: "1px solid #188038" },
  MANAGING: { background: "#fef7e0", border: "1px solid #f9ab00" },
  EXITED: { background: "#fce8e6", border: "1px solid #d93025" },
};

export default function MonitoringTab() {
  const [sessions, setSessions] = useState<MonitoringSession[]>([]);
  const [selected, setSelected] = useState<MonitoringSession | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);

  // Start-session form.
  const [strategies, setStrategies] = useState<TradingPlan[]>([]);
  const [tradePlans, setTradePlans] = useState<TradePlan[]>([]);
  const [strategyId, setStrategyId] = useState("");
  const [tradePlanId, setTradePlanId] = useState("");
  const [instrument, setInstrument] = useState("EUR/USD");
  const [timeframe, setTimeframe] = useState("15M");
  const [feedMode, setFeedMode] = useState<"simulated" | "live">("simulated");
  const [simulationPrices, setSimulationPrices] = useState("");
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Tick form.
  const [tickPrice, setTickPrice] = useState("");
  const [tickDirection, setTickDirection] = useState<
    "BUY" | "SELL" | "NONE" | ""
  >("");
  const [tickEntry, setTickEntry] = useState("");
  const [tickStopLoss, setTickStopLoss] = useState("");
  const [tickTakeProfit, setTickTakeProfit] = useState("");
  const [tickHtfBias, setTickHtfBias] = useState<
    "bullish" | "bearish" | "neutral" | "conflicting" | ""
  >("");
  const [tickInvalidation, setTickInvalidation] = useState("");
  const [tickAnalysisId, setTickAnalysisId] = useState("");
  const [tickConditions, setTickConditions] = useState<
    Record<string, boolean>
  >({});
  const [analyses, setAnalyses] = useState<AnalysisRecord[]>([]);
  const [entryConditions, setEntryConditions] = useState<string[]>([]);
  const [ticking, setTicking] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);
  // Optional: place a PAPER order from the linked trade plan when
  // confirming entry. Default off — confirming alone never trades,
  // and a live order is never placed from a monitoring confirm.
  const [placePaperOrder, setPlacePaperOrder] = useState(false);
  const [placedOrder, setPlacedOrder] = useState<string | null>(null);

  const loadSessions = useCallback(async () => {
    try {
      const listed = await listMonitoringSessions();
      setSessions(listed);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load sessions.");
    } finally {
      setLoaded(true);
    }
  }, []);

  const loadSession = useCallback(async (id: string) => {
    try {
      const fresh = await getMonitoringSession(id);
      setSelected(fresh);
      setSessions((prev) =>
        prev.map((s) => (s.id === id ? fresh : s))
      );
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not reload session."
      );
    }
  }, []);

  useEffect(() => {
    loadSessions();
    getActiveStrategy()
      .then((plan) => {
        if (plan) {
          setStrategyId(plan.id);
          setEntryConditions(plan.entry_conditions);
        }
      })
      .catch(() => {
        // Plan list is a nicety; the form still works with the active plan.
      });
    listStrategies().then(setStrategies).catch(() => {});
    listTradePlans()
      .then((plans) => setTradePlans(plans.filter((p) => p.status === "planned")))
      .catch(() => {});
    listAnalyses(10).then(setAnalyses).catch(() => {});
  }, [loadSessions]);

  // Entry conditions follow the selected session's plan.
  useEffect(() => {
    if (!selected) return;
    const plan = strategies.find((p) => p.id === selected.strategy_id);
    if (plan) setEntryConditions(plan.entry_conditions);
  }, [selected, strategies]);

  const startSession = async () => {
    setCreating(true);
    setFormError(null);
    try {
      const prices = simulationPrices
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
        .map(Number)
        .filter((n) => Number.isFinite(n));
      const session = await createMonitoringSession({
        strategy_id: strategyId || null,
        trade_plan_id: tradePlanId || null,
        instrument: instrument.trim() || null,
        timeframe: timeframe.trim() || null,
        feed_mode: feedMode,
        simulation_prices: prices.length > 0 ? prices : null,
      });
      setSessions((prev) => [session, ...prev]);
      setSelected(session);
      setShowForm(false);
      setTickConditions({});
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not start session.");
    } finally {
      setCreating(false);
    }
  };

  const sendTick = async () => {
    if (!selected) return;
    setTicking(true);
    setActionError(null);
    try {
      const conditions = Object.entries(tickConditions).map(
        ([rule, passed]) => ({ rule, passed, evidence: "" })
      );
      const updated = await monitoringTick(selected.id, {
        price: tickPrice.trim() === "" ? null : Number(tickPrice),
        conditions: conditions.length > 0 ? conditions : null,
        direction: tickDirection === "" ? null : tickDirection,
        entry: tickEntry.trim() === "" ? null : Number(tickEntry),
        stop_loss: tickStopLoss.trim() === "" ? null : Number(tickStopLoss),
        take_profit:
          tickTakeProfit.trim() === "" ? null : Number(tickTakeProfit),
        htf_bias: tickHtfBias === "" ? null : tickHtfBias,
        invalidation:
          tickInvalidation.trim() === "" ? null : Number(tickInvalidation),
        screenshot_analysis_id: tickAnalysisId === "" ? null : tickAnalysisId,
      });
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Tick failed.");
    } finally {
      setTicking(false);
    }
  };

  const runAction = async (
    fn: (id: string) => Promise<MonitoringSession>
  ) => {
    if (!selected) return;
    setActing(true);
    setActionError(null);
    setPlacedOrder(null);
    try {
      const updated = await fn(selected.id);
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setActing(false);
    }
  };

  const confirmEntry = async () => {
    if (!selected) return;
    setActing(true);
    setActionError(null);
    setPlacedOrder(null);
    try {
      const updated = await confirmMonitoringEntry(
        selected.id,
        placePaperOrder
      );
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
      if (updated.order) {
        setPlacedOrder(
          `Paper order placed: ${updated.order.direction} ${updated.order.instrument} @ ${updated.order.filled_price ?? updated.order.entry_price}, ${updated.order.units_lots} lots (PAPER — simulated).`
        );
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setActing(false);
    }
  };

  const latest = selected?.instruction_log[selected.instruction_log.length - 1];

  return (
    <div>
      <h2>Monitoring</h2>
      <p>
        The loop watches one instrument against one plan, continuously:
        WATCHING → WAITING → CONFIRMATION → IN_TRADE → MANAGING →
        EXITED. While WAITING it tells you to wait and names what is
        missing. Confirming an entry can optionally place a paper
        order from the linked trade plan (Broker tab) — never
        automatically, and never a live order from here.
      </p>

      {!loaded && <p>Loading sessions…</p>}
      {error && <p style={{ color: "#b3261e" }}>{error}</p>}

      <button
        style={{ ...buttonStyle, marginBottom: 16 }}
        onClick={() => setShowForm((v) => !v)}
      >
        {showForm ? "Hide start form" : "Start a session"}
      </button>

      {showForm && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>Start a monitoring session</h3>
          <label style={labelStyle}>
            Trading plan
            <select
              style={inputStyle}
              value={strategyId}
              onChange={(e) => {
                setStrategyId(e.target.value);
                const plan = strategies.find((p) => p.id === e.target.value);
                if (plan) setEntryConditions(plan.entry_conditions);
              }}
            >
              <option value="">Active plan</option>
              {strategies.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.strategy})
                </option>
              ))}
            </select>
          </label>
          <label style={labelStyle}>
            Trade plan to manage (optional)
            <select
              style={inputStyle}
              value={tradePlanId}
              onChange={(e) => setTradePlanId(e.target.value)}
            >
              <option value="">None — the loop manages from the tick levels</option>
              {tradePlans.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.direction} {p.instrument} @ {p.entry} (RR 1:{p.risk_reward_ratio})
                </option>
              ))}
            </select>
          </label>
          <label style={labelStyle}>
            Instrument
            <input
              style={inputStyle}
              value={instrument}
              onChange={(e) => setInstrument(e.target.value)}
            />
          </label>
          <label style={labelStyle}>
            Timeframe
            <input
              style={inputStyle}
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
            />
          </label>
          <div style={{ marginBottom: 12, fontSize: 14 }}>
            <label style={{ marginRight: 16 }}>
              <input
                type="radio"
                checked={feedMode === "simulated"}
                onChange={() => setFeedMode("simulated")}
              />{" "}
              Simulated feed — deterministic, labelled, for demos and
              tests. Not live market data.
            </label>
            <label>
              <input
                type="radio"
                checked={feedMode === "live"}
                onChange={() => setFeedMode("live")}
              />{" "}
              Live feed — requires FEED_API_KEY on the backend. Without
              it, the session refuses to start.
            </label>
          </div>
          <label style={labelStyle}>
            Scripted simulated prices (optional, comma-separated — one
            price per tick)
            <input
              style={inputStyle}
              value={simulationPrices}
              onChange={(e) => setSimulationPrices(e.target.value)}
              placeholder="1.08500, 1.08700, 1.08900"
            />
          </label>
          {formError && <p style={{ color: "#b3261e" }}>{formError}</p>}
          <button style={buttonStyle} onClick={startSession} disabled={creating}>
            {creating ? "Starting…" : "Start session"}
          </button>
        </div>
      )}

      {sessions.length > 0 && (
        <div style={{ marginBottom: 20 }}>
          <h3>Sessions</h3>
          {sessions.map((s) => (
            <button
              key={s.id}
              onClick={() => {
                setSelected(s);
                setTickConditions({});
                setActionError(null);
              }}
              style={{
                ...buttonStyle,
                marginRight: 8,
                marginBottom: 8,
                background: selected?.id === s.id ? "#111" : "#fff",
                color: selected?.id === s.id ? "#fff" : "#111",
                border: "1px solid #111",
                borderRadius: 6,
              }}
            >
              {s.instrument} {s.timeframe} — {s.state}
              {s.stopped ? " (stopped)" : ""}
            </button>
          ))}
        </div>
      )}

      {selected && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>
            {selected.instrument} {selected.timeframe} — {selected.strategy_name}
          </h3>
          <p>
            <span
              style={{
                ...STATE_STYLE[selected.state],
                padding: "2px 8px",
                borderRadius: 4,
                fontSize: 13,
                fontWeight: 600,
              }}
            >
              {selected.state}
            </span>{" "}
            <span style={{ fontSize: 13, color: "#555" }}>
              {selected.feed_label}
            </span>
          </p>
          <p style={{ fontSize: 14 }}>
            Last price:{" "}
            {selected.last_price !== null ? selected.last_price : "—"}
            {selected.last_price !== null &&
              (selected.price_simulated ? " (simulated)" : " (live)")}
            {" · "}Trades today: {selected.trades_today}
            {selected.outcome_r !== null &&
              ` · Last outcome: ${selected.outcome_r > 0 ? "+" : ""}${selected.outcome_r}R`}
          </p>

          {latest && (
            <div
              style={{
                background: "#f8f9fa",
                border: "1px solid #ddd",
                borderRadius: 6,
                padding: 12,
                marginBottom: 12,
              }}
            >
              <strong>Now: {latest.instruction}</strong>
              <p style={{ fontSize: 13, margin: "6px 0 0" }}>
                Rule: {latest.rule}
                {latest.reasons.length > 0 && (
                  <>
                    <br />
                    {latest.reasons.map((r) => (
                      <span key={r} style={{ display: "block" }}>
                        • {r}
                      </span>
                    ))}
                  </>
                )}
              </p>
            </div>
          )}

          {selected.state === "WAITING" && (
            <div style={{ marginBottom: 12, fontSize: 14 }}>
              <strong>What is missing:</strong>{" "}
              {selected.missing_conditions.length > 0
                ? selected.missing_conditions.join(", ")
                : "nothing — waiting for the engine to approve the levels"}
              <br />
              <strong>Watching for:</strong> {selected.watch_for}
              <br />
              <strong>What would kill this setup:</strong>
              <ul style={{ margin: "4px 0" }}>
                {selected.kill_conditions.map((k) => (
                  <li key={k}>{k}</li>
                ))}
              </ul>
            </div>
          )}

          {selected.levels && (
            <div style={{ marginBottom: 12, fontSize: 14 }}>
              <strong>Levels:</strong> entry {selected.levels.entry}, stop
              loss {selected.levels.stop_loss}, take profit{" "}
              {selected.levels.take_profit}
              {selected.risk && (
                <>
                  {" · "}RR 1:{selected.risk.risk_reward_ratio}, risk $
                  {selected.risk.risk_amount},{" "}
                  {selected.risk.position_size_lots} lots
                </>
              )}
            </div>
          )}

          {selected.state === "CONFIRMATION" && (
            <div style={{ marginBottom: 12 }}>
              <label
                style={{ display: "block", fontSize: 14, marginBottom: 8 }}
              >
                <input
                  type="checkbox"
                  checked={placePaperOrder}
                  onChange={(e) => setPlacePaperOrder(e.target.checked)}
                />{" "}
                Place a paper order on confirm (from the linked trade
                plan — PAPER only, simulated execution)
              </label>
              <button
                style={{ ...buttonStyle, marginRight: 8 }}
                disabled={acting}
                onClick={confirmEntry}
              >
                Confirm entry
                {placePaperOrder ? " + place paper order" : ""}
              </button>
              <button
                style={buttonStyle}
                disabled={acting}
                onClick={() => runAction(declineMonitoringEntry)}
              >
                Decline — no chasing
              </button>
              {placedOrder && (
                <p style={{ color: "#188038", fontSize: 14 }}>
                  {placedOrder}
                </p>
              )}
            </div>
          )}

          <div style={{ marginBottom: 12 }}>
            <button
              style={{ ...buttonStyle, marginRight: 8 }}
              disabled={acting}
              onClick={() => runAction(resetMonitoringSession)}
            >
              Reset to watching
            </button>
            <button
              style={buttonStyle}
              disabled={acting}
              onClick={() => runAction(stopMonitoringSession)}
            >
              Stop session
            </button>
            <button
              style={{ ...buttonStyle, marginLeft: 8 }}
              onClick={() => loadSession(selected.id)}
            >
              Refresh
            </button>
          </div>

          {actionError && <p style={{ color: "#b3261e" }}>{actionError}</p>}

          {!selected.stopped && (
            <div
              style={{
                borderTop: "1px solid #ddd",
                paddingTop: 12,
                marginTop: 12,
              }}
            >
              <h4 style={{ marginTop: 0 }}>Send a tick</h4>
              <p style={{ fontSize: 13, color: "#555" }}>
                Leave the price blank to take it from the feed (the
                simulated feed steps forward one tick). Tick the entry
                conditions you can see on the chart right now; the loop
                re-evaluates from scratch on every tick.
              </p>
              <label style={labelStyle}>
                Price (blank = from feed)
                <input
                  style={inputStyle}
                  value={tickPrice}
                  onChange={(e) => setTickPrice(e.target.value)}
                  placeholder="1.08500"
                  inputMode="decimal"
                />
              </label>
              {entryConditions.length > 0 && (
                <div style={{ marginBottom: 12, fontSize: 14 }}>
                  Entry conditions observed:
                  {entryConditions.map((rule) => (
                    <label
                      key={rule}
                      style={{ display: "block", marginTop: 4 }}
                    >
                      <input
                        type="checkbox"
                        checked={!!tickConditions[rule]}
                        onChange={(e) =>
                          setTickConditions((prev) => ({
                            ...prev,
                            [rule]: e.target.checked,
                          }))
                        }
                      />{" "}
                      {rule}
                    </label>
                  ))}
                </div>
              )}
              <label style={labelStyle}>
                Direction this observation supports
                <select
                  style={inputStyle}
                  value={tickDirection}
                  onChange={(e) =>
                    setTickDirection(
                      e.target.value as "BUY" | "SELL" | "NONE" | ""
                    )
                  }
                >
                  <option value="">Not stated</option>
                  <option value="BUY">BUY</option>
                  <option value="SELL">SELL</option>
                  <option value="NONE">NONE — no setup</option>
                </select>
              </label>
              <div style={{ display: "flex", gap: 8 }}>
                <label style={{ ...labelStyle, flex: 1 }}>
                  Entry
                  <input
                    style={inputStyle}
                    value={tickEntry}
                    onChange={(e) => setTickEntry(e.target.value)}
                    inputMode="decimal"
                  />
                </label>
                <label style={{ ...labelStyle, flex: 1 }}>
                  Stop loss
                  <input
                    style={inputStyle}
                    value={tickStopLoss}
                    onChange={(e) => setTickStopLoss(e.target.value)}
                    inputMode="decimal"
                  />
                </label>
                <label style={{ ...labelStyle, flex: 1 }}>
                  Take profit
                  <input
                    style={inputStyle}
                    value={tickTakeProfit}
                    onChange={(e) => setTickTakeProfit(e.target.value)}
                    inputMode="decimal"
                  />
                </label>
              </div>
              <label style={labelStyle}>
                Higher-timeframe bias
                <select
                  style={inputStyle}
                  value={tickHtfBias}
                  onChange={(e) =>
                    setTickHtfBias(
                      e.target.value as
                        | "bullish"
                        | "bearish"
                        | "neutral"
                        | "conflicting"
                        | ""
                    )
                  }
                >
                  <option value="">Not stated</option>
                  <option value="bullish">Bullish</option>
                  <option value="bearish">Bearish</option>
                  <option value="neutral">Neutral</option>
                  <option value="conflicting">Conflicting</option>
                </select>
              </label>
              <label style={labelStyle}>
                Invalidation level (blank = stop loss)
                <input
                  style={inputStyle}
                  value={tickInvalidation}
                  onChange={(e) => setTickInvalidation(e.target.value)}
                  inputMode="decimal"
                />
              </label>
              <label style={labelStyle}>
                Or pull the observation from a screenshot analysis
                <select
                  style={inputStyle}
                  value={tickAnalysisId}
                  onChange={(e) => setTickAnalysisId(e.target.value)}
                >
                  <option value="">None — use the fields above</option>
                  {analyses.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.instrument} {a.timeframe} — {a.verdict} (
                      {a.created_at.slice(0, 16).replace("T", " ")})
                    </option>
                  ))}
                </select>
              </label>
              <button style={buttonStyle} onClick={sendTick} disabled={ticking}>
                {ticking ? "Ticking…" : "Send tick"}
              </button>
            </div>
          )}

          <div style={{ borderTop: "1px solid #ddd", marginTop: 16, paddingTop: 12 }}>
            <h4 style={{ marginTop: 0 }}>Instruction log</h4>
            {selected.instruction_log.length === 0 && (
              <p style={{ fontSize: 14 }}>No instructions yet.</p>
            )}
            <ul style={{ fontSize: 13, paddingLeft: 18 }}>
              {[...selected.instruction_log].reverse().map((entry, i) => (
                <li key={`${entry.at}-${i}`} style={{ marginBottom: 6 }}>
                  <strong>{entry.state}</strong> — {entry.instruction}
                  <br />
                  <span style={{ color: "#555" }}>
                    Rule: {entry.rule}
                    {entry.reasons.length > 0 &&
                      ` · ${entry.reasons.join("; ")}`}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {loaded && sessions.length === 0 && !selected && (
        <p>No monitoring sessions yet. Start one above.</p>
      )}

      <NotificationsPanel />
    </div>
  );
}

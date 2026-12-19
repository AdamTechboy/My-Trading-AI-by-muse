"use client";

import { formatPrice } from "../lib/price-format";

import { StatusBadge } from "./StatusBanner";
import { useCallback, useEffect, useState } from "react";
import {
  createTradePlan,
  deleteTradePlan,
  getActiveStrategy,
  listStrategies,
  listTradePlans,
  updateTradePlanStatus,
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

const NEXT_STATUS: Record<string, { label: string; status: "active" | "managed" } | null> = {
  planned: { label: "Activate — trade entered", status: "active" },
  active: { label: "Mark managed", status: "managed" },
  managed: null,
  closed: null,
};

export default function TradePlansTab({
  focusPlanId,
  onFocusConsumed,
}: {
  focusPlanId?: string | null;
  onFocusConsumed?: () => void;
}) {
  const [plans, setPlans] = useState<TradePlan[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<TradePlan | null>(null);
  const [showForm, setShowForm] = useState(false);

  // Manual create form.
  const [strategies, setStrategies] = useState<TradingPlan[]>([]);
  const [strategyId, setStrategyId] = useState("");
  const [direction, setDirection] = useState<"BUY" | "SELL">("BUY");
  const [instrument, setInstrument] = useState("EUR/USD");
  const [timeframe, setTimeframe] = useState("15M");
  const [entry, setEntry] = useState("1.08500");
  const [stopLoss, setStopLoss] = useState("1.08300");
  const [takeProfit, setTakeProfit] = useState("1.08900");
  const [takeProfit2, setTakeProfit2] = useState("");
  const [invalidation, setInvalidation] = useState("");
  const [balance, setBalance] = useState("10000");
  const [riskPercent, setRiskPercent] = useState("1");
  const [partialPercent, setPartialPercent] = useState("50");
  const [notes, setNotes] = useState("");
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Close flow.
  const [closing, setClosing] = useState(false);
  const [outcomeR, setOutcomeR] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);

  const loadPlans = useCallback(async () => {
    try {
      const listed = await listTradePlans();
      setPlans(listed);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load trade plans.");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    loadPlans();
    getActiveStrategy()
      .then((plan) => {
        if (plan) setStrategyId(plan.id);
      })
      .catch(() => {
        // Strategy list is a nicety for the manual form.
      });
    listStrategies()
      .then(setStrategies)
      .catch(() => {
        // Same — the form still works with the active plan.
      });
  }, [loadPlans]);

  // A plan created from the Analyse tab arrives here focused.
  useEffect(() => {
    if (!focusPlanId || !loaded) return;
    const found = plans.find((p) => p.id === focusPlanId);
    if (found) {
      setSelected(found);
      onFocusConsumed?.();
    }
  }, [focusPlanId, loaded, plans, onFocusConsumed]);

  async function handleCreate() {
    setCreating(true);
    setFormError(null);
    try {
      const plan = await createTradePlan({
        strategy_id: strategyId || null,
        direction,
        instrument: instrument.trim(),
        timeframe: timeframe.trim(),
        entry: Number(entry),
        stop_loss: Number(stopLoss),
        take_profit: Number(takeProfit),
        take_profit_2: takeProfit2.trim() ? Number(takeProfit2) : null,
        invalidation: invalidation.trim() ? Number(invalidation) : null,
        account_balance: Number(balance),
        risk_percent: Number(riskPercent),
        partial_percent: Number(partialPercent),
        notes: notes.trim(),
      });
      setPlans((prev) => [plan, ...prev]);
      setSelected(plan);
      setShowForm(false);
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : "Could not create the trade plan."
      );
    } finally {
      setCreating(false);
    }
  }

  async function handleStatus(status: "active" | "managed") {
    if (!selected) return;
    setActing(true);
    setActionError(null);
    try {
      const updated = await updateTradePlanStatus(selected.id, status);
      setSelected(updated);
      setPlans((prev) =>
        prev.map((p) => (p.id === updated.id ? updated : p))
      );
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not update the status."
      );
    } finally {
      setActing(false);
    }
  }

  async function handleClose() {
    if (!selected) return;
    const outcome = Number(outcomeR);
    if (outcomeR.trim() === "" || Number.isNaN(outcome)) {
      setActionError("Closing needs the outcome in R — e.g. 1.5 for a win, -1 for a loss.");
      return;
    }
    setActing(true);
    setActionError(null);
    try {
      const updated = await updateTradePlanStatus(
        selected.id,
        "closed",
        outcome
      );
      setSelected(updated);
      setPlans((prev) =>
        prev.map((p) => (p.id === updated.id ? updated : p))
      );
      setClosing(false);
      setOutcomeR("");
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not close the trade plan."
      );
    } finally {
      setActing(false);
    }
  }

  async function handleDelete(id: string) {
    setActionError(null);
    try {
      await deleteTradePlan(id);
      setPlans((prev) => prev.filter((p) => p.id !== id));
      if (selected?.id === id) setSelected(null);
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not delete the trade plan."
      );
    }
  }

  return (
    <div>
      <p>
        Executable trade plans — an approved analysis (or manual levels)
        packaged with entry, stop loss, take profit, engine numbers and
        the management rules the monitoring loop will act on. A vetoed
        setup can never become a plan: the backend re-validates the
        levels before anything is stored.
      </p>

      {error && (
        <div
          style={{
            background: "#fde8e8",
            border: "1px solid #e57373",
            padding: 12,
            borderRadius: 6,
            marginBottom: 12,
          }}
        >
          <strong>Could not load trade plans:</strong> {error}
        </div>
      )}

      <button
        type="button"
        style={buttonStyle}
        onClick={() => setShowForm((v) => !v)}
      >
        {showForm ? "Hide manual plan form" : "Create a trade plan manually"}
      </button>

      {showForm && (
        <div
          style={{
            marginTop: 16,
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
          }}
        >
          <h3 style={{ marginTop: 0 }}>Manual trade plan</h3>
          <p style={{ fontSize: 13, color: "#555" }}>
            The levels are re-validated by the backend risk engine under
            the chosen plan&apos;s rules. If they fail — RR below the
            minimum, bad geometry, risk above the cap — no plan is
            created.
          </p>
          {formError && (
            <p style={{ color: "#d93025" }}>
              <strong>Rejected:</strong> {formError}
            </p>
          )}
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            <label style={{ ...labelStyle, flex: 1, minWidth: 140 }}>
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
              Direction
              <select
                style={inputStyle}
                value={direction}
                onChange={(e) =>
                  setDirection(e.target.value as "BUY" | "SELL")
                }
              >
                <option value="BUY">BUY</option>
                <option value="SELL">SELL</option>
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
          </div>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Entry
              <input
                style={inputStyle}
                type="number"
                step="any"
                value={entry}
                onChange={(e) => setEntry(e.target.value)}
              />
            </label>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Stop loss
              <input
                style={inputStyle}
                type="number"
                step="any"
                value={stopLoss}
                onChange={(e) => setStopLoss(e.target.value)}
              />
            </label>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Take profit (TP1)
              <input
                style={inputStyle}
                type="number"
                step="any"
                value={takeProfit}
                onChange={(e) => setTakeProfit(e.target.value)}
              />
            </label>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Take profit 2 (optional)
              <input
                style={inputStyle}
                type="number"
                step="any"
                value={takeProfit2}
                onChange={(e) => setTakeProfit2(e.target.value)}
                placeholder="e.g. 1.09300"
              />
            </label>
          </div>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Invalidation (optional — defaults to stop loss)
              <input
                style={inputStyle}
                type="number"
                step="any"
                value={invalidation}
                onChange={(e) => setInvalidation(e.target.value)}
                placeholder="e.g. 1.08250"
              />
            </label>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Account balance
              <input
                style={inputStyle}
                type="number"
                step="any"
                min="0"
                value={balance}
                onChange={(e) => setBalance(e.target.value)}
              />
            </label>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Risk (% of balance)
              <input
                style={inputStyle}
                type="number"
                step="any"
                min="0"
                max="100"
                value={riskPercent}
                onChange={(e) => setRiskPercent(e.target.value)}
              />
            </label>
            <label style={{ ...labelStyle, flex: 1, minWidth: 120 }}>
              Partial at TP1 (%)
              <input
                style={inputStyle}
                type="number"
                step="any"
                min="1"
                max="99"
                value={partialPercent}
                onChange={(e) => setPartialPercent(e.target.value)}
              />
            </label>
          </div>
          <label style={labelStyle}>
            Notes (optional)
            <input
              style={inputStyle}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Why this setup, in your own words"
            />
          </label>
          <button
            type="button"
            style={buttonStyle}
            disabled={creating}
            onClick={handleCreate}
          >
            {creating ? "Creating…" : "Create trade plan"}
          </button>
        </div>
      )}

      <div style={{ marginTop: 24 }}>
        <h3>Saved trade plans</h3>
        {!loaded && <p className="loading-note">Loading trade plans…</p>}
        {loaded && plans.length === 0 && !error && (
          <p className="empty-state">
            No trade plans yet. Create one from an approved analysis on
            the Analyse tab, or manually above.
          </p>
        )}
        {plans.length > 0 && (
          <ul style={{ listStyle: "none", padding: 0 }}>
            {plans.map((plan) => (
              <li key={plan.id} style={{ marginBottom: 8 }}>
                <button
                  type="button"
                  onClick={() =>
                    setSelected(selected?.id === plan.id ? null : plan)
                  }
                  aria-pressed={selected?.id === plan.id}
                  style={{ width: "100%", textAlign: "left", justifyContent: "flex-start" }}
                >
                  <StatusBadge status={plan.direction} /> {plan.instrument} ·{" "}
                  {plan.timeframe} · RR 1:{plan.risk_reward_ratio} ·{" "}
                  {plan.position_size_lots} lots ·{" "}
                  <span className="badge">
                    {plan.status}
                    {plan.status === "closed" && plan.outcome_r !== null
                      ? ` (${plan.outcome_r > 0 ? "+" : ""}${plan.outcome_r}R)`
                      : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {selected && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>
            {selected.direction} {selected.instrument} · {selected.timeframe}{" "}
            — {selected.status}
          </h3>
          <p style={{ fontSize: 13, color: "#555" }}>
            Plan: {selected.strategy_name} ·{" "}
            {selected.analysis_id
              ? `from analysis ${selected.analysis_id}`
              : "manual levels"}{" "}
            · created {new Date(selected.created_at).toLocaleString()}
          </p>

          <h4>Levels (validated by the risk engine)</h4>
          <div className="levels-grid">
            <div className="stat stat-accent">
              <span className="stat-label">Entry</span>
              <span className="stat-value">{formatPrice(selected.entry, selected.instrument)}</span>
            </div>
            <div className="stat stat-sell">
              <span className="stat-label">Stop loss</span>
              <span className="stat-value">{formatPrice(selected.stop_loss, selected.instrument)}</span>
              <span className="stat-note">{selected.risk_pips} pips risk</span>
            </div>
            <div className="stat stat-buy">
              <span className="stat-label">Take profit</span>
              <span className="stat-value">{formatPrice(selected.take_profit, selected.instrument)}</span>
              <span className="stat-note">
                {selected.reward_pips} pips reward
                {selected.take_profit_2 !== null &&
                  ` · TP2 ${formatPrice(selected.take_profit_2, selected.instrument)} (RR 1:${selected.risk_reward_ratio_2})`}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Invalidation</span>
              <span className="stat-value">{formatPrice(selected.invalidation, selected.instrument)}</span>
            </div>
            <div className="stat">
              <span className="stat-label">Risk amount</span>
              <span className="stat-value">${selected.risk_amount}</span>
              <span className="stat-note">
                {selected.risk_percent}% of ${selected.account_balance}
              </span>
            </div>
            <div className="stat stat-accent">
              <span className="stat-label">Position size</span>
              <span className="stat-value">{selected.position_size_lots}</span>
              <span className="stat-note">lots</span>
            </div>
          </div>

          <h4>Management rules</h4>
          <ul>
            <li>
              <strong>Breakeven:</strong>{" "}
              {selected.management.breakeven_action} at{" "}
              {selected.management.breakeven_trigger}.
            </li>
            <li>
              <strong>Partial:</strong> close{" "}
              {selected.management.partial_percent}% at TP1 (
              {selected.management.partial_target}).
            </li>
            <li>
              <strong>Trailing:</strong> {selected.management.trailing_rule}
            </li>
            <li>
              <strong>Exit:</strong> {selected.management.exit_rule}
            </li>
          </ul>

          {selected.notes && (
            <p>
              <strong>Notes:</strong> {selected.notes}
            </p>
          )}

          {selected.status === "closed" && (
            <p>
              <strong>Outcome:</strong>{" "}
              {selected.outcome_r !== null
                ? `${selected.outcome_r > 0 ? "+" : ""}${selected.outcome_r}R`
                : "not recorded"}{" "}
              · closed{" "}
              {selected.closed_at
                ? new Date(selected.closed_at).toLocaleString()
                : "—"}
            </p>
          )}

          {actionError && (
            <p style={{ color: "#d93025" }}>
              <strong>Could not update:</strong> {actionError}
            </p>
          )}

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {selected.status !== "closed" &&
              NEXT_STATUS[selected.status] && (
                <button
                  type="button"
                  style={buttonStyle}
                  disabled={acting}
                  onClick={() =>
                    handleStatus(NEXT_STATUS[selected.status]!.status)
                  }
                >
                  {NEXT_STATUS[selected.status]!.label}
                </button>
              )}
            {(selected.status === "active" ||
              selected.status === "managed") &&
              !closing && (
                <button
                  type="button"
                  style={buttonStyle}
                  onClick={() => setClosing(true)}
                >
                  Close trade…
                </button>
              )}
            {selected.status === "planned" && (
              <button
                type="button"
                style={buttonStyle}
                onClick={() => handleDelete(selected.id)}
              >
                Delete plan
              </button>
            )}
          </div>

          {closing && (
            <div style={{ marginTop: 12 }}>
              <label style={labelStyle}>
                Outcome in R (e.g. 1.5 for a win, -1 for a loss)
                <input
                  style={{ ...inputStyle, maxWidth: 200 }}
                  type="number"
                  step="any"
                  value={outcomeR}
                  onChange={(e) => setOutcomeR(e.target.value)}
                  placeholder="e.g. 1.5"
                />
              </label>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  style={buttonStyle}
                  disabled={acting}
                  onClick={handleClose}
                >
                  {acting ? "Closing…" : "Confirm close"}
                </button>
                <button
                  type="button"
                  style={buttonStyle}
                  onClick={() => {
                    setClosing(false);
                    setOutcomeR("");
                    setActionError(null);
                  }}
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          <div style={{ marginTop: 16 }}>
            <h4>Status history</h4>
            <ul>
              {selected.status_history.map((entry) => (
                <li key={`${entry.status}-${entry.at}`}>
                  {entry.status} —{" "}
                  {new Date(entry.at).toLocaleString()}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}

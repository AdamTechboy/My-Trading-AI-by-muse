"use client";

import { useEffect, useState } from "react";
import {
  ApiError,
  activateStrategy,
  createStrategy,
  deleteStrategy,
  listStrategies,
  updateStrategy,
  type TradingPlan,
  type TradingPlanInput,
} from "../lib/api";

const TRADING_STYLES = ["Scalping", "Day trading", "Swing trading", "Position trading"];
const MARKETS = ["Forex", "Crypto", "Stocks", "Indices", "Commodities", "Multiple"];
const STOP_LOSS_RULES = [
  "beyond_invalidation_point",
  "beyond_structure",
  "fixed_pips",
  "atr_multiple",
];

// The brief's example plan — the form defaults.
const DEFAULT_FORM: TradingPlanInput = {
  name: "Default plan",
  trading_style: "Scalping",
  market: "Forex",
  timeframes: ["15M", "5M"],
  strategy: "Market structure + liquidity + order blocks",
  entry_conditions: ["liquidity_sweep", "market_structure_shift"],
  excluded_conditions: [],
  stop_loss_rule: "beyond_invalidation_point",
  minimum_rr: 2.0,
  max_account_risk_percent: 1.0,
  max_trades_per_day: 3,
};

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
  marginRight: 8,
};

function splitList(value: string): string[] {
  return value
    .split(",")
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}

export default function StrategyTab() {
  const [plans, setPlans] = useState<TradingPlan[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<TradingPlanInput>(DEFAULT_FORM);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      setPlans(await listStrategies());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load plans.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, []);

  function set<K extends keyof TradingPlanInput>(key: K, value: TradingPlanInput[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      if (editingId) {
        await updateStrategy(editingId, form);
        setNotice(`Plan "${form.name}" updated.`);
      } else {
        await createStrategy(form);
        setNotice(`Plan "${form.name}" saved. Activate it to enforce it.`);
      }
      setEditingId(null);
      setForm(DEFAULT_FORM);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the plan.");
    } finally {
      setSaving(false);
    }
  }

  function startEdit(plan: TradingPlan) {
    setEditingId(plan.id);
    setForm({
      name: plan.name,
      trading_style: plan.trading_style,
      market: plan.market,
      timeframes: plan.timeframes,
      strategy: plan.strategy,
      entry_conditions: plan.entry_conditions,
      excluded_conditions: plan.excluded_conditions,
      stop_loss_rule: plan.stop_loss_rule,
      minimum_rr: plan.minimum_rr,
      max_account_risk_percent: plan.max_account_risk_percent,
      max_trades_per_day: plan.max_trades_per_day,
    });
    setNotice(null);
    window.scrollTo({ top: 0 });
  }

  async function handleActivate(id: string, name: string) {
    setError(null);
    try {
      await activateStrategy(id);
      setNotice(`"${name}" is now the active plan. The risk engine enforces it.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not activate the plan.");
    }
  }

  async function handleDelete(id: string, name: string) {
    if (!window.confirm(`Delete the plan "${name}"? This cannot be undone.`)) return;
    setError(null);
    try {
      await deleteStrategy(id);
      setNotice(`Plan "${name}" deleted.`);
      if (editingId === id) {
        setEditingId(null);
        setForm(DEFAULT_FORM);
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the plan.");
    }
  }

  return (
    <div>
      <p>
        Your saved trading plan is what every setup is judged against. Only
        one plan is active at a time — the active plan&apos;s minimum
        risk-to-reward and maximum account risk are enforced by the backend
        risk engine on every calculation.
      </p>

      {error && (
        <p
          style={{
            background: "#fde8e8",
            border: "1px solid #e57373",
            padding: 12,
            borderRadius: 6,
          }}
        >
          <strong>Couldn&apos;t reach the backend:</strong> {error}
        </p>
      )}
      {notice && (
        <p
          style={{
            background: "#e6f4ea",
            border: "1px solid #81c995",
            padding: 12,
            borderRadius: 6,
          }}
        >
          {notice}
        </p>
      )}

      <h3>{editingId ? "Edit plan" : "New plan"}</h3>
      <form onSubmit={handleSubmit}>
        <label style={labelStyle}>
          Plan name
          <input
            style={inputStyle}
            value={form.name}
            onChange={(e) => set("name", e.target.value)}
            required
          />
        </label>
        <label style={labelStyle}>
          Trading style
          <select
            style={inputStyle}
            value={form.trading_style}
            onChange={(e) => set("trading_style", e.target.value)}
          >
            {TRADING_STYLES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <label style={labelStyle}>
          Market
          <select
            style={inputStyle}
            value={form.market}
            onChange={(e) => set("market", e.target.value)}
          >
            {MARKETS.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>
        <label style={labelStyle}>
          Timeframes, higher first (comma-separated)
          <input
            style={inputStyle}
            value={form.timeframes.join(", ")}
            onChange={(e) => set("timeframes", splitList(e.target.value))}
            required
          />
        </label>
        <label style={labelStyle}>
          Strategy (ICT, SMC, or your own registry entry)
          <input
            style={inputStyle}
            value={form.strategy}
            onChange={(e) => set("strategy", e.target.value)}
            required
          />
        </label>
        <label style={labelStyle}>
          Entry conditions — all must be true (comma-separated)
          <input
            style={inputStyle}
            value={form.entry_conditions.join(", ")}
            onChange={(e) => set("entry_conditions", splitList(e.target.value))}
            required
          />
        </label>
        <label style={labelStyle}>
          Excluded conditions — veto a setup (comma-separated, optional)
          <input
            style={inputStyle}
            value={form.excluded_conditions.join(", ")}
            onChange={(e) => set("excluded_conditions", splitList(e.target.value))}
          />
        </label>
        <label style={labelStyle}>
          Stop-loss rule
          <select
            style={inputStyle}
            value={form.stop_loss_rule}
            onChange={(e) => set("stop_loss_rule", e.target.value)}
          >
            {STOP_LOSS_RULES.map((r) => (
              <option key={r} value={r}>
                {r.replaceAll("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label style={labelStyle}>
          Minimum risk-to-reward (1.0 or higher; 2.0 means 1:2)
          <input
            style={inputStyle}
            type="number"
            step="0.1"
            min="1"
            value={form.minimum_rr}
            onChange={(e) => set("minimum_rr", Number(e.target.value))}
            required
          />
        </label>
        <label style={labelStyle}>
          Maximum account risk per trade (%)
          <input
            style={inputStyle}
            type="number"
            step="0.1"
            min="0.1"
            max="100"
            value={form.max_account_risk_percent}
            onChange={(e) => set("max_account_risk_percent", Number(e.target.value))}
            required
          />
        </label>
        <label style={labelStyle}>
          Maximum trades per day
          <input
            style={inputStyle}
            type="number"
            step="1"
            min="1"
            value={form.max_trades_per_day}
            onChange={(e) => set("max_trades_per_day", Number(e.target.value))}
            required
          />
        </label>
        <button type="submit" style={buttonStyle} disabled={saving}>
          {saving ? "Saving…" : editingId ? "Save changes" : "Save plan"}
        </button>
        {editingId && (
          <button
            type="button"
            style={buttonStyle}
            onClick={() => {
              setEditingId(null);
              setForm(DEFAULT_FORM);
            }}
          >
            Cancel edit
          </button>
        )}
      </form>

      <h3>Saved plans</h3>
      {loading && <p>Loading plans…</p>}
      {!loading && plans.length === 0 && <p>No plans saved yet.</p>}
      <ul style={{ listStyle: "none", padding: 0 }}>
        {plans.map((plan) => (
          <li
            key={plan.id}
            style={{
              border: plan.active ? "2px solid #1a73e8" : "1px solid #ccc",
              borderRadius: 8,
              padding: 16,
              marginBottom: 12,
            }}
          >
            <strong>{plan.name}</strong>{" "}
            {plan.active && (
              <span
                style={{
                  background: "#1a73e8",
                  color: "#fff",
                  padding: "2px 8px",
                  borderRadius: 12,
                  fontSize: 12,
                }}
              >
                ACTIVE
              </span>
            )}
            <p style={{ margin: "8px 0" }}>
              {plan.trading_style} · {plan.market} · {plan.timeframes.join(" → ")}
              <br />
              Strategy: {plan.strategy}
              <br />
              Entry: {plan.entry_conditions.join(", ")}
              {plan.excluded_conditions.length > 0 &&
                ` · Excluded: ${plan.excluded_conditions.join(", ")}`}
              <br />
              Stop loss: {plan.stop_loss_rule.replaceAll("_", " ")} · Min RR 1:
              {plan.minimum_rr} · Max risk {plan.max_account_risk_percent}% ·
              Max {plan.max_trades_per_day} trades/day
            </p>
            <button
              style={buttonStyle}
              disabled={plan.active}
              onClick={() => handleActivate(plan.id, plan.name)}
            >
              {plan.active ? "Active" : "Activate"}
            </button>
            <button style={buttonStyle} onClick={() => startEdit(plan)}>
              Edit
            </button>
            <button style={buttonStyle} onClick={() => handleDelete(plan.id, plan.name)}>
              Delete
            </button>
          </li>
        ))}
      </ul>
      <p style={{ fontSize: 13, color: "#555" }}>
        Plans are stored by the backend (JSON file in local dev, Supabase
        when the database is connected). The API rejects invalid plans —
        minimum RR below 1:1, risk above 100%, or empty entry conditions.
      </p>
    </div>
  );
}

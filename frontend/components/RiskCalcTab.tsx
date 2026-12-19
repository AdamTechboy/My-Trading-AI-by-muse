"use client";

import { useEffect, useState } from "react";
import {
  calculateRisk,
  getActiveStrategy,
  type RiskCalculation,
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

export default function RiskCalcTab() {
  const [activePlan, setActivePlan] = useState<TradingPlan | null>(null);
  const [planLoaded, setPlanLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<RiskCalculation | null>(null);
  const [calculating, setCalculating] = useState(false);

  const [direction, setDirection] = useState<"BUY" | "SELL">("BUY");
  const [symbol, setSymbol] = useState("EUR/USD");
  const [entry, setEntry] = useState("1.08500");
  const [stopLoss, setStopLoss] = useState("1.08300");
  const [takeProfit, setTakeProfit] = useState("1.08900");
  const [balance, setBalance] = useState("10000");
  const [riskPercent, setRiskPercent] = useState("1");
  const [minRr, setMinRr] = useState("2");
  const [maxRiskPercent, setMaxRiskPercent] = useState("");
  const [price, setPrice] = useState("");
  const [quoteRate, setQuoteRate] = useState("");
  const [tickValue, setTickValue] = useState("");
  const [tickSize, setTickSize] = useState("");

  useEffect(() => {
    getActiveStrategy()
      .then((plan) => setActivePlan(plan))
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Could not load the active plan.")
      )
      .finally(() => setPlanLoaded(true));
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setCalculating(true);
    setError(null);
    setResult(null);
    try {
      const calc = await calculateRisk({
        direction,
        symbol: symbol.trim() === "" ? undefined : symbol.trim(),
        entry: Number(entry),
        stop_loss: Number(stopLoss),
        take_profit: Number(takeProfit),
        account_balance: Number(balance),
        risk_percent: Number(riskPercent),
        min_rr: activePlan ? undefined : Number(minRr),
        max_risk_percent:
          activePlan || maxRiskPercent === ""
            ? undefined
            : Number(maxRiskPercent),
        price: price === "" ? undefined : Number(price),
        quote_rate: quoteRate === "" ? undefined : Number(quoteRate),
        tick_value: tickValue === "" ? undefined : Number(tickValue),
        tick_size: tickSize === "" ? undefined : Number(tickSize),
        strategy_id: activePlan ? activePlan.id : null,
      });
      setResult(calc);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Calculation failed.");
    } finally {
      setCalculating(false);
    }
  }

  return (
    <div>
      <p>
        Every number below comes from the backend risk engine — the
        frontend does no risk maths of its own. If the setup breaks your
        plan, the engine vetoes it with a reason instead of returning a
        trade.
      </p>

      {planLoaded && activePlan && (
        <p
          style={{
            background: "#e8f0fe",
            border: "1px solid #1a73e8",
            padding: 12,
            borderRadius: 6,
          }}
        >
          <strong>Active plan: {activePlan.name}</strong> — minimum
          risk-to-reward 1:{activePlan.minimum_rr}, maximum account risk{" "}
          {activePlan.max_account_risk_percent}%. These values are enforced
          on this calculation; the fields below are not used while a plan
          is active.
        </p>
      )}
      {planLoaded && !activePlan && (
        <p
          style={{
            background: "#fef7e0",
            border: "1px solid #f9ab00",
            padding: 12,
            borderRadius: 6,
          }}
        >
          No active plan. The calculator uses the minimum RR and maximum
          risk you enter below. Activate a plan on the Strategy tab to
          have the engine enforce it.
        </p>
      )}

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

      <form onSubmit={handleSubmit}>
        <label style={labelStyle}>
          Direction
          <select
            style={inputStyle}
            value={direction}
            onChange={(e) => setDirection(e.target.value as "BUY" | "SELL")}
          >
            <option value="BUY">BUY</option>
            <option value="SELL">SELL</option>
          </select>
        </label>
        <label style={labelStyle}>
          Entry price
          <input
            style={inputStyle}
            type="number"
            step="any"
            value={entry}
            onChange={(e) => setEntry(e.target.value)}
            required
          />
        </label>
        <label style={labelStyle}>
          Stop loss
          <input
            style={inputStyle}
            type="number"
            step="any"
            value={stopLoss}
            onChange={(e) => setStopLoss(e.target.value)}
            required
          />
        </label>
        <label style={labelStyle}>
          Take profit
          <input
            style={inputStyle}
            type="number"
            step="any"
            value={takeProfit}
            onChange={(e) => setTakeProfit(e.target.value)}
            required
          />
        </label>
        <label style={labelStyle}>
          Account balance
          <input
            style={inputStyle}
            type="number"
            step="any"
            min="0"
            value={balance}
            onChange={(e) => setBalance(e.target.value)}
            required
          />
        </label>
        <label style={labelStyle}>
          Risk on this trade (% of balance)
          <input
            style={inputStyle}
            type="number"
            step="any"
            min="0"
            max="100"
            value={riskPercent}
            onChange={(e) => setRiskPercent(e.target.value)}
            required
          />
        </label>
        {!activePlan && (
          <>
            <label style={labelStyle}>
              Minimum risk-to-reward
              <input
                style={inputStyle}
                type="number"
                step="any"
                min="0"
                value={minRr}
                onChange={(e) => setMinRr(e.target.value)}
                required
              />
            </label>
            <label style={labelStyle}>
              Maximum account risk % (optional cap)
              <input
                style={inputStyle}
                type="number"
                step="any"
                min="0"
                max="100"
                value={maxRiskPercent}
                onChange={(e) => setMaxRiskPercent(e.target.value)}
                placeholder="No cap"
              />
            </label>
          </>
        )}
        <label style={labelStyle}>
          Symbol (pip size and pip value are derived from this)
          <input
            style={inputStyle}
            type="text"
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            placeholder="EUR/USD"
            required
          />
        </label>
        <label style={labelStyle}>
          Current price of the symbol (needed for USD/JPY-style pairs)
          <input
            style={inputStyle}
            type="number"
            step="any"
            min="0"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            placeholder="e.g. 150.00 for USD/JPY"
          />
        </label>
        <label style={labelStyle}>
          Quote-to-USD rate (needed for crosses, e.g. GBP/USD for EUR/GBP)
          <input
            style={inputStyle}
            type="number"
            step="any"
            min="0"
            value={quoteRate}
            onChange={(e) => setQuoteRate(e.target.value)}
            placeholder="e.g. 1.27 for EUR/GBP"
          />
        </label>
        <label style={labelStyle}>
          MT5 tick value per lot (needed for indices such as US30)
          <input
            style={inputStyle}
            type="number"
            step="any"
            min="0"
            value={tickValue}
            onChange={(e) => setTickValue(e.target.value)}
            placeholder="SYMBOL_TRADE_TICK_VALUE"
          />
        </label>
        <label style={labelStyle}>
          MT5 tick size (used with the tick value)
          <input
            style={inputStyle}
            type="number"
            step="any"
            min="0"
            value={tickSize}
            onChange={(e) => setTickSize(e.target.value)}
            placeholder="SYMBOL_TRADE_TICK_SIZE"
          />
        </label>
        <button type="submit" style={buttonStyle} disabled={calculating}>
          {calculating ? "Calculating…" : "Calculate"}
        </button>
      </form>

      {result && (
        <div className="card" style={{ display: "grid", gap: 14 }}>
          <div
            className={`status-banner ${result.approved ? "status-buy" : "status-exit"}`}
            role="status"
          >
            <span className="status-label">
              {result.approved ? "Approved" : "Vetoed"}
            </span>
            <span className="status-instruction">
              {result.approved
                ? "Setup passes the plan."
                : "Do not take this trade."}
            </span>
          </div>
          {result.strategy_enforced && (
            <p>
              Enforced by plan <strong>{result.strategy_enforced.name}</strong>{" "}
              (min RR 1:{result.strategy_enforced.minimum_rr}, max risk{" "}
              {result.strategy_enforced.max_account_risk_percent}%).
            </p>
          )}
          <div className="levels-grid">
            <div className="stat stat-accent">
              <span className="stat-label">Position size</span>
              <span className="stat-value">
                {result.rate_needed ? "—" : result.position_size_lots}
              </span>
              <span className="stat-note">
                {result.rate_needed
                  ? "cannot be calculated yet — see below"
                  : "lots (rounded down)"}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Risk amount</span>
              <span className="stat-value">${result.risk_amount}</span>
            </div>
            <div className="stat">
              <span className="stat-label">Risk-to-reward</span>
              <span className="stat-value">1:{result.risk_reward_ratio}</span>
            </div>
            <div className="stat stat-sell">
              <span className="stat-label">Risk</span>
              <span className="stat-value">{result.risk_pips}</span>
              <span className="stat-note">pips</span>
            </div>
            <div className="stat stat-buy">
              <span className="stat-label">Reward</span>
              <span className="stat-value">{result.reward_pips}</span>
              <span className="stat-note">pips</span>
            </div>
            <div className="stat">
              <span className="stat-label">Pip value / lot</span>
              <span className="stat-value">
                {result.pip_value_per_lot === null
                  ? "—"
                  : `$${result.pip_value_per_lot}`}
              </span>
              <span className="stat-note">
                {result.pip_value_per_lot === null
                  ? "not determined"
                  : `pip size ${result.pip_size}`}
              </span>
            </div>
          </div>
          {result.rate_needed && (
            <div className="alert alert-warning" role="alert">
              <strong>Rate needed — no lot size was guessed.</strong>
              <p style={{ margin: "8px 0 0" }}>
                {result.rate_needed_reason} Fill in the missing value
                above and calculate again.
              </p>
            </div>
          )}
          {result.vetoes.length > 0 && (
            <div>
              <strong>Why it was vetoed:</strong>
              <ul>
                {result.vetoes.map((v) => (
                  <li key={v}>{v}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

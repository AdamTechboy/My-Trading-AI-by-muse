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
        <div
          style={{
            marginTop: 20,
            border: result.approved ? "2px solid #188038" : "2px solid #d93025",
            borderRadius: 8,
            padding: 16,
          }}
        >
          <h3 style={{ marginTop: 0 }}>
            {result.approved ? "Approved — setup passes the plan" : "Vetoed — do not take this trade"}
          </h3>
          {result.strategy_enforced && (
            <p>
              Enforced by plan <strong>{result.strategy_enforced.name}</strong>{" "}
              (min RR 1:{result.strategy_enforced.minimum_rr}, max risk{" "}
              {result.strategy_enforced.max_account_risk_percent}%).
            </p>
          )}
          <ul>
            <li>
              Risk: {result.risk_pips} pips · Reward: {result.reward_pips} pips
            </li>
            <li>Risk-to-reward: 1:{result.risk_reward_ratio}</li>
            <li>Risk amount: ${result.risk_amount}</li>
            <li>Pip size used: {result.pip_size}</li>
            <li>
              Pip value per lot:{" "}
              {result.pip_value_per_lot === null
                ? "not determined"
                : `$${result.pip_value_per_lot}`}
            </li>
            <li>
              Position size:{" "}
              {result.rate_needed
                ? "cannot be calculated yet — see below"
                : `${result.position_size_lots} lots (rounded down)`}
            </li>
          </ul>
          {result.rate_needed && (
            <div
              style={{
                background: "#fef7e0",
                border: "1px solid #f9ab00",
                padding: 12,
                borderRadius: 6,
                marginTop: 12,
              }}
            >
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

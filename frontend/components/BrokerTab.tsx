"use client";

import { useCallback, useEffect, useState } from "react";
import {
  getBridgeAccount,
  getBridgeHealth,
  getBridgePositions,
  getBridgeUrl,
  isBridgeOfflineError,
  setBridgeUrl,
  type MT5Account,
  type MT5BridgeHealth,
  type MT5Position,
} from "../lib/mt5-bridge";
import {
  brokerTick,
  cancelBrokerOrder,
  closeBrokerPosition,
  getBrokerAccount,
  getBrokerStatus,
  listBrokerOrders,
  listBrokerPositions,
  listTradePlans,
  placeBrokerOrder,
  type BrokerAccount,
  type BrokerOrder,
  type BrokerPosition,
  type BrokerStatus,
  type TradePlan,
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

const PAPER_STYLE: React.CSSProperties = {
  background: "#e8f0fe",
  border: "1px solid #1a73e8",
  color: "#174ea6",
};

const LIVE_STYLE: React.CSSProperties = {
  background: "#fce8e6",
  border: "1px solid #d93025",
  color: "#a50e0e",
};

export default function BrokerTab() {
  const [status, setStatus] = useState<BrokerStatus | null>(null);
  const [account, setAccount] = useState<BrokerAccount | null>(null);
  const [orders, setOrders] = useState<BrokerOrder[]>([]);
  const [positions, setPositions] = useState<BrokerPosition[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);

  // Place-order form.
  const [tradePlans, setTradePlans] = useState<TradePlan[]>([]);
  const [tradePlanId, setTradePlanId] = useState("");
  const [brokerChoice, setBrokerChoice] = useState<"paper" | "live">("paper");
  const [entryType, setEntryType] = useState<"market" | "limit">("market");
  const [direction, setDirection] = useState<"BUY" | "SELL">("BUY");
  const [instrument, setInstrument] = useState("EUR/USD");
  const [entry, setEntry] = useState("1.08500");
  const [stopLoss, setStopLoss] = useState("1.08300");
  const [takeProfit, setTakeProfit] = useState("1.08900");
  const [useManualLevels, setUseManualLevels] = useState(false);
  const [liveReview, setLiveReview] = useState(false);
  const [liveConfirmed, setLiveConfirmed] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [placing, setPlacing] = useState(false);
  const [lastPlaced, setLastPlaced] = useState<BrokerOrder | null>(null);

  // Close-position form.
  const [closingId, setClosingId] = useState<string | null>(null);
  const [closePrice, setClosePrice] = useState("");

  // Price tick form (fills pending paper limit orders).
  const [tickInstrument, setTickInstrument] = useState("EUR/USD");
  const [tickPrice, setTickPrice] = useState("");
  const [tickResult, setTickResult] = useState<string | null>(null);

  // MT5 bridge (Feature 7) — read-only local service. D2 is still
  // open, so the order placement above is untouched; this section
  // only READS from the user's own MT5 terminal.
  const [bridgeUrlInput, setBridgeUrlInput] = useState(getBridgeUrl());
  const [bridgeHealth, setBridgeHealth] = useState<MT5BridgeHealth | null>(
    null
  );
  const [bridgeAccount, setBridgeAccount] = useState<MT5Account | null>(null);
  const [bridgePositions, setBridgePositions] = useState<MT5Position[]>([]);
  const [bridgeChecked, setBridgeChecked] = useState(false);
  const [bridgeLoading, setBridgeLoading] = useState(false);
  const [bridgeOffline, setBridgeOffline] = useState(false);
  const [bridgeError, setBridgeError] = useState<string | null>(null);

  const checkBridge = useCallback(async () => {
    setBridgeLoading(true);
    setBridgeError(null);
    setBridgeOffline(false);
    try {
      const url = setBridgeUrl(bridgeUrlInput);
      setBridgeUrlInput(url);
      const health = await getBridgeHealth(url);
      setBridgeHealth(health);
      if (health.terminal_connected) {
        const [acct, pos] = await Promise.all([
          getBridgeAccount(url),
          getBridgePositions(url),
        ]);
        setBridgeAccount(acct);
        setBridgePositions(pos);
      } else {
        setBridgeAccount(null);
        setBridgePositions([]);
        setBridgeError(
          health.error ?? "MT5 terminal is not connected."
        );
      }
    } catch (err) {
      setBridgeHealth(null);
      setBridgeAccount(null);
      setBridgePositions([]);
      setBridgeOffline(isBridgeOfflineError(err));
      setBridgeError(
        err instanceof Error ? err.message : "Could not reach the bridge."
      );
    } finally {
      setBridgeLoading(false);
      setBridgeChecked(true);
    }
  }, [bridgeUrlInput]);

  const loadAll = useCallback(async () => {
    try {
      const [s, a, o, p] = await Promise.all([
        getBrokerStatus(),
        getBrokerAccount("paper"),
        listBrokerOrders("paper"),
        listBrokerPositions("paper"),
      ]);
      setStatus(s);
      setAccount(a);
      setOrders(o);
      setPositions(p);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the broker.");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    loadAll();
    listTradePlans()
      .then((plans) =>
        setTradePlans(plans.filter((p) => p.status !== "closed"))
      )
      .catch(() => {});
  }, [loadAll]);

  async function handlePlace() {
    setPlacing(true);
    setFormError(null);
    setLastPlaced(null);
    try {
      const result = await placeBrokerOrder({
        trade_plan_id:
          !useManualLevels && tradePlanId ? tradePlanId : null,
        broker: brokerChoice,
        entry_type: entryType,
        direction: useManualLevels ? direction : undefined,
        instrument: useManualLevels ? instrument.trim() : undefined,
        entry: useManualLevels ? Number(entry) : undefined,
        stop_loss: useManualLevels ? Number(stopLoss) : undefined,
        take_profit: useManualLevels ? Number(takeProfit) : undefined,
        live_trading_confirmed:
          brokerChoice === "live" ? liveConfirmed : false,
      });
      setLastPlaced(result.order);
      setLiveReview(false);
      setLiveConfirmed(false);
      await loadAll();
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : "Could not place the order."
      );
    } finally {
      setPlacing(false);
    }
  }

  async function handleCancel(order: BrokerOrder) {
    setActing(true);
    setActionError(null);
    try {
      const updated = await cancelBrokerOrder(order.id, order.broker);
      setOrders((prev) =>
        prev.map((o) => (o.id === updated.id ? updated : o))
      );
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not cancel the order."
      );
    } finally {
      setActing(false);
    }
  }

  async function handleClose(position: BrokerPosition) {
    setActing(true);
    setActionError(null);
    try {
      const price = closePrice.trim() === "" ? undefined : Number(closePrice);
      const updated = await closeBrokerPosition(
        position.id,
        price,
        position.broker,
        position.direction
      );
      setPositions((prev) =>
        prev.map((p) => (p.id === updated.id ? updated : p))
      );
      setClosingId(null);
      setClosePrice("");
      await loadAll();
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not close the position."
      );
    } finally {
      setActing(false);
    }
  }

  async function handleTick() {
    setActing(true);
    setActionError(null);
    setTickResult(null);
    try {
      const result = await brokerTick(
        tickInstrument.trim(),
        Number(tickPrice)
      );
      setTickResult(
        result.filled.length > 0
          ? `Filled ${result.filled.length} pending limit order(s).`
          : "No pending limit order was crossed by that price."
      );
      await loadAll();
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Tick failed."
      );
    } finally {
      setActing(false);
    }
  }

  const liveConfigured = status?.live.configured ?? false;
  const liveEnabled = status?.live.live_trading_enabled ?? false;

  return (
    <div>
      <h2>Broker</h2>
      <p>
        Place and manage orders through a broker, with the risk engine
        as the gate. <strong>Paper trading is the default</strong> —
        simulated execution, labelled PAPER everywhere, never a real
        broker. A live order needs OANDA practice credentials, live
        trading explicitly enabled, and your explicit confirmation on
        the order itself. Nothing auto-executes: the loop proposes and
        instructs; an order is placed only when you ask for it.
      </p>

      {!loaded && <p>Loading broker…</p>}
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
          <strong>Could not load the broker:</strong> {error}
        </div>
      )}

      {status && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>Broker status</h3>
          <p style={{ fontSize: 14 }}>
            <span
              style={{
                ...PAPER_STYLE,
                padding: "2px 8px",
                borderRadius: 4,
                fontWeight: 600,
              }}
            >
              PAPER — default
            </span>{" "}
            Simulated execution, always available.{" "}
            <span
              style={{
                ...(liveConfigured ? LIVE_STYLE : {}),
                padding: "2px 8px",
                borderRadius: 4,
                fontWeight: 600,
                border: "1px solid #ccc",
              }}
            >
              LIVE (OANDA practice):{" "}
              {liveConfigured ? "connected" : "not configured"}
            </span>{" "}
            Live trading:{" "}
            <strong>{liveEnabled ? "ON" : "OFF"}</strong>
          </p>
          <p style={{ fontSize: 13, color: "#555" }}>{status.warning}</p>
          {!liveConfigured && (
            <p style={{ fontSize: 13 }}>
              To connect OANDA practice: create a practice account, generate
              a token in the OANDA Hub, and set{" "}
              <code>OANDA_API_KEY</code> and <code>OANDA_ACCOUNT_ID</code>{" "}
              on the backend — then set{" "}
              <code>LIVE_TRADING_ENABLED=true</code> only when you want
              real orders to be possible at all.
            </p>
          )}
        </div>
      )}

      {account && (
        <div
          style={{
            ...PAPER_STYLE,
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>
            Paper account — simulated, not real money
          </h3>
          <p style={{ fontSize: 14 }}>
            Balance:{" "}
            <strong>
              {account.currency} {account.balance}
            </strong>{" "}
            · Open positions: {account.open_positions}
          </p>
          <p style={{ fontSize: 13 }}>{account.note}</p>
        </div>
      )}

      <div
        style={{
          border: "1px solid #ccc",
          borderRadius: 8,
          padding: 16,
          marginBottom: 20,
        }}
      >
        <h3 style={{ marginTop: 0 }}>MT5 bridge — read-only</h3>
        <p style={{ fontSize: 13, color: "#555" }}>
          A small service on your own machine that reads candles,
          account and positions from your MT5 terminal. It can never
          place, modify or close a trade. When the bridge is offline,
          the app falls back to chart screenshots — nothing else
          changes.
        </p>
        <label style={labelStyle}>
          Bridge URL
          <input
            style={inputStyle}
            value={bridgeUrlInput}
            onChange={(e) => setBridgeUrlInput(e.target.value)}
            placeholder="http://127.0.0.1:8001"
          />
        </label>
        <button
          style={{ ...buttonStyle, marginRight: 8 }}
          disabled={bridgeLoading}
          onClick={checkBridge}
        >
          {bridgeLoading ? "Checking…" : "Check bridge"}
        </button>
        <button
          style={buttonStyle}
          disabled={bridgeLoading}
          onClick={() => {
            setBridgeChecked(false);
            setBridgeHealth(null);
            setBridgeAccount(null);
            setBridgePositions([]);
            setBridgeError(null);
            setBridgeOffline(false);
          }}
        >
          Clear
        </button>
        {!bridgeChecked && !bridgeLoading && (
          <p style={{ fontSize: 14, color: "#555" }}>
            Not checked yet. Start the bridge on your Windows PC (
            <code>mt5-bridge</code>) and check it here.
          </p>
        )}
        {bridgeChecked && bridgeError && (
          <div
            style={{
              background: "#fde8e8",
              border: "1px solid #e57373",
              borderRadius: 6,
              padding: 12,
              marginTop: 12,
            }}
          >
            <strong>
              {bridgeOffline
                ? "Bridge offline — falling back to screenshots."
                : "Bridge is up, but the terminal is not connected."}
            </strong>
            <p style={{ fontSize: 13, marginBottom: 0 }}>{bridgeError}</p>
          </div>
        )}
        {bridgeChecked && bridgeHealth?.terminal_connected && (
          <div style={{ marginTop: 12 }}>
            <p style={{ fontSize: 14 }}>
              <strong>Online</strong> — terminal connected:{" "}
              {bridgeHealth.terminal?.name} (
              {bridgeHealth.terminal?.company}, build{" "}
              {bridgeHealth.terminal?.build})
            </p>
            {bridgeAccount && (
              <p style={{ fontSize: 14 }}>
                MT5 account {bridgeAccount.login} · Balance:{" "}
                <strong>
                  {bridgeAccount.currency} {bridgeAccount.balance}
                </strong>{" "}
                · Equity:{" "}
                <strong>
                  {bridgeAccount.currency} {bridgeAccount.equity}
                </strong>{" "}
                · Server: {bridgeAccount.server}
              </p>
            )}
            <h4 style={{ marginBottom: 8 }}>
              Open positions in MT5 (read-only)
            </h4>
            {bridgePositions.length === 0 && (
              <p style={{ fontSize: 14, color: "#555" }}>
                No open positions in MT5.
              </p>
            )}
            <ul style={{ fontSize: 14 }}>
              {bridgePositions.map((p) => (
                <li key={p.ticket}>
                  {p.type} {p.symbol} · {p.volume} lots · open{" "}
                  {p.price_open} → {p.price_current} · SL {p.sl} · TP{" "}
                  {p.tp} · profit {p.profit}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      <div
        style={{
          border: "1px solid #ccc",
          borderRadius: 8,
          padding: 16,
          marginBottom: 20,
        }}
      >
        <h3 style={{ marginTop: 0 }}>Place an order</h3>
        <p style={{ fontSize: 13, color: "#555" }}>
          The levels are re-validated by the backend risk engine under
          the enforcing plan&apos;s rules. A vetoed setup places no
          order. A trade plan that already has an order linked returns
          that order instead of placing a second one.
        </p>
        <div style={{ marginBottom: 12, fontSize: 14 }}>
          <label style={{ marginRight: 16 }}>
            <input
              type="radio"
              checked={brokerChoice === "paper"}
              onChange={() => {
                setBrokerChoice("paper");
                setLiveReview(false);
                setLiveConfirmed(false);
              }}
            />{" "}
            <span
              style={{ ...PAPER_STYLE, padding: "2px 6px", borderRadius: 4 }}
            >
              PAPER — simulated
            </span>
          </label>
          <label>
            <input
              type="radio"
              checked={brokerChoice === "live"}
              onChange={() => setBrokerChoice("live")}
            />{" "}
            <span
              style={{ ...LIVE_STYLE, padding: "2px 6px", borderRadius: 4 }}
            >
              LIVE — real OANDA practice order
            </span>
          </label>
        </div>
        {brokerChoice === "live" && !liveConfigured && (
          <p style={{ color: "#b3261e", fontSize: 14 }}>
            Live is not configured: OANDA credentials are missing on the
            backend. A live order will be refused with a 503 — it will
            not fall back to paper.
          </p>
        )}
        {brokerChoice === "live" && liveConfigured && !liveEnabled && (
          <p style={{ color: "#b3261e", fontSize: 14 }}>
            Live trading is OFF on the backend
            (LIVE_TRADING_ENABLED is not true). A live order will be
            refused — it will not be placed, and it will not be
            downgraded to paper.
          </p>
        )}
        <label style={labelStyle}>
          <input
            type="checkbox"
            checked={useManualLevels}
            onChange={(e) => setUseManualLevels(e.target.checked)}
          />{" "}
          Manual levels instead of a trade plan (validated the same way)
        </label>
        {!useManualLevels && (
          <label style={labelStyle}>
            Trade plan
            <select
              style={inputStyle}
              value={tradePlanId}
              onChange={(e) => setTradePlanId(e.target.value)}
            >
              <option value="">Choose a trade plan…</option>
              {tradePlans.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.direction} {p.instrument} @ {p.entry} (RR 1:
                  {p.risk_reward_ratio}) — {p.status}
                </option>
              ))}
            </select>
          </label>
        )}
        {useManualLevels && (
          <>
            <div style={{ display: "flex", gap: 8 }}>
              <label style={{ ...labelStyle, flex: 1 }}>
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
              <label style={{ ...labelStyle, flex: 1 }}>
                Instrument
                <input
                  style={inputStyle}
                  value={instrument}
                  onChange={(e) => setInstrument(e.target.value)}
                />
              </label>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <label style={{ ...labelStyle, flex: 1 }}>
                Entry
                <input
                  style={inputStyle}
                  value={entry}
                  onChange={(e) => setEntry(e.target.value)}
                  inputMode="decimal"
                />
              </label>
              <label style={{ ...labelStyle, flex: 1 }}>
                Stop loss
                <input
                  style={inputStyle}
                  value={stopLoss}
                  onChange={(e) => setStopLoss(e.target.value)}
                  inputMode="decimal"
                />
              </label>
              <label style={{ ...labelStyle, flex: 1 }}>
                Take profit
                <input
                  style={inputStyle}
                  value={takeProfit}
                  onChange={(e) => setTakeProfit(e.target.value)}
                  inputMode="decimal"
                />
              </label>
            </div>
          </>
        )}
        <label style={labelStyle}>
          Entry type
          <select
            style={inputStyle}
            value={entryType}
            onChange={(e) =>
              setEntryType(e.target.value as "market" | "limit")
            }
          >
            <option value="market">
              Market — fills immediately at the requested price (paper
              assumption)
            </option>
            <option value="limit">
              Limit — fills only when a price tick crosses it
            </option>
          </select>
        </label>

        {brokerChoice === "live" && !liveReview && (
          <button
            style={buttonStyle}
            onClick={() => setLiveReview(true)}
            disabled={placing}
          >
            Review live order…
          </button>
        )}
        {brokerChoice === "live" && liveReview && (
          <div
            style={{
              ...LIVE_STYLE,
              borderRadius: 6,
              padding: 12,
              marginBottom: 12,
            }}
          >
            <strong>
              This will place a REAL order with OANDA (practice account).
            </strong>
            <p style={{ fontSize: 14 }}>
              {useManualLevels
                ? `${direction} ${instrument} @ ${entry}, SL ${stopLoss}, TP ${takeProfit}`
                : `From trade plan ${tradePlanId || "—"}`}
              {" · "}
              {entryType === "market" ? "market" : "limit"} ·{" "}
              {entryType === "limit"
                ? "fills only when the price crosses the limit"
                : "fills at the market price"}
            </p>
            <label style={{ fontSize: 14 }}>
              <input
                type="checkbox"
                checked={liveConfirmed}
                onChange={(e) => setLiveConfirmed(e.target.checked)}
              />{" "}
              I understand this is a real broker order (practice funds),
              not a paper trade, and I want it placed.
            </label>
            <div style={{ marginTop: 8 }}>
              <button
                style={{ ...buttonStyle, marginRight: 8 }}
                disabled={placing || !liveConfirmed}
                onClick={handlePlace}
              >
                {placing ? "Placing…" : "Place live order"}
              </button>
              <button
                style={buttonStyle}
                onClick={() => {
                  setLiveReview(false);
                  setLiveConfirmed(false);
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        )}
        {brokerChoice === "paper" && (
          <button style={buttonStyle} disabled={placing} onClick={handlePlace}>
            {placing ? "Placing…" : "Place paper order"}
          </button>
        )}
        {formError && (
          <p style={{ color: "#b3261e" }}>
            <strong>Refused:</strong> {formError}
          </p>
        )}
        {lastPlaced && (
          <p style={{ color: "#188038" }}>
            Order {lastPlaced.status === "filled" ? "filled" : "placed"}:{" "}
            {lastPlaced.direction} {lastPlaced.instrument} @{" "}
            {lastPlaced.filled_price ?? lastPlaced.entry_price},{" "}
            {lastPlaced.units_lots} lots —{" "}
            <strong>{lastPlaced.simulated ? "PAPER" : "LIVE"}</strong>.
          </p>
        )}
      </div>

      <div style={{ marginBottom: 20 }}>
        <h3>Open positions</h3>
        {positions.filter((p) => p.status === "open").length === 0 && (
          <p style={{ fontSize: 14, color: "#555" }}>No open positions.</p>
        )}
        {positions
          .filter((p) => p.status === "open")
          .map((p) => (
            <div
              key={p.id}
              style={{
                ...(p.simulated ? PAPER_STYLE : LIVE_STYLE),
                borderRadius: 8,
                padding: 12,
                marginBottom: 8,
              }}
            >
              <strong>{p.simulated ? "PAPER" : "LIVE"}</strong> ·{" "}
              {p.direction} {p.instrument} · {p.units_lots} lots · entry{" "}
              {p.entry_price} · SL {p.stop_loss} · TP {p.take_profit}
              {p.unrealised_pnl_r !== null &&
                ` · unrealised ${p.unrealised_pnl_r > 0 ? "+" : ""}${p.unrealised_pnl_r}R`}
              <div style={{ marginTop: 8 }}>
                {closingId === p.id ? (
                  <>
                    <input
                      style={{ ...inputStyle, maxWidth: 180 }}
                      value={closePrice}
                      onChange={(e) => setClosePrice(e.target.value)}
                      placeholder="Exit price (blank = last price)"
                      inputMode="decimal"
                    />{" "}
                    <button
                      style={{ ...buttonStyle, marginRight: 8 }}
                      disabled={acting}
                      onClick={() => handleClose(p)}
                    >
                      Confirm close
                    </button>
                    <button
                      style={buttonStyle}
                      onClick={() => {
                        setClosingId(null);
                        setClosePrice("");
                      }}
                    >
                      Cancel
                    </button>
                  </>
                ) : (
                  <button
                    style={buttonStyle}
                    disabled={acting}
                    onClick={() => setClosingId(p.id)}
                  >
                    Close position…
                  </button>
                )}
              </div>
            </div>
          ))}
        {positions.filter((p) => p.status === "closed").length > 0 && (
          <>
            <h4>Closed positions</h4>
            <ul style={{ fontSize: 14 }}>
              {positions
                .filter((p) => p.status === "closed")
                .map((p) => (
                  <li key={p.id}>
                    {p.simulated ? "PAPER" : "LIVE"} · {p.direction}{" "}
                    {p.instrument} · exit {p.exit_price} ·{" "}
                    {p.outcome_r !== null
                      ? `${p.outcome_r > 0 ? "+" : ""}${p.outcome_r}R`
                      : "—"}
                  </li>
                ))}
            </ul>
          </>
        )}
      </div>

      <div style={{ marginBottom: 20 }}>
        <h3>Orders</h3>
        {orders.length === 0 && (
          <p style={{ fontSize: 14, color: "#555" }}>No orders yet.</p>
        )}
        <ul style={{ listStyle: "none", padding: 0 }}>
          {orders.map((o) => (
            <li key={o.id} style={{ marginBottom: 8 }}>
              <div
                style={{
                  ...(o.simulated ? PAPER_STYLE : LIVE_STYLE),
                  borderRadius: 8,
                  padding: 12,
                }}
              >
                <strong>{o.simulated ? "PAPER" : "LIVE"}</strong> ·{" "}
                {o.direction} {o.instrument} · {o.entry_type} ·{" "}
                {o.units_lots} lots · entry {o.entry_price} · SL{" "}
                {o.stop_loss} · TP {o.take_profit} ·{" "}
                <strong>{o.status}</strong>
                {o.filled_price !== null && ` · filled @ ${o.filled_price}`}
                {o.status === "pending" && (
                  <div style={{ marginTop: 8 }}>
                    <button
                      style={buttonStyle}
                      disabled={acting}
                      onClick={() => handleCancel(o)}
                    >
                      Cancel order
                    </button>
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
        {actionError && <p style={{ color: "#b3261e" }}>{actionError}</p>}
      </div>

      <div
        style={{
          border: "1px solid #ccc",
          borderRadius: 8,
          padding: 16,
          marginBottom: 20,
        }}
      >
        <h3 style={{ marginTop: 0 }}>Feed a price tick (paper)</h3>
        <p style={{ fontSize: 13, color: "#555" }}>
          A tick fills pending paper limit orders when the price crosses
          their limit, and updates open positions&apos; unrealised P&amp;L
          in R. The monitoring loop never does this on its own.
        </p>
        <div style={{ display: "flex", gap: 8 }}>
          <label style={{ ...labelStyle, flex: 1 }}>
            Instrument
            <input
              style={inputStyle}
              value={tickInstrument}
              onChange={(e) => setTickInstrument(e.target.value)}
            />
          </label>
          <label style={{ ...labelStyle, flex: 1 }}>
            Price
            <input
              style={inputStyle}
              value={tickPrice}
              onChange={(e) => setTickPrice(e.target.value)}
              inputMode="decimal"
            />
          </label>
        </div>
        <button style={buttonStyle} disabled={acting} onClick={handleTick}>
          Send tick
        </button>
        {tickResult && <p style={{ fontSize: 14 }}>{tickResult}</p>}
      </div>

      <button style={buttonStyle} onClick={loadAll}>
        Refresh
      </button>
    </div>
  );
}

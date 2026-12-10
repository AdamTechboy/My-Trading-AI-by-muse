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
  getBrokerAccount,
  getBrokerStatus,
  listBrokerPositions,
  type BrokerAccount,
  type BrokerPosition,
  type BrokerStatus,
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
  const [liveAccount, setLiveAccount] = useState<BrokerAccount | null>(null);
  const [positions, setPositions] = useState<BrokerPosition[]>([]);
  const [livePositions, setLivePositions] = useState<BrokerPosition[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // MT5 bridge (Feature 7) — read-only local service. This section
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
      const [s, a, p] = await Promise.all([
        getBrokerStatus(),
        getBrokerAccount("paper"),
        listBrokerPositions("paper"),
      ]);
      setStatus(s);
      setAccount(a);
      setPositions(p);
      // Live (OANDA practice) reads are optional: without
      // credentials the backend answers 503, and the tab simply
      // shows the live side as not configured.
      try {
        const [liveAcct, livePos] = await Promise.all([
          getBrokerAccount("live"),
          listBrokerPositions("live"),
        ]);
        setLiveAccount(liveAcct);
        setLivePositions(livePos);
      } catch {
        setLiveAccount(null);
        setLivePositions([]);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the broker.");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const liveConfigured = status?.live.configured ?? false;

  return (
    <div>
      <h2>Broker</h2>
      <p>
        Read-only broker desk. <strong>The app never places, modifies
        or cancels orders</strong> — take any trade in your own broker
        and record it from the Monitoring tab. What you see here is
        account state and open positions only: the paper account
        (simulated, labelled PAPER everywhere, never real money), your
        MT5 terminal through the local bridge, and the OANDA practice
        account when it is configured.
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
            Simulated account, always available.{" "}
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
            </span>
          </p>
          <p style={{ fontSize: 13, color: "#555" }}>{status.warning}</p>
          {!liveConfigured && (
            <p style={{ fontSize: 13 }}>
              To connect OANDA practice: create a practice account, generate
              a token in the OANDA Hub, and set{" "}
              <code>OANDA_API_KEY</code> and <code>OANDA_ACCOUNT_ID</code>{" "}
              on the backend. The credentials are only used to read the
              practice account and open positions.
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

      {liveAccount && (
        <div
          style={{
            ...LIVE_STYLE,
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>
            OANDA practice account — read-only
          </h3>
          <p style={{ fontSize: 14 }}>
            Balance:{" "}
            <strong>
              {liveAccount.currency} {liveAccount.balance}
            </strong>
            {liveAccount.nav !== undefined &&
              liveAccount.nav !== null && (
                <>
                  {" "}· NAV:{" "}
                  <strong>
                    {liveAccount.currency} {liveAccount.nav}
                  </strong>
                </>
              )}
            {liveAccount.margin_available !== undefined &&
              liveAccount.margin_available !== null && (
                <>
                  {" "}· Margin available:{" "}
                  <strong>
                    {liveAccount.currency} {liveAccount.margin_available}
                  </strong>
                </>
              )}
          </p>
          <p style={{ fontSize: 13 }}>{liveAccount.note}</p>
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

      <div style={{ marginBottom: 20 }}>
        <h3>Open positions (read-only)</h3>
        {positions.filter((p) => p.status === "open").length === 0 &&
          livePositions.filter((p) => p.status === "open").length ===
            0 && (
            <p style={{ fontSize: 14, color: "#555" }}>
              No open positions.
            </p>
          )}
        {[...positions, ...livePositions]
          .filter((p) => p.status === "open")
          .map((p) => (
            <div
              key={`${p.broker}-${p.id}`}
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
            </div>
          ))}
        {[...positions, ...livePositions].filter(
          (p) => p.status === "closed"
        ).length > 0 && (
          <>
            <h4>Closed positions</h4>
            <ul style={{ fontSize: 14 }}>
              {[...positions, ...livePositions]
                .filter((p) => p.status === "closed")
                .map((p) => (
                  <li key={`${p.broker}-${p.id}`}>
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

      <button style={buttonStyle} onClick={loadAll}>
        Refresh
      </button>
    </div>
  );
}

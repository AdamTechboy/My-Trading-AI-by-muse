"use client";
// Phase R5 split: presentational panels extracted from
// MonitoringTab. State/handlers stay in MonitoringTab and arrive
// via ctx so the session state machine is never duplicated.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { formatPrice } from "../../lib/price-format";
import { StatusBadge, StatusBanner, StickyStatusBar } from "../StatusBanner";
import { DataFirstPanel } from "../DataFirstPanel";
import { eventTypeLabel, workerStatusLabel } from "../../lib/session-events";
import { declineMonitoringEntry, resetMonitoringSession, stopMonitoringSession } from "../../lib/api";
import { otherTimeframes, snapshotAgeSeconds } from "../../lib/multi-timeframe";

const inputStyle: React.CSSProperties = { width: "100%", padding: "8px", boxSizing: "border-box", fontSize: 15 };
const labelStyle: React.CSSProperties = { display: "block", marginBottom: 12, fontSize: 14 };
const buttonStyle: React.CSSProperties = { padding: "8px 14px", fontSize: 14, cursor: "pointer" };

export function StartSessionPanel({ ctx }: { ctx: any }) {
  const { activePlan, buttonStyle, creating, data, error, feedMode, formError, id, inputStyle, instrument, labelStyle, liveActive, loaded, plan, price, prices, selected, session, sessions, setActionError, setFeedMode, setInstrument, setSelected, setShowForm, setSimulationPrices, setTickConditions, setTimeframe, setTradePlanId, showForm, simulationPrices, startSession, stopLiveShare, tick, timeframe, tradePlanId, tradePlans } = ctx;
  return (
    <>
      {!loaded && <p className="loading-note">Loading sessions…</p>}
      {error && <p className="alert alert-error" role="alert">{error}</p>}

      <button
        type="button"
        className={showForm ? undefined : "btn-primary"}
        onClick={() => setShowForm((v: boolean) => !v)}
      >
        {showForm ? "Hide form" : "Start a session"}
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
          <h3 style={{ marginTop: 0 }}>Start session</h3>
          <p style={{ fontSize: 14, margin: "0 0 12px" }}>
            Trading plan:{" "}
            <strong>
              {activePlan
                ? `${activePlan.name} (${activePlan.strategy})`
                : "active plan"}
            </strong>{" "}
            — new sessions always use the active plan. Change it on
            the Plans.
          </p>
          <label style={labelStyle}>
            Setup to manage (optional)
            <select
              style={inputStyle}
              value={tradePlanId}
              onChange={(e) => setTradePlanId(e.target.value)}
            >
              <option value="">None — the loop manages from the tick levels</option>
              {tradePlans.map((p: any) => (
                <option key={p.id} value={p.id}>
                  {p.direction} {p.instrument} @ {formatPrice(p.entry, p.instrument)} (RR 1:{p.risk_reward_ratio})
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
          {sessions.map((s: any) => (
            <button
              key={s.id}
              type="button"
              aria-pressed={selected?.id === s.id}
              onClick={() => {
                if (liveActive && s.id !== selected?.id) stopLiveShare();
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

    </>
  );
}

export function SessionHeaderPanel({ ctx }: { ctx: any }) {
  const { acting, buttonStyle, closeResult, closeTradeAction, confirmEntry, exitPrice, id, inputStyle, instrument, latest, liveSpoken, liveStatus, loadSession, loadTakenEntry, monitor, now, open, price, runAction, selected, session, setExitPrice, setShowCloseForm, showCloseForm, takeTrade, takenEntry, text, timeframe } = ctx;
  return (
    <>
      {selected && (
        <div className="card" style={{ display: "grid", gap: 14 }}>
          <StickyStatusBar
            status={liveStatus ?? selected.state}
            text={
              liveSpoken ??
              (latest ? latest.instruction : selected.feed_label)
            }
          />
          <h3 style={{ marginTop: 0 }}>
            {selected.instrument} {selected.timeframe} — {selected.strategy_name}
          </h3>
          <p>
            <StatusBadge status={selected.state} />{" "}
            <span className="muted-note">{selected.feed_label}</span>
          </p>
          <p style={{ fontSize: 14 }}>
            Last price:{" "}
            {formatPrice(selected.last_price, selected.instrument)}
            {selected.last_price !== null &&
              (selected.price_simulated ? " (simulated)" : " (live)")}
            {" · "}Trades today: {selected.trades_today}
            {selected.outcome_r !== null &&
              ` · Last outcome: ${selected.outcome_r > 0 ? "+" : ""}${selected.outcome_r}R`}
          </p>

          {latest && (
            <StatusBanner
              status={latest.state}
              instruction={latest.instruction}
              reasons={[`Rule: ${latest.rule}`, ...latest.reasons]}
            />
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
                {selected.kill_conditions.map((k: any) => (
                  <li key={k}>{k}</li>
                ))}
              </ul>
            </div>
          )}

          {selected.levels && (
            <div>
              <strong>Levels</strong>
              <div className="levels-grid">
                <div className="stat stat-accent">
                  <span className="stat-label">Entry</span>
                  <span className="stat-value">{formatPrice(selected.levels.entry, selected.instrument)}</span>
                </div>
                <div className="stat stat-sell">
                  <span className="stat-label">
                    {selected.trade?.trailing_stop
                      ? "Stop loss (trailed)"
                      : "Stop loss"}
                  </span>
                  <span className="stat-value">{formatPrice(selected.trade?.stop_loss ?? selected.levels.stop_loss, selected.instrument)}</span>
                </div>
                <div className="stat stat-buy">
                  <span className="stat-label">Take profit</span>
                  <span className="stat-value">{formatPrice(selected.levels.take_profit, selected.instrument)}</span>
                </div>
                {selected.risk && (
                  <>
                    <div className="stat">
                      <span className="stat-label">Risk-to-reward</span>
                      <span className="stat-value">
                        1:{selected.risk.risk_reward_ratio}
                      </span>
                    </div>
                    <div className="stat">
                      <span className="stat-label">Risk amount</span>
                      <span className="stat-value">
                        ${selected.risk.risk_amount}
                      </span>
                    </div>
                    <div className="stat stat-accent">
                      <span className="stat-label">Position size</span>
                      <span className="stat-value">
                        {selected.risk.position_size_lots}
                      </span>
                      <span className="stat-note">lots</span>
                    </div>
                  </>
                )}
              </div>
            </div>
          )}

          {selected.state === "CONFIRMATION" && (
            <div style={{ marginBottom: 12 }}>
              <button
                type="button"
                className="btn-primary"
                style={{ marginRight: 8 }}
                disabled={acting}
                onClick={confirmEntry}
              >
                Confirm entry
              </button>
              <button
                className="btn-buy"
                style={{ marginRight: 8 }}
                disabled={acting}
                onClick={takeTrade}
              >
                I took this trade
              </button>
              <button
                style={buttonStyle}
                disabled={acting}
                onClick={() => runAction(declineMonitoringEntry)}
              >
                Decline — no chasing
              </button>
              <p style={{ fontSize: 13, color: "#555", margin: "8px 0 0" }}>
                “I took this trade” logs it in the journal from the
                validated entry, stop loss and take profit — the app
                never places trades. Confirming alone does not log it.
              </p>
            </div>
          )}

          {(selected.state === "IN_TRADE" ||
            selected.state === "MANAGING") && (
            <div style={{ marginBottom: 12 }}>
              {takenEntry ? (
                <p style={{ fontSize: 14, margin: "0 0 8px" }}>
                  <strong>Trade logged in the journal — open.</strong>{" "}
                  {takenEntry.direction} {takenEntry.instrument} @{" "}
                  {formatPrice(takenEntry.entry, takenEntry.instrument)}, stop loss {formatPrice(takenEntry.stop_loss, takenEntry.instrument)},
                  take profit {formatPrice(takenEntry.take_profit, takenEntry.instrument)}
                  {takenEntry.lots != null &&
                    `, ${takenEntry.lots} lots`}
                  . The monitor now runs on the fast 8s cadence and the
                  AI manages it: HOLD, MOVE STOP, TAKE PARTIAL, EXIT.
                </p>
              ) : (
                <>
                  <button
                    style={{
                      ...buttonStyle,
                      marginRight: 8,
                      background: "#188038",
                      color: "#fff",
                    }}
                    disabled={acting}
                    onClick={takeTrade}
                  >
                    I took this trade
                  </button>
                  <span style={{ fontSize: 13, color: "#555" }}>
                    Log this trade in the journal (from the validated
                    levels) — the app never places trades.
                  </span>
                  <br />
                </>
              )}
              <button
                style={{ ...buttonStyle, marginTop: 8 }}
                disabled={acting}
                onClick={() => setShowCloseForm((v: boolean) => !v)}
              >
                I closed it
              </button>
              {showCloseForm && (
                <span style={{ marginLeft: 8 }}>
                  <label style={{ fontSize: 14 }}>
                    Exit price{" "}
                    <input
                      style={{ ...inputStyle, width: 140 }}
                      value={exitPrice}
                      onChange={(e) => setExitPrice(e.target.value)}
                      placeholder="e.g. 1.08900"
                      inputMode="decimal"
                    />
                  </label>{" "}
                  <button
                    style={buttonStyle}
                    disabled={acting}
                    onClick={closeTradeAction}
                  >
                    Close trade
                  </button>
                </span>
              )}
              {closeResult && (
                <p style={{ color: "#188038", fontSize: 14 }}>
                  {closeResult}
                </p>
              )}
            </div>
          )}

          {selected.state === "EXITED" && closeResult && (
            <p style={{ color: "#188038", fontSize: 14 }}>{closeResult}</p>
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
              onClick={() => {
                loadSession(selected.id);
                void loadTakenEntry(selected.id);
              }}
            >
              Refresh
            </button>
          </div>
        </div>
      )}
    </>
  );
}


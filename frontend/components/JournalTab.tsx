"use client";

import { useCallback, useEffect, useState } from "react";
import {
  deleteJournalEntry,
  listJournal,
  type JournalEntry,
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

const SOURCE_LABELS: Record<string, string> = {
  trade_plan_close: "Trade plan closed",
  monitoring_exit: "Monitoring exit",
  voice_log: "Voice log",
  broker_close: "Paper position closed",
  user_took_trade: "Trade taken by trader",
  user_closed_trade: "Trade closed by trader",
};

function sourceLabel(entry: JournalEntry): string {
  if (entry.source && SOURCE_LABELS[entry.source]) {
    return SOURCE_LABELS[entry.source];
  }
  return entry.source ?? "Logged trade";
}

export default function JournalTab() {
  const [entries, setEntries] = useState<JournalEntry[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<JournalEntry | null>(null);
  const [strategyFilter, setStrategyFilter] = useState("");
  const [instrumentFilter, setInstrumentFilter] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(async () => {
    try {
      const listed = await listJournal({
        strategy: strategyFilter.trim() || undefined,
        instrument: instrumentFilter.trim() || undefined,
      });
      setEntries(listed);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not load the journal."
      );
    } finally {
      setLoaded(true);
    }
  }, [strategyFilter, instrumentFilter]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleDelete(id: string) {
    setDeleting(true);
    setActionError(null);
    try {
      await deleteJournalEntry(id);
      setEntries((prev) => prev.filter((e) => e.id !== id));
      if (selected?.id === id) setSelected(null);
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not delete the entry."
      );
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div>
      <p>
        The one record of every live trade — trade-plan closes,
        monitoring exits, voice logs, paper position closes, and
        trades you took and closed yourself from an AI call.
        Backtest trades are never shown here: they live in their
        own store and are never counted as live performance.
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
          <strong>Could not load the journal:</strong> {error}
        </div>
      )}

      <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
        <label style={{ ...labelStyle, flex: 1, minWidth: 160 }}>
          Filter by strategy (plan name)
          <input
            style={inputStyle}
            value={strategyFilter}
            onChange={(e) => setStrategyFilter(e.target.value)}
            placeholder="e.g. Default plan"
          />
        </label>
        <label style={{ ...labelStyle, flex: 1, minWidth: 160 }}>
          Filter by instrument
          <input
            style={inputStyle}
            value={instrumentFilter}
            onChange={(e) => setInstrumentFilter(e.target.value)}
            placeholder="e.g. EUR/USD"
          />
        </label>
      </div>

      <div style={{ marginTop: 8 }}>
        <h3>Logged trades</h3>
        {!loaded && <p>Loading…</p>}
        {loaded && entries.length === 0 && !error && (
          <p style={{ fontSize: 14, color: "#555" }}>
            No journal entries yet. Close a trade plan, let a
            monitoring session exit, log a trade by voice, or take
            a trade the AI called — it will appear here.
          </p>
        )}
        {entries.length > 0 && (
          <ul style={{ listStyle: "none", padding: 0 }}>
            {entries.map((entry) => (
              <li key={entry.id} style={{ marginBottom: 8 }}>
                <button
                  type="button"
                  onClick={() =>
                    setSelected(selected?.id === entry.id ? null : entry)
                  }
                  style={{
                    ...buttonStyle,
                    width: "100%",
                    textAlign: "left",
                    background:
                      selected?.id === entry.id ? "#f1f3f4" : "#fff",
                  }}
                >
                  <strong>{entry.direction}</strong> {entry.instrument} ·{" "}
                  {entry.timeframe ?? "—"} · {sourceLabel(entry)} ·{" "}
                  {entry.status === "closed" && entry.outcome_r !== null
                    ? `${entry.outcome_r > 0 ? "+" : ""}${entry.outcome_r}R`
                    : "open"}{" "}
                  · {new Date(entry.created_at).toLocaleDateString()}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {selected && (
        <div
          style={{
            marginTop: 20,
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
          }}
        >
          <h3 style={{ marginTop: 0 }}>
            {selected.direction} {selected.instrument} ·{" "}
            {selected.timeframe ?? "—"} — {selected.status}
          </h3>
          <p style={{ fontSize: 13, color: "#555" }}>
            {sourceLabel(selected)} ·{" "}
            {selected.strategy_name
              ? `plan: ${selected.strategy_name}`
              : "no plan linked"}{" "}
            · {selected.session ? `session: ${selected.session} · ` : ""}
            logged {new Date(selected.created_at).toLocaleString()}
          </p>

          {selected.ai_notes && (
            <p>
              <strong>AI notes:</strong> {selected.ai_notes}
            </p>
          )}

          <h4>Levels</h4>
          <ul>
            <li>Entry: {selected.entry ?? "—"}</li>
            <li>Stop loss: {selected.stop_loss ?? "—"}</li>
            <li>Take profit: {selected.take_profit ?? "—"}</li>
          </ul>

          <p>
            <strong>Outcome:</strong>{" "}
            {selected.outcome_r !== null
              ? `${selected.outcome_r > 0 ? "+" : ""}${selected.outcome_r}R`
              : "not recorded yet (trade still open)"}
            {selected.closed_at &&
              ` · closed ${new Date(selected.closed_at).toLocaleString()}`}
          </p>

          <h4>Linked records</h4>
          <ul>
            {selected.trade_plan_id && (
              <li>Trade plan: {selected.trade_plan_id}</li>
            )}
            {selected.monitoring_session_id && (
              <li>
                Monitoring session: {selected.monitoring_session_id}
              </li>
            )}
            {selected.voice_session_id && (
              <li>Voice session: {selected.voice_session_id}</li>
            )}
            {selected.analysis_id && (
              <li>Analysis: {selected.analysis_id}</li>
            )}
            {!selected.trade_plan_id &&
              !selected.monitoring_session_id &&
              !selected.voice_session_id &&
              !selected.analysis_id && <li>None</li>}
          </ul>

          {selected.note && (
            <p>
              <strong>Note:</strong> {selected.note}
            </p>
          )}

          {actionError && (
            <p style={{ color: "#d93025" }}>
              <strong>Could not delete:</strong> {actionError}
            </p>
          )}
          <button
            type="button"
            style={buttonStyle}
            disabled={deleting}
            onClick={() => handleDelete(selected.id)}
          >
            {deleting ? "Deleting…" : "Delete this entry"}
          </button>
        </div>
      )}
    </div>
  );
}

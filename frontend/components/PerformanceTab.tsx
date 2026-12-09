"use client";

import { useEffect, useState } from "react";
import { getPerformance, type PerformanceSummary } from "../lib/api";

function formatR(value: number): string {
  return `${value > 0 ? "+" : ""}${value}R`;
}

function formatPercent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

/** Cumulative-R curve as plain SVG — no chart dependency. */
function CumulativeRChart({
  points,
}: {
  points: { trade: number; cumulative_r: number }[];
}) {
  const width = 680;
  const height = 220;
  const pad = { left: 40, right: 16, top: 16, bottom: 28 };
  const values = points.map((p) => p.cumulative_r);
  const min = Math.min(0, ...values);
  const max = Math.max(0, ...values);
  const span = max - min || 1;
  const x = (i: number) =>
    pad.left +
    (points.length <= 1
      ? (width - pad.left - pad.right) / 2
      : (i * (width - pad.left - pad.right)) / (points.length - 1));
  const y = (v: number) =>
    pad.top + (1 - (v - min) / span) * (height - pad.top - pad.bottom);
  const zeroY = y(0);
  const line = points
    .map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.cumulative_r).toFixed(1)}`)
    .join(" ");

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width="100%"
      role="img"
      aria-label="Cumulative R curve"
      style={{ border: "1px solid #ccc", borderRadius: 8, background: "#fff" }}
    >
      <line
        x1={pad.left}
        x2={width - pad.right}
        y1={zeroY}
        y2={zeroY}
        stroke="#999"
        strokeDasharray="4 4"
      />
      <text x={4} y={zeroY + 4} fontSize={11} fill="#555">
        0
      </text>
      <text x={4} y={pad.top + 8} fontSize={11} fill="#555">
        {max}
      </text>
      <text x={4} y={height - pad.bottom + 12} fontSize={11} fill="#555">
        {min}
      </text>
      {points.length > 0 && <path d={line} fill="none" stroke="#111" strokeWidth={2} />}
      {points.map((p, i) => (
        <circle
          key={p.trade}
          cx={x(i)}
          cy={y(p.cumulative_r)}
          r={4}
          fill={p.cumulative_r >= 0 ? "#188038" : "#d93025"}
        >
          <title>
            Trade {p.trade}: {formatR(p.cumulative_r)} cumulative
          </title>
        </circle>
      ))}
      {points.length > 0 && (
        <text
          x={width - pad.right}
          y={height - 6}
          fontSize={11}
          fill="#555"
          textAnchor="end"
        >
          Trade {points.length} · {formatR(points[points.length - 1].cumulative_r)} cumulative
        </text>
      )}
    </svg>
  );
}

export default function PerformanceTab() {
  const [summary, setSummary] = useState<PerformanceSummary | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getPerformance()
      .then((data) => {
        setSummary(data);
        setError(null);
      })
      .catch((err) => {
        setError(
          err instanceof Error
            ? err.message
            : "Could not load performance."
        );
      })
      .finally(() => setLoaded(true));
  }, []);

  return (
    <div>
      <p>
        Performance computed only from your own logged live trades —
        trade-plan closes, monitoring exits, voice logs, paper
        position closes, and trades you took and closed yourself.
        Nothing is seeded, simulated, or presented as a promise.
        Backtest results are never counted here.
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
          <strong>Could not load performance:</strong> {error}
        </div>
      )}

      {!loaded && <p>Loading…</p>}

      {loaded && summary && summary.total_trades === 0 && !error && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
          }}
        >
          <h3 style={{ marginTop: 0 }}>No trades logged yet</h3>
          <p>{summary.note}</p>
          <p style={{ fontSize: 14, color: "#555" }}>
            Close a trade plan, let a monitoring session exit, log a
            trade by voice, or take a trade the AI called — the
            numbers here will come only from those logged trades.
          </p>
        </div>
      )}

      {loaded && summary && summary.total_trades > 0 && (
        <div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
              gap: 12,
              marginBottom: 20,
            }}
          >
            {[
              { label: "Trades", value: String(summary.total_trades) },
              { label: "Wins / Losses", value: `${summary.wins} / ${summary.losses}` },
              { label: "Win rate", value: formatPercent(summary.win_rate) },
              { label: "Total R", value: formatR(summary.total_r) },
              { label: "Average R", value: formatR(summary.average_r) },
              { label: "Avg win R", value: formatR(summary.average_win_r) },
              { label: "Avg loss R", value: formatR(summary.average_loss_r) },
              { label: "Max drawdown", value: formatR(-summary.max_drawdown_r) },
              {
                label: "Max consecutive losses",
                value: String(summary.max_consecutive_losses),
              },
              { label: "Open trades", value: String(summary.open_trades) },
            ].map((stat) => (
              <div
                key={stat.label}
                style={{
                  border: "1px solid #ccc",
                  borderRadius: 8,
                  padding: 12,
                }}
              >
                <div style={{ fontSize: 12, color: "#555" }}>{stat.label}</div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>{stat.value}</div>
              </div>
            ))}
          </div>

          <h3>Cumulative R</h3>
          <CumulativeRChart points={summary.cumulative_r} />
          <p style={{ fontSize: 13, color: "#555" }}>{summary.note}</p>

          <h3>By strategy</h3>
          {Object.keys(summary.by_strategy).length === 0 ? (
            <p style={{ fontSize: 14, color: "#555" }}>No breakdown yet.</p>
          ) : (
            <ul>
              {Object.entries(summary.by_strategy).map(([name, b]) => (
                <li key={name}>
                  <strong>{name}</strong> — {b.trades} trades ·{" "}
                  {formatPercent(b.win_rate)} win rate · {formatR(b.total_r)}{" "}
                  total · {formatR(b.average_r)} average
                </li>
              ))}
            </ul>
          )}

          <h3>By instrument</h3>
          {Object.keys(summary.by_instrument).length === 0 ? (
            <p style={{ fontSize: 14, color: "#555" }}>No breakdown yet.</p>
          ) : (
            <ul>
              {Object.entries(summary.by_instrument).map(([name, b]) => (
                <li key={name}>
                  <strong>{name}</strong> — {b.trades} trades ·{" "}
                  {formatPercent(b.win_rate)} win rate · {formatR(b.total_r)}{" "}
                  total · {formatR(b.average_r)} average
                </li>
              ))}
            </ul>
          )}

          <h3>By session</h3>
          <p style={{ fontSize: 13, color: "#555" }}>
            The trading session in effect when each trade was logged
            (Asian 00:00–08:00, London 08:00–13:00, New York
            13:00–21:00 UTC — a reporting convention, since real
            sessions overlap).
          </p>
          {Object.keys(summary.by_session).length === 0 ? (
            <p style={{ fontSize: 14, color: "#555" }}>No breakdown yet.</p>
          ) : (
            <ul>
              {Object.entries(summary.by_session).map(([name, b]) => (
                <li key={name}>
                  <strong>{name}</strong> — {b.trades} trades ·{" "}
                  {formatPercent(b.win_rate)} win rate · {formatR(b.total_r)}{" "}
                  total · {formatR(b.average_r)} average
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

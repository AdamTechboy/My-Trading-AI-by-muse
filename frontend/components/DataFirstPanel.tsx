"use client";

/**
 * Phase R4: reliability banner, fact summary, and — on conflict —
 * both readings side by side (measured facts vs AI reading).
 * Plain and short by design; the R5 redesign restyles pages later.
 */

import { factSummary, hasConflicts, type DataFirst } from "../lib/data-first";
import { formatPrice } from "../lib/price-format";

export function DataFirstPanel({
  dataFirst,
  instrument,
}: {
  dataFirst: DataFirst | undefined;
  instrument: string;
}) {
  if (!dataFirst) return null;
  const summary = factSummary(dataFirst);
  const engine = dataFirst.engine_reading;
  const ai = dataFirst.ai_reading;
  return (
    <div style={{ display: "grid", gap: 8 }}>
      {dataFirst.banner && (
        <p
          role="alert"
          style={{
            margin: 0,
            padding: "8px 12px",
            borderRadius: 6,
            background: "#3a2a00",
            color: "#ffb020",
            fontWeight: 600,
            fontSize: 14,
          }}
        >
          {dataFirst.banner}
        </p>
      )}
      {summary && (
        <p style={{ margin: 0, fontSize: 13 }}>{summary}</p>
      )}
      {hasConflicts(dataFirst) && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "1fr 1fr",
            gap: 12,
            fontSize: 13,
          }}
        >
          <div>
            <strong>Measured facts</strong>
            <ul style={{ margin: "4px 0", paddingLeft: 16 }}>
              <li>Bias: {engine.bias ?? "neutral"}</li>
              <li>Last break: {engine.last_break ?? "none"}</li>
              <li>
                Price: {formatPrice(engine.current_price, instrument)}
              </li>
              <li>
                Open FVGs {engine.open_fvgs} · order blocks{" "}
                {engine.unmitigated_order_blocks} · sweeps {engine.sweeps}
              </li>
            </ul>
          </div>
          <div>
            <strong>AI reading</strong>
            <ul style={{ margin: "4px 0", paddingLeft: 16 }}>
              <li>
                {ai.status} ({ai.direction})
              </li>
              <li>Entry: {formatPrice(ai.entry, instrument)}</li>
              <li>Stop: {formatPrice(ai.stop_loss, instrument)}</li>
              <li>
                Target:{" "}
                {ai.take_profits.length > 0
                  ? formatPrice(ai.take_profits[0], instrument)
                  : "—"}
              </li>
            </ul>
          </div>
          <ul
            style={{
              gridColumn: "1 / -1",
              margin: 0,
              paddingLeft: 16,
              color: "#ffb020",
            }}
          >
            {dataFirst.conflicts.map((conflict) => (
              <li key={conflict.code}>{conflict.message}</li>
            ))}
          </ul>
        </div>
      )}
      {dataFirst.screenshot_checklist &&
        !dataFirst.screenshot_checklist.passed && (
          <p style={{ margin: 0, fontSize: 13 }}>
            Stricter checklist missing:{" "}
            {dataFirst.screenshot_checklist.missing.join("; ")}
          </p>
        )}
    </div>
  );
}

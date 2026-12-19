"use client";

// Scorecard tab (Step 5): measured accuracy of every ENTER call
// the app presented, taken or not. Loading attempts resolution
// against OANDA closed candles on the backend; when an MT5 bridge
// URL is configured and calls are still unresolved, the browser
// fetches bridge candles (the backend cannot reach the bridge)
// and sends them to POST /scorecard/resolve.
//
// This measured hit rate — always with its sample size and a
// "too few to judge" label under 30 resolved calls — is the only
// probability the app displays. There is no predicted win rate.

import { useCallback, useEffect, useState } from "react";
import {
  getScorecard,
  resolveScorecard,
  type ScorecardGroup,
  type ScorecardSummary,
} from "../lib/api";
import {
  buildCandlesJson,
  isBridgeConfigured,
  normalizeBridgeSymbol,
} from "../lib/analysis-candles";
import { getBridgeCandles, getBridgeUrl } from "../lib/mt5-bridge";
import {
  bridgeTimeframe,
  formatExpectancy,
  formatHitRate,
  formatHitRateInterval,
  formatResolutionTime,
  outcomeLabel,
  sampleBadge,
  unresolvedGroups,
} from "../lib/scorecard";

// Bridge candle count per unresolved group: the bridge caps at
// 1000, which covers the default 100-bar expiry window plus the
// history back to the call for recent calls.
const BRIDGE_CANDLE_COUNT = 1000;

function GroupLine({ name, group }: { name: string; group: ScorecardGroup }) {
  const interval = formatHitRateInterval(group);
  return (
    <li>
      <strong>{name}</strong> — hit rate {formatHitRate(group)}
      {interval ? ` (${interval})` : ""} · expectancy{" "}
      {formatExpectancy(group)} · {group.expired} expired ·{" "}
      {group.unresolved} unresolved · {sampleBadge(group)}
    </li>
  );
}

function SliceSection({
  title,
  groups,
  note,
}: {
  title: string;
  groups: Record<string, ScorecardGroup>;
  note?: string;
}) {
  const entries = Object.entries(groups);
  return (
    <div>
      <h3>{title}</h3>
      {note && <p style={{ fontSize: 13, color: "#555" }}>{note}</p>}
      {entries.length === 0 ? (
        <p style={{ fontSize: 14, color: "#555" }}>No calls yet.</p>
      ) : (
        <ul>
          {entries.map(([name, group]) => (
            <GroupLine key={name} name={name} group={group} />
          ))}
        </ul>
      )}
    </div>
  );
}

export default function ScorecardTab() {
  const [summary, setSummary] = useState<ScorecardSummary | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [bridgeNote, setBridgeNote] = useState<string | null>(null);
  const [resolving, setResolving] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    setBridgeNote(null);
    try {
      // Backend load already attempts OANDA resolution.
      let data = await getScorecard();
      setSummary(data);
      // Bridge path: fetch candles in the browser for whatever is
      // still unresolved, then let the backend resolve against
      // them deterministically.
      const groups = unresolvedGroups(data.calls);
      if (groups.length > 0 && isBridgeConfigured()) {
        setResolving(true);
        const failures: string[] = [];
        for (const group of groups) {
          try {
            const candles = await getBridgeCandles(
              getBridgeUrl(),
              normalizeBridgeSymbol(group.instrument),
              bridgeTimeframe(group.timeframe),
              BRIDGE_CANDLE_COUNT
            );
            if (candles.length === 0) continue;
            data = await resolveScorecard(
              buildCandlesJson(
                group.instrument,
                bridgeTimeframe(group.timeframe),
                candles
              )
            );
            setSummary(data);
          } catch (err) {
            failures.push(
              `${group.instrument} ${group.timeframe}: ${
                err instanceof Error ? err.message : "bridge fetch failed"
              }`
            );
          }
        }
        if (failures.length > 0) {
          setBridgeNote(
            `MT5 bridge candles unavailable (${failures.join("; ")}). ` +
              "Unresolved calls stay unresolved with their reason — " +
              "no resolution is invented."
          );
        }
      }
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not load scorecard."
      );
    } finally {
      setResolving(false);
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const overall = summary?.overall;

  return (
    <div>
      <p>
        Measured accuracy of every ENTER call the app presented —
        taken or not — resolved deterministically against
        subsequent closed candles on the entry timeframe. Hit =
        TP1 reached before the stop (50% partial at TP1, breakeven
        stop, remainder to TP2). This measured rate, with its
        sample size, is the only probability this app displays;
        there is no predicted win rate.
      </p>
      <button type="button" onClick={() => void load()} disabled={resolving}>
        {resolving ? "Resolving…" : "Refresh / resolve now"}
      </button>

      {error && (
        <div
          style={{
            background: "#fde8e8",
            border: "1px solid #e57373",
            padding: 12,
            borderRadius: 6,
            margin: "12px 0",
          }}
        >
          <strong>Could not load scorecard:</strong> {error}
        </div>
      )}
      {bridgeNote && (
        <p style={{ fontSize: 13, color: "#555" }}>{bridgeNote}</p>
      )}
      {!loaded && <p>Loading…</p>}

      {loaded && summary && overall && overall.calls === 0 && !error && (
        <div
          style={{ border: "1px solid #ccc", borderRadius: 8, padding: 16 }}
        >
          <h3 style={{ marginTop: 0 }}>No ENTER calls captured yet</h3>
          <p>
            The next final ENTER_BUY / ENTER_SELL call — from Analyse
            or Monitoring, whether you take it or not — is captured
            here automatically and resolved against the candles
            that follow it.
          </p>
          <p style={{ fontSize: 13, color: "#555" }}>{summary.note}</p>
        </div>
      )}

      {loaded && summary && overall && overall.calls > 0 && (
        <div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))",
              gap: 12,
              margin: "16px 0",
            }}
          >
            {[
              { label: "ENTER calls captured", value: String(overall.calls) },
              { label: "Resolved", value: String(overall.resolved) },
              { label: "Hit rate (TP1 before stop)", value: formatHitRate(overall) },
              { label: "Expectancy", value: formatExpectancy(overall) },
              { label: "Expired", value: String(overall.expired) },
              { label: "Unresolved", value: String(overall.unresolved) },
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
                <div style={{ fontSize: 18, fontWeight: 700 }}>{stat.value}</div>
              </div>
            ))}
          </div>
          <p style={{ fontSize: 14 }}>
            <strong>{sampleBadge(overall)}</strong>
            {formatHitRateInterval(overall)
              ? ` · hit-rate ${formatHitRateInterval(overall)}`
              : ""}
            {overall.too_few_to_judge
              ? ` — under ${summary.min_sample_for_judgement} resolved calls, do not judge a strategy, session or model on this yet.`
              : "."}
          </p>
          <p style={{ fontSize: 13, color: "#555" }}>
            Denominators are finally-resolved calls only; expired
            (no final outcome within {summary.default_expiry_bars}{" "}
            bars by default) and unresolved calls are counted
            separately above and never inflate or deflate the rate.
            Same-bar stop + target resolves pessimistically (stop
            first). Mid-price candles, no spread/slippage/fees —
            real fills would be worse.
          </p>
          {summary.resolution_attempt.errors.length > 0 && (
            <p style={{ fontSize: 13, color: "#555" }}>
              Last resolution attempt ({summary.resolution_attempt.source}
              ): {summary.resolution_attempt.errors.join("; ")}
            </p>
          )}

          <SliceSection
            title="By strategy"
            groups={summary.by_strategy}
            note="A call counts under every strategy the plan had selected, so strategy slices can sum to more than the overall count."
          />
          <SliceSection title="By session" groups={summary.by_session} />
          <SliceSection title="By instrument" groups={summary.by_instrument} />
          <SliceSection title="By model" groups={summary.by_model} />
          <SliceSection
            title="By second-model agreement"
            groups={summary.by_second_model}
            note="A disagreed ENTER is downgraded to WAIT and never presented, so captured calls are agreed or single-model by construction."
          />
          <SliceSection
            title="By HTF/LTF alignment"
            groups={summary.by_htf_ltf_alignment}
          />

          <h3>Calls</h3>
          <ul>
            {summary.calls.map((call) => (
              <li key={call.id}>
                <strong>
                  {call.status} {call.instrument} {call.timeframe}
                </strong>{" "}
                · {new Date(call.called_at).toLocaleString()} ·{" "}
                {call.session} · entry {call.entry}, stop {call.stop_loss}
                , TP1 {call.tp1 ?? "—"}
                {call.tp2 !== null ? `, TP2 ${call.tp2}` : ""} ·{" "}
                {outcomeLabel(call.outcome)}
                {call.outcome_r !== null
                  ? ` · ${call.outcome_r > 0 ? "+" : ""}${call.outcome_r}R`
                  : ""}
                {call.bars_to_resolution !== null
                  ? ` · ${call.bars_to_resolution} bars (${formatResolutionTime(call.resolution_seconds)})`
                  : ""}
                {call.resolution_source
                  ? ` · via ${call.resolution_source}`
                  : ""}
                {call.resolution_status === "unresolved" &&
                call.unresolved_reason
                  ? ` · ${call.unresolved_reason}`
                  : ""}
              </li>
            ))}
          </ul>
          <p style={{ fontSize: 13, color: "#555" }}>{summary.note}</p>
        </div>
      )}
    </div>
  );
}

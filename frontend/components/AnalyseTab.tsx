"use client";

import { formatPrice } from "../lib/price-format";

import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  analyseScreenshot,
  createTradePlan,
  getActiveStrategy,
  listAnalyses,
  runSelfTest,
  type AnalysisRecord,
  type AnalysisResult,
  type SelfTestResult,
  type TradePlan,
  type TradingPlan,
} from "../lib/api";
import {
  selfTestDetailLines,
  selfTestErrorLabel,
  selfTestHeadline,
} from "../lib/self-test";
import { analysisCandles } from "../lib/analysis-candles";
import { StatusBanner } from "./StatusBanner";
import { DataFirstPanel } from "./DataFirstPanel";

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

const ACCEPTED_TYPES = ["image/png", "image/jpeg"];
const MAX_FILE_BYTES = 10 * 1024 * 1024;


export default function AnalyseTab({
  onPlanCreated,
}: {
  onPlanCreated?: (planId: string) => void;
}) {
  const [activePlan, setActivePlan] = useState<TradingPlan | null>(null);
  const [planLoaded, setPlanLoaded] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [balance, setBalance] = useState("10000");
  const [riskPercent, setRiskPercent] = useState("1");
  const [analysing, setAnalysing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [recent, setRecent] = useState<AnalysisRecord[]>([]);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [creatingPlan, setCreatingPlan] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [createdPlan, setCreatedPlan] = useState<TradePlan | null>(null);
  const [selfTesting, setSelfTesting] = useState(false);
  const [selfTestResult, setSelfTestResult] =
    useState<SelfTestResult | null>(null);
  const [selfTestError, setSelfTestError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  async function handleSelfTest() {
    setSelfTesting(true);
    setSelfTestError(null);
    setSelfTestResult(null);
    try {
      setSelfTestResult(await runSelfTest());
    } catch (err) {
      const status = err instanceof ApiError ? err.status ?? null : null;
      const detail =
        err instanceof Error ? err.message : "Self-test failed.";
      setSelfTestError(selfTestErrorLabel(status, detail));
    } finally {
      setSelfTesting(false);
    }
  }

  useEffect(() => {
    getActiveStrategy()
      .then((plan) => setActivePlan(plan))
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Could not load the active plan.")
      )
      .finally(() => setPlanLoaded(true));
    listAnalyses()
      .then(setRecent)
      .catch((err) =>
        setRecentError(
          err instanceof Error ? err.message : "Could not load recent analyses."
        )
      );
  }, []);

  useEffect(() => {
    // Revoke the object URL when the file changes or the tab unmounts.
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  function pickFile(candidate: File | null | undefined) {
    setError(null);
    setErrorStatus(null);
    setResult(null);
    if (!candidate) return;
    if (!ACCEPTED_TYPES.includes(candidate.type)) {
      setError(
        `Only PNG or JPEG chart screenshots are accepted (got ${candidate.type || "unknown type"}).`
      );
      return;
    }
    if (candidate.size > MAX_FILE_BYTES) {
      setError(
        `Chart screenshot is too large (${candidate.size} bytes). Maximum is 10 MB.`
      );
      return;
    }
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    setFile(candidate);
    setPreviewUrl(URL.createObjectURL(candidate));
  }

  async function handleAnalyse() {
    if (!file) return;
    setAnalysing(true);
    setError(null);
    setErrorStatus(null);
    setResult(null);
    setPlanError(null);
    setCreatedPlan(null);
    try {
      // Feature 8 follow-up: when the MT5 bridge is configured and
      // reachable, its candles for the plan's first instrument and
      // highest timeframe ride along as candles_json, so the backend
      // measures structure from exact data. When the bridge is
      // offline or unset, this returns null and the call is
      // screenshots-only, exactly as before — the fetch never
      // throws. The screenshot itself is what the model reads for
      // instrument and timeframe; the candles are labelled with
      // the plan's instrument and timeframe, and the result says
      // which they were.
      const candlesJson = activePlan
        ? await analysisCandles.fetchCandlesJson(
            activePlan.instruments[0] ?? "EUR/USD",
            activePlan.timeframes[0] ?? "15M"
          )
        : null;
      const analysis = await analyseScreenshot(file, {
        strategy_id: activePlan ? activePlan.id : null,
        candles_json: candlesJson,
        account_balance: Number(balance),
        risk_percent: Number(riskPercent),
      });
      setResult(analysis);
      listAnalyses()
        .then(setRecent)
        .catch(() => {
          // Recent list is a nicety; the verdict is already shown.
        });
    } catch (err) {
      if (err instanceof ApiError) setErrorStatus(err.status ?? null);
      setError(err instanceof Error ? err.message : "Analysis failed.");
    } finally {
      setAnalysing(false);
    }
  }

  async function handleCreatePlan() {
    if (!result || !result.levels) return;
    setCreatingPlan(true);
    setPlanError(null);
    try {
      // Same balance and risk % the analysis was run with, so the
      // plan's numbers match the verdict shown above.
      const plan = await createTradePlan({
        analysis_id: result.id,
        account_balance: Number(balance),
        risk_percent: Number(riskPercent),
      });
      setCreatedPlan(plan);
      onPlanCreated?.(plan.id);
    } catch (err) {
      setPlanError(
        err instanceof Error ? err.message : "Could not create the trade plan."
      );
    } finally {
      setCreatingPlan(false);
    }
  }

  return (
    <div>
      <p>
        Upload a TradingView or MT5 chart screenshot. The AI reads it
        against your active plan and returns BUY, SELL, or NO TRADE —
        with the per-rule checklist. Every risk number comes from the
        backend risk engine; the frontend does no risk maths of its own.
      </p>

      {planLoaded && activePlan && (
        <p className="alert alert-info">
          <strong>Using active plan: {activePlan.name}</strong> —{" "}
          {activePlan.strategy}, minimum risk-to-reward 1:
          {activePlan.minimum_rr}, maximum account risk{" "}
          {activePlan.max_account_risk_percent}%. Change the plan on the
          Strategy tab.
        </p>
      )}
      {planLoaded && !activePlan && (
        <p className="alert alert-warning" role="alert">
          No active plan. Activate a plan on the Strategy tab first — the
          analysis checks the chart against your rules, and without a
          plan there is nothing to check against.
        </p>
      )}

      {error && (
        <div className="alert alert-error" role="alert">
          <strong>
            {errorStatus === 503
              ? "Vision provider not configured:"
              : "Analysis failed:"}
          </strong>{" "}
          {error}
          {errorStatus === 503 && (
            <p style={{ margin: "8px 0 0" }}>
              No analysis can run until the backend has a vision API key.
              Set <code>OPENAI_API_KEY</code> in the backend&apos;s{" "}
              <code>.env</code> and restart it. Nothing was fabricated —
              the backend refuses to guess a verdict without a provider.
            </p>
          )}
        </div>
      )}

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          pickFile(e.dataTransfer.files?.[0]);
        }}
        onClick={() => fileInputRef.current?.click()}
        className={"dropzone" + (dragOver ? " is-drag-over" : "")}
        role="button"
        tabIndex={0}
        aria-label="Choose a chart screenshot to analyse"
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            fileInputRef.current?.click();
          }
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg"
          style={{ display: "none" }}
          onChange={(e) => pickFile(e.target.files?.[0])}
        />
        {previewUrl ? (
          <img
            src={previewUrl}
            alt="Uploaded chart preview"
            style={{ maxWidth: "100%", maxHeight: 320, borderRadius: 4 }}
          />
        ) : (
          <p style={{ margin: 0 }}>
            Drag a chart screenshot here, or click to choose a file.
            <br />
            <span className="dropzone-note">
              PNG or JPEG, max 10 MB. The image is sent to the backend for
              one analysis and is never stored.
            </span>
          </p>
        )}
      </div>
      {file && (
        <p style={{ fontSize: 13, color: "#555" }}>
          {file.name} — {(file.size / 1024).toFixed(0)} KB.{" "}
          <button
            type="button"
            onClick={() => {
              if (previewUrl) URL.revokeObjectURL(previewUrl);
              setFile(null);
              setPreviewUrl(null);
              setResult(null);
            }}
            style={{ ...buttonStyle, padding: "2px 8px" }}
          >
            Remove
          </button>
        </p>
      )}

      <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
        <label style={{ ...labelStyle, flex: 1, minWidth: 140 }}>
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
        <label style={{ ...labelStyle, flex: 1, minWidth: 140 }}>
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
      </div>

      <button
        type="button"
        className="btn-primary btn-block"
        disabled={!file || analysing || !activePlan}
        onClick={handleAnalyse}
      >
        {analysing ? "Analysing…" : "Analyse chart"}
      </button>
      {!activePlan && planLoaded && (
        <p style={{ fontSize: 13, color: "#555" }}>
          Activate a plan on the Strategy tab to enable analysis.
        </p>
      )}

      {result && (
        <div className="card" style={{ display: "grid", gap: 14 }}>
          <StatusBanner
            status={
              result.status ??
              (result.verdict === "NO TRADE"
                ? "WAIT"
                : result.direction === "SELL"
                  ? "ENTER_SELL"
                  : "ENTER_BUY")
            }
            instruction={
              result.spoken_instruction
                ? `“${result.spoken_instruction}”`
                : `Verdict: ${result.verdict}${result.verdict !== "NO TRADE" ? ` ${result.direction}` : ""}`
            }
          />
          <DataFirstPanel
            dataFirst={result.data_first}
            instrument={result.instrument}
          />
          <p>
            <strong>
              {result.instrument} · {result.timeframe}
            </strong>{" "}
            — {result.market_structure}
          </p>
          {result.confidence_note && <p>{result.confidence_note}</p>}
          {result.structure ? (
            <p>
              Measured structure:{" "}
              {result.structure_source === "oanda"
                ? "OANDA candles (server-fetched)"
                : "MT5 bridge candles"}{" "}
              · {result.structure.symbol}{" "}
              {result.structure.timeframe} ·{" "}
              {result.structure.candle_count} bars · bias{" "}
              {result.structure.bias}.
            </p>
          ) : (
            <p style={{ fontSize: 13, color: "#555" }}>
              Structure: screenshot only — no bridge candles attached
              and no OANDA feed configured on the backend.
            </p>
          )}
          {result.strategy_enforced && (
            <p>
              Checked against plan{" "}
              <strong>{result.strategy_enforced.name}</strong> (min RR 1:
              {result.strategy_enforced.minimum_rr}, max risk{" "}
              {result.strategy_enforced.max_account_risk_percent}%).
            </p>
          )}

          <h4>Rule checklist</h4>
          <ul>
            {result.checklist.map((item) => (
              <li key={item.rule}>
                {item.passed ? "✓" : "✗"} <strong>{item.rule}</strong>
                {item.evidence ? ` — ${item.evidence}` : ""}
              </li>
            ))}
          </ul>

          {result.zones.length > 0 && (
            <>
              <h4>Zones detected</h4>
              <ul>
                {result.zones.map((zone, i) => (
                  <li key={`${zone.kind}-${i}`}>
                    {zone.kind}
                    {zone.label ? ` — ${zone.label}` : ""}
                    {zone.price_low !== null &&
                      zone.price_high !== null &&
                      ` (${formatPrice(zone.price_low, result.instrument)} – ${formatPrice(zone.price_high, result.instrument)})`}
                  </li>
                ))}
              </ul>
            </>
          )}

          {result.levels && result.risk ? (
            <>
              <h4>Levels (validated by the risk engine)</h4>
              <div className="levels-grid">
                <div className="stat stat-accent">
                  <span className="stat-label">Entry</span>
                  <span className="stat-value">{formatPrice(result.levels.entry, result.instrument)}</span>
                </div>
                <div className="stat stat-sell">
                  <span className="stat-label">Stop loss</span>
                  <span className="stat-value">{formatPrice(result.levels.stop_loss, result.instrument)}</span>
                  <span className="stat-note">{result.risk.risk_pips} pips risk</span>
                </div>
                <div className="stat stat-buy">
                  <span className="stat-label">Take profit</span>
                  <span className="stat-value">{formatPrice(result.levels.take_profit, result.instrument)}</span>
                  <span className="stat-note">{result.risk.reward_pips} pips reward</span>
                </div>
                <div className="stat">
                  <span className="stat-label">Risk-to-reward</span>
                  <span className="stat-value">1:{result.risk.risk_reward_ratio}</span>
                </div>
                <div className="stat">
                  <span className="stat-label">Risk amount</span>
                  <span className="stat-value">${result.risk.risk_amount}</span>
                </div>
                <div className="stat stat-accent">
                  <span className="stat-label">Position size</span>
                  <span className="stat-value">{result.risk.position_size_lots}</span>
                  <span className="stat-note">lots</span>
                </div>
              </div>
            </>
          ) : (
            <p>
              <strong>No levels.</strong> A vetoed or incomplete setup is
              never presented with entry, stop loss or take profit.
            </p>
          )}

          {result.levels && result.risk && (
            <div style={{ marginTop: 12 }}>
              <button
                type="button"
                className="btn-primary"
                disabled={creatingPlan || createdPlan !== null}
                onClick={handleCreatePlan}
              >
                {creatingPlan
                  ? "Creating trade plan…"
                  : createdPlan
                    ? "Trade plan created"
                    : "Create trade plan from this analysis"}
              </button>
              {planError && (
                <p style={{ color: "#d93025" }}>
                  <strong>Could not create the trade plan:</strong>{" "}
                  {planError}
                </p>
              )}
              {createdPlan && (
                <p style={{ color: "#188038" }}>
                  Trade plan saved — open it on the Trade plans tab.
                </p>
              )}
            </div>
          )}

          {result.reasons.length > 0 && (
            <div>
              <strong>Why this verdict:</strong>
              <ul>
                {result.reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            </div>
          )}
          {result.vetoes.length > 0 && (
            <div>
              <strong>Engine vetoes:</strong>
              <ul>
                {result.vetoes.map((veto) => (
                  <li key={veto}>{veto}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <details style={{ marginTop: 28 }}>
        <summary style={{ cursor: "pointer", fontSize: 16 }}>
          Provider self-test
        </summary>
        <div style={{ marginTop: 12 }}>
          <p style={{ fontSize: 14 }}>
            Runs ONE real analysis call on a synthetic sample chart
            through the configured primary provider, showing the
            verdict, latency and estimated cost. It proves the
            pipeline works (key + model env, image, structured
            output, spend tracking) — the verdict is on a synthetic
            chart, is NOT a live signal, and must never be traded
            on. Each run spends a small amount of real API credit,
            counts against the daily AI cost cap, and is recorded
            in today&apos;s spend.
          </p>
          <button
            type="button"
            className="btn-primary"
            disabled={selfTesting}
            onClick={handleSelfTest}
          >
            {selfTesting ? "Running self-test…" : "Run self-test"}
          </button>
          {selfTestError && (
            <p style={{ color: "#d93025" }}>
              <strong>Self-test did not complete:</strong> {selfTestError}
            </p>
          )}
          {selfTestResult && (
            <div style={{ marginTop: 12 }}>
              <p>
                <strong>{selfTestHeadline(selfTestResult)}</strong>
              </p>
              <p style={{ fontSize: 14 }}>
                {selfTestResult.warning}
              </p>
              <ul>
                {selfTestDetailLines(selfTestResult).map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </details>

      <div style={{ marginTop: 28 }}>
        <h3>Recent analyses</h3>
        {recentError && <p style={{ color: "#d93025" }}>{recentError}</p>}
        {recent.length === 0 && !recentError && (
          <p style={{ fontSize: 14, color: "#555" }}>
            No analyses yet. Upload a chart above to run the first one.
          </p>
        )}
        {recent.length > 0 && (
          <ul>
            {recent.map((entry) => (
              <li key={entry.id}>
                <strong>{entry.verdict}</strong> — {entry.instrument} ·{" "}
                {entry.timeframe} · {entry.strategy_name} ·{" "}
                {new Date(entry.created_at).toLocaleString()}
                {entry.reasons.length > 0 && ` — ${entry.reasons[0]}`}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

"use client";

// Settings (Phase R5): health/data sources, kill switch, AI spend,
// provider self-test. Short labels only — warnings stay.

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ApiError,
  getAiUsageToday,
  getHealth,
  getSafetyStatus,
  logout,
  runSelfTest,
  setKillSwitch,
  type AiUsageToday,
  type HealthStatus,
  type SafetyStatus,
  type SelfTestResult,
} from "../lib/api";
import { aiUsageLabel } from "../lib/ai-usage";
import { killSwitchBanner, killSwitchToggleLabel } from "../lib/safety";
import { selfTestErrorLabel, selfTestHeadline } from "../lib/self-test";
import { StatusBanner } from "./StatusBanner";
import { ThemeSetting } from "./ThemeControl";

export default function SettingsPanel() {
  const router = useRouter();
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [safety, setSafety] = useState<SafetyStatus | null>(null);
  const [safetyError, setSafetyError] = useState<string | null>(null);
  const [usage, setUsage] = useState<AiUsageToday | null>(null);
  const [usageError, setUsageError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<SelfTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    getHealth()
      .then(setHealth)
      .catch((e) => setHealthError(e instanceof Error ? e.message : "Unavailable"));
    getSafetyStatus()
      .then(setSafety)
      .catch((e) => setSafetyError(e instanceof Error ? e.message : "Unavailable"));
    getAiUsageToday()
      .then(setUsage)
      .catch((e) => setUsageError(e instanceof Error ? e.message : "Unavailable"));
  }, []);

  useEffect(refresh, [refresh]);

  async function toggleKill() {
    if (!safety) return;
    try {
      setSafety(await setKillSwitch(!safety.kill_switch_ui));
    } catch (e) {
      setSafetyError(e instanceof Error ? e.message : "Failed");
    }
  }

  async function selfTest() {
    setTesting(true);
    setTestError(null);
    setTestResult(null);
    try {
      setTestResult(await runSelfTest());
      refresh();
    } catch (err) {
      const status = err instanceof ApiError ? err.status ?? null : null;
      setTestError(
        selfTestErrorLabel(status, err instanceof Error ? err.message : "Failed"),
      );
    } finally {
      setTesting(false);
    }
  }

  return (
    <div>
      <ThemeSetting />
      <div className="card">
        <h3>Data sources</h3>
        {healthError && (
          <p className="alert alert-error" role="alert">
            Health unavailable — {healthError}
          </p>
        )}
        {!health && !healthError && <p className="loading-note">Loading…</p>}
        {health && (
          <div className="stat-grid">
            {Object.entries(health.checks).map(([name, value]) => (
              <div className="stat" key={name}>
                <span className="stat-label">{name.replaceAll("_", " ")}</span>
                <span className="stat-value stat-value-sm">{value}</span>
              </div>
            ))}
          </div>
        )}
        <button type="button" onClick={refresh}>
          Refresh
        </button>
      </div>

      <div className="card">
        <h3>Kill switch</h3>
        {killSwitchBanner(safety) && (
          <StatusBanner
            status="STOP_TRADING"
            instruction={killSwitchBanner(safety) ?? ""}
          />
        )}
        {safetyError && (
          <p className="alert alert-error" role="alert">
            {safetyError}
          </p>
        )}
        {safety && (
          <>
            <p>
              {safety.kill_switch
                ? "New entries blocked. Open-trade management still works."
                : "New entries allowed."}
            </p>
            <button
              type="button"
              disabled={safety.kill_switch_env_forced}
              onClick={toggleKill}
            >
              {killSwitchToggleLabel(safety)}
            </button>
          </>
        )}
      </div>

      <div className="card">
        <h3>AI spend today</h3>
        {usageError && (
          <p className="alert alert-error" role="alert">
            {usageError}
          </p>
        )}
        {usage && (
          <div className="stat-grid">
            <div className="stat stat-accent">
              <span className="stat-label">Spend</span>
              <span className="stat-value">
                ${usage.estimated_cost_usd.toFixed(2)}
              </span>
              <span className="stat-note">{aiUsageLabel(usage)}</span>
            </div>
            <div className="stat">
              <span className="stat-label">Calls</span>
              <span className="stat-value">{usage.calls}</span>
              <span className="stat-note">
                {usage.daily_cap_usd !== null
                  ? `Cap $${usage.daily_cap_usd.toFixed(2)}`
                  : "No daily cap set"}
              </span>
            </div>
          </div>
        )}
      </div>

      <div className="card">
        <h3>Provider self-test</h3>
        <p className="muted-note">
          One real call on a synthetic chart. Spends credit. Not a signal.
        </p>
        <button type="button" onClick={selfTest} disabled={testing}>
          {testing ? "Testing…" : "Run self-test"}
        </button>
        {testError && (
          <p className="alert alert-error" role="alert">
            {testError}
          </p>
        )}
        {testResult && <p className="alert alert-info">{selfTestHeadline(testResult)}</p>}
      </div>

      <button
        type="button"
        className="btn-danger btn-block"
        onClick={async () => {
          try {
            await logout();
          } finally {
            router.replace("/login");
          }
        }}
      >
        Log out
      </button>
    </div>
  );
}

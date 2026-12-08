"use client";

import { useState } from "react";
import AnalyseTab from "../components/AnalyseTab";
import MonitoringTab from "../components/MonitoringTab";
import RiskCalcTab from "../components/RiskCalcTab";
import StrategyTab from "../components/StrategyTab";
import TradePlansTab from "../components/TradePlansTab";
import VoiceTab from "../components/VoiceTab";

const PLACEHOLDERS: Record<string, string> = {
  Journal:
    "Every analysed setup and its outcome, logged in R. Voice sessions can be attached to entries. (Phase 6)",
  Performance:
    "Win rate, total and average R, drawdown and a cumulative-R curve — computed only from your own logged trades. Nothing is seeded or promised. (Phase 6)",
};

const TABS = [
  "Analyse",
  "Strategy",
  "Risk calc",
  "Trade plans",
  "Monitoring",
  "Voice",
  "Journal",
  "Performance",
] as const;
type Tab = (typeof TABS)[number];

export default function Home() {
  const [activeTab, setActiveTab] = useState<Tab>("Analyse");
  const [focusPlanId, setFocusPlanId] = useState<string | null>(null);

  return (
    <main
      style={{
        maxWidth: 760,
        margin: "0 auto",
        padding: "48px 20px",
        color: "#111",
      }}
    >
      <h1>Trading AI</h1>
      <p>
        Personal AI trading assistant. It reads your chart, checks the
        market against your own saved plan, and tells you what to do —
        including telling you to wait.
      </p>
      <p>
        <strong>
          No guaranteed win rate. Paper trade and backtest before any real
          money. This is not financial advice.
        </strong>
      </p>

      <nav
        style={{
          display: "flex",
          gap: 8,
          flexWrap: "wrap",
          marginBottom: 24,
          borderBottom: "1px solid #ccc",
          paddingBottom: 12,
        }}
      >
        {TABS.map((tab) => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            style={{
              padding: "8px 14px",
              fontSize: 14,
              cursor: "pointer",
              background: activeTab === tab ? "#111" : "#fff",
              color: activeTab === tab ? "#fff" : "#111",
              border: "1px solid #111",
              borderRadius: 6,
            }}
          >
            {tab}
          </button>
        ))}
      </nav>

      {activeTab === "Analyse" && (
        <AnalyseTab
          onPlanCreated={(planId) => {
            setFocusPlanId(planId);
            setActiveTab("Trade plans");
          }}
        />
      )}
      {activeTab === "Strategy" && <StrategyTab />}
      {activeTab === "Risk calc" && <RiskCalcTab />}
      {activeTab === "Trade plans" && (
        <TradePlansTab
          focusPlanId={focusPlanId}
          onFocusConsumed={() => setFocusPlanId(null)}
        />
      )}
      {activeTab === "Monitoring" && <MonitoringTab />}
      {activeTab === "Voice" && <VoiceTab />}
      {activeTab !== "Analyse" &&
        activeTab !== "Strategy" &&
        activeTab !== "Risk calc" &&
        activeTab !== "Trade plans" &&
        activeTab !== "Monitoring" &&
        activeTab !== "Voice" && (
          <div>
            <h2>{activeTab}</h2>
            <p>{PLACEHOLDERS[activeTab]}</p>
            <p style={{ fontSize: 13, color: "#555" }}>
              This tab is a placeholder for now. Phases 1–5 built
              Analyse, Strategy, Risk calc, Trade plans, Monitoring
              and Voice; the other tabs arrive with their phases.
            </p>
          </div>
        )}
    </main>
  );
}

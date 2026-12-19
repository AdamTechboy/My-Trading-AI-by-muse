"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { checkAuth, logout } from "../lib/api";
import AnalyseTab from "../components/AnalyseTab";
import BacktestTab from "../components/BacktestTab";
import BrokerTab from "../components/BrokerTab";
import JournalTab from "../components/JournalTab";
import MonitoringTab from "../components/MonitoringTab";
import PerformanceTab from "../components/PerformanceTab";
import RiskCalcTab from "../components/RiskCalcTab";
import ScorecardTab from "../components/ScorecardTab";
import StrategyTab from "../components/StrategyTab";
import TradePlansTab from "../components/TradePlansTab";
import VoiceTab from "../components/VoiceTab";

const TABS = [
  "Analyse",
  "Strategy",
  "Risk calc",
  "Trade plans",
  "Monitoring",
  "Broker",
  "Voice",
  "Journal",
  "Performance",
  "Scorecard",
  "Backtest",
] as const;

type Tab = (typeof TABS)[number];

const NAV_GROUPS: { label: string; items: Tab[] }[] = [
  { label: "DECISION TOOLS", items: ["Analyse", "Strategy", "Risk calc", "Trade plans"] },
  { label: "LIVE WORKSPACE", items: ["Monitoring", "Broker", "Voice"] },
  { label: "REVIEW & LEARN", items: ["Journal", "Performance", "Scorecard", "Backtest"] },
];

const PAGE_META: Record<Tab, { title: string; eyebrow: string; note: string }> = {
  Analyse: {
    title: "Chart analysis",
    eyebrow: "INTELLIGENCE",
    note: "Read the chart. Respect the plan. Let the risk engine have the final say.",
  },
  Strategy: {
    title: "Strategy studio",
    eyebrow: "RULES & PLAYBOOKS",
    note: "Build the rules that every setup must satisfy before it earns approval.",
  },
  "Risk calc": {
    title: "Risk calculator",
    eyebrow: "CAPITAL PROTECTION",
    note: "Model the downside first. A setup is not ready until its risk is understood.",
  },
  "Trade plans": {
    title: "Trade plans",
    eyebrow: "TRADE MANAGEMENT",
    note: "Keep every approved idea structured, visible, and accountable.",
  },
  Monitoring: {
    title: "Market monitoring",
    eyebrow: "SESSION CONTROL",
    note: "Track the decision lifecycle and make each transition explicit.",
  },
  Broker: {
    title: "Broker desk",
    eyebrow: "READ-ONLY",
    note: "Review account state and open positions. The app never places, modifies or cancels orders.",
  },
  Voice: {
    title: "Voice assistant",
    eyebrow: "CONVERSATIONAL CONTROL",
    note: "Talk through a setup and keep the reasoning attached to your workflow.",
  },
  Journal: {
    title: "Trade journal",
    eyebrow: "RECORD & REVIEW",
    note: "Review recorded trades and the decisions behind them.",
  },
  Performance: {
    title: "Performance",
    eyebrow: "MEASURE THE PROCESS",
    note: "Use recorded outcomes to understand consistency, not to predict the next trade.",
  },
  Scorecard: {
    title: "Scorecard",
    eyebrow: "MEASURED ACCURACY",
    note: "Every ENTER call measured against the candles that followed — the only probability this app displays.",
  },
  Backtest: {
    title: "Strategy backtest",
    eyebrow: "HISTORICAL VALIDATION",
    note: "Replay a plan against historical candles and inspect what the rules actually did.",
  },
};

const ICON_PATHS: Record<Tab, string> = {
  Analyse: "M11 3a8 8 0 1 0 5.3 14l4.2 4.2 1.4-1.4-4.2-4.2A8 8 0 0 0 11 3Zm0 2a6 6 0 1 1 0 12 6 6 0 0 1 0-12Z",
  Strategy: "M4 7h16M4 17h16M8 4v6m8 4v6",
  "Risk calc": "M12 3 20 6v5c0 5-3.4 8.2-8 10-4.6-1.8-8-5-8-10V6l8-3Zm-3 9 2 2 4-4",
  "Trade plans": "m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5",
  Monitoring: "M3 12h4l3-8 4 16 3-8h4",
  Broker: "M4 6.5A2.5 2.5 0 0 1 6.5 4H20v16H6.5A2.5 2.5 0 0 1 4 17.5v-11ZM4 8h16m-5 5h2",
  Voice: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Zm-6 8v1a6 6 0 0 0 12 0v-1m-6 7v3m-4 0h8",
  Journal: "M6 3h9l4 4v14H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm8 1v4h4M8 12h8m-8 4h8",
  Performance: "M4 19V5m0 14h17M7 15l4-5 3 2 5-7",
  Scorecard: "M5 4h14v16H5zM9 9l2 2 4-4M9 15h6",
  Backtest: "M4 7V3m0 4h4M4 7a9 9 0 1 1-1 8m9-10v5l3 2",
};

function NavIcon({ tab }: { tab: Tab }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      width="19"
      height="19"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={ICON_PATHS[tab]} />
    </svg>
  );
}

function renderTab(tab: Tab, focusPlanId: string | null, onPlanCreated: (id: string) => void, onFocusConsumed: () => void) {
  switch (tab) {
    case "Analyse":
      return <AnalyseTab onPlanCreated={onPlanCreated} />;
    case "Strategy":
      return <StrategyTab />;
    case "Risk calc":
      return <RiskCalcTab />;
    case "Trade plans":
      return <TradePlansTab focusPlanId={focusPlanId} onFocusConsumed={onFocusConsumed} />;
    case "Monitoring":
      return <MonitoringTab />;
    case "Broker":
      return <BrokerTab />;
    case "Voice":
      return <VoiceTab />;
    case "Journal":
      return <JournalTab />;
    case "Performance":
      return <PerformanceTab />;
    case "Scorecard":
      return <ScorecardTab />;
    case "Backtest":
      return <BacktestTab />;
  }
}

export default function Home() {
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<Tab>("Analyse");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [focusPlanId, setFocusPlanId] = useState<string | null>(null);
  // Step 1 auth guard: the session cookie lives on the backend's
  // origin, so the browser never sends it to this origin and
  // Next.js middleware cannot check it. The shell therefore asks
  // GET /auth/me on mount and sends unauthenticated users to
  // /login; lib/api.ts also redirects there on any later 401.
  const [authState, setAuthState] = useState<"checking" | "ok">("checking");

  useEffect(() => {
    let cancelled = false;
    checkAuth()
      .then((ok) => {
        if (cancelled) return;
        if (ok) setAuthState("ok");
        else router.replace("/login");
      })
      .catch(() => {
        // Backend unreachable or another failure: the login page
        // shows the error when the user tries to sign in.
        if (!cancelled) router.replace("/login");
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  if (authState === "checking") {
    return (
      <div className="app-shell">
        <div className="main-column">
          <main className="page-container">
            <p className="loading-note" role="status">Checking your session…</p>
          </main>
        </div>
      </div>
    );
  }

  const page = PAGE_META[activeTab];
  const tabNumber = String(TABS.indexOf(activeTab) + 1).padStart(2, "0");

  function handlePlanCreated(planId: string) {
    setFocusPlanId(planId);
    setActiveTab("Trade plans");
  }

  function handleFocusConsumed() {
    setFocusPlanId(null);
  }

  return (
    <div className="app-shell">
      <aside className={"sidebar" + (mobileMenuOpen ? " mobile-menu-open" : "")}>
        <div className="sidebar-mobile-header">
        <a className="brand-lockup" href="/" aria-label="Trading AI home">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 40 40" width="29" height="29" fill="none">
              <path d="M7 29V11h5l8 10 8-10h5v18h-5V19l-8 9-8-9v10H7Z" fill="currentColor" />
              <path d="M29 8h5" stroke="#22D3EE" strokeWidth="2.5" strokeLinecap="round" />
            </svg>
          </span>
          <span className="brand-copy">
            <strong>MUSE <span>AI</span></strong>
            <small>TRADING INTELLIGENCE</small>
          </span>
        </a>
        <span className="mobile-current-tab" aria-hidden="true">{activeTab}</span>
        <button
          className="mobile-menu-toggle"
          type="button"
          aria-label={mobileMenuOpen ? "Close navigation menu" : "Open navigation menu"}
          aria-expanded={mobileMenuOpen}
          aria-controls="primary-navigation"
          onClick={() => setMobileMenuOpen((open) => !open)}
        >
          {mobileMenuOpen ? (
            <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="m6 6 12 12M18 6 6 18" /></svg>
          ) : (
            <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
          )}
        </button>
        </div>

        <div className="workspace-switcher">
          <span className="workspace-avatar">M</span>
          <span className="workspace-copy">
            <small>WORKSPACE</small>
            <strong>Personal trading desk</strong>
          </span>
          <span className="workspace-chevron" aria-hidden="true">⌄</span>
        </div>

        <nav id="primary-navigation" className="sidebar-nav" aria-label="Main navigation" role="tablist">
          {NAV_GROUPS.map((group) => (
            <div className="nav-group" key={group.label}>
              <div className="nav-group-label">{group.label}</div>
              <div className="nav-group-items">
                {group.items.map((tab) => (
                  <button
                    className={"nav-item" + (activeTab === tab ? " is-active" : "")}
                    key={tab}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === tab}
                    aria-controls="workspace-panel"
                    onClick={() => {
                      setActiveTab(tab);
                      setMobileMenuOpen(false);
                    }}
                  >
                    <span className="nav-icon"><NavIcon tab={tab} /></span>
                    <span className="nav-label">{tab}</span>
                    {activeTab === tab && <span className="nav-active-mark" aria-hidden="true" />}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="engine-card">
            <span className="engine-icon" aria-hidden="true">✳</span>
            <div>
              <strong>Rule-first intelligence</strong>
              <p>AI reads the setup. The risk engine validates the numbers.</p>
            </div>
          </div>
          <button
            className="nav-item"
            type="button"
            onClick={async () => {
              try {
                await logout();
              } finally {
                router.replace("/login");
              }
            }}
          >
            <span className="nav-label">Log out</span>
          </button>
          <div className="sidebar-footnote">
            <span className="footnote-dot" />
            <span>PERSONAL WORKSPACE</span>
            <span className="footnote-version">v0.4</span>
          </div>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-breadcrumb">
            <span className="breadcrumb-muted">Workspace</span>
            <span className="breadcrumb-slash">/</span>
            <span className="breadcrumb-current">{page.title}</span>
          </div>
          <div className="topbar-right">
            <span className="topbar-chip"><span className="chip-dot" /> DECISION SUPPORT</span>
            <span className="topbar-divider" />
            <span className="topbar-caption">MUSE AI · PRIVATE DESK</span>
          </div>
        </header>

        <main className="page-container">
          <section className="page-heading">
            <div className="page-heading-copy">
              <div className="page-eyebrow">
                <span>TRADING WORKSPACE</span>
                <span className="eyebrow-divider">/</span>
                <span>{page.eyebrow}</span>
              </div>
              <h1>{page.title}</h1>
              <p>{page.note}</p>
            </div>
            <div className="page-index">
              <span>WORKSPACE VIEW</span>
              <strong>{tabNumber}<i> / {TABS.length}</i></strong>
            </div>
          </section>

          {activeTab === "Analyse" && (
            <section className="workflow-strip" aria-label="Analysis workflow">
              <div className="workflow-step">
                <span className="workflow-number">01</span>
                <span><strong>Define your rules</strong><small>Choose the active strategy</small></span>
              </div>
              <span className="workflow-connector" aria-hidden="true" />
              <div className="workflow-step is-current">
                <span className="workflow-number">02</span>
                <span><strong>Read the chart</strong><small>Upload a clear screenshot</small></span>
              </div>
              <span className="workflow-connector" aria-hidden="true" />
              <div className="workflow-step">
                <span className="workflow-number">03</span>
                <span><strong>Validate the risk</strong><small>Review the engine verdict</small></span>
              </div>
            </section>
          )}

          <section
            id="workspace-panel"
            className="view-content"
            data-page={activeTab.toLowerCase().replaceAll(" ", "-")}
            role="tabpanel"
            aria-label={page.title}
            key={activeTab}
          >
            {renderTab(activeTab, focusPlanId, handlePlanCreated, handleFocusConsumed)}
          </section>

          <footer className="workspace-footer">
            <span>BUILT FOR DISCIPLINED DECISIONS</span>
            <span>Analysis is decision support, not a guarantee of results or financial advice.</span>
          </footer>
        </main>
      </div>
    </div>
  );
}

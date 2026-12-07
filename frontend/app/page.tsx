const TABS = [
  {
    name: "Analyse",
    description:
      "Drop in a TradingView or MT5 chart screenshot (Phase 2) or share your live screen (Phase 4). The AI reads it against your saved plan and returns BUY, SELL, or NO TRADE — with the per-rule checklist.",
  },
  {
    name: "Strategy",
    description:
      "Your saved trading plan: style, market, timeframes, strategy (ICT, SMC, and others from the registry), entry conditions, stop-loss rule, minimum risk-to-reward, maximum account risk, maximum trades per day.",
  },
  {
    name: "Risk calc",
    description:
      "Deterministic risk calculator. Entry, stop loss and take profit in — risk distance, reward distance, risk-to-reward, risk amount and position size out. Every number comes from the backend risk engine; nothing is guessed.",
  },
  {
    name: "Journal",
    description:
      "Every analysed setup and its outcome, logged in R. Voice sessions can be attached to entries.",
  },
  {
    name: "Performance",
    description:
      "Win rate, total and average R, drawdown and a cumulative-R curve — computed only from your own logged trades. Nothing is seeded or promised.",
  },
] as const;

export default function Home() {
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
      <h2>Five tabs</h2>
      <ul>
        {TABS.map((tab) => (
          <li key={tab.name} style={{ marginBottom: 16 }}>
            <strong>{tab.name}.</strong> {tab.description}
          </li>
        ))}
      </ul>
      <p>
        This is the minimal frontend shell. The five tabs above are
        placeholders describing what each tab will do. The backend API
        skeleton lives in <code>backend/</code>; the product design lives
        in <code>docs/</code>.
      </p>
    </main>
  );
}

"use client";

// Review (Phase R5): Scorecard + Performance + Backtest.

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import BacktestTab from "../../../components/BacktestTab";
import PerformanceTab from "../../../components/PerformanceTab";
import ScorecardTab from "../../../components/ScorecardTab";
import Segmented from "../../../components/Segmented";

type View = "scorecard" | "performance" | "backtest";

function Review() {
  const params = useSearchParams();
  const router = useRouter();
  const initial = params.get("view");
  const [view, setView] = useState<View>(
    initial === "performance" || initial === "backtest" ? initial : "scorecard",
  );

  function change(next: View) {
    setView(next);
    router.replace(next === "scorecard" ? "/review" : `/review?view=${next}`, {
      scroll: false,
    });
  }

  return (
    <div>
      <Segmented<View>
        label="Review view"
        value={view}
        onChange={change}
        options={[
          { value: "scorecard", label: "Scorecard" },
          { value: "performance", label: "Performance" },
          { value: "backtest", label: "Backtest" },
        ]}
      />
      {view === "scorecard" && <ScorecardTab />}
      {view === "performance" && <PerformanceTab />}
      {view === "backtest" && <BacktestTab />}
    </div>
  );
}

export default function ReviewPage() {
  return (
    <Suspense fallback={<p className="loading-note">Loading…</p>}>
      <Review />
    </Suspense>
  );
}

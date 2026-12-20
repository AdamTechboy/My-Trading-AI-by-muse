"use client";

// Plans (Phase R5): one page — Plan rules + Setups.

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import Segmented from "../../../components/Segmented";
import StrategyTab from "../../../components/StrategyTab";
import TradePlansTab from "../../../components/TradePlansTab";

type View = "rules" | "setups";

function Plans() {
  const params = useSearchParams();
  const router = useRouter();
  const [view, setView] = useState<View>(
    params.get("view") === "setups" ? "setups" : "rules",
  );

  function change(next: View) {
    setView(next);
    router.replace(next === "rules" ? "/plans" : "/plans?view=setups", {
      scroll: false,
    });
  }

  return (
    <div>
      <Segmented<View>
        label="Plans view"
        value={view}
        onChange={change}
        options={[
          { value: "rules", label: "Plan rules" },
          { value: "setups", label: "Setups" },
        ]}
      />
      {view === "rules" ? <StrategyTab /> : <TradePlansTab />}
    </div>
  );
}

export default function PlansPage() {
  return (
    <Suspense fallback={<p className="loading-note">Loading…</p>}>
      <Plans />
    </Suspense>
  );
}

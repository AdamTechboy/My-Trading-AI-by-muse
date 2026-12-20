"use client";

// Plan / Setup detail (Phase R5). ?kind=setup opens a saved setup;
// default opens the plan-rules editor focused on that plan.

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import StrategyTab from "../../../../components/StrategyTab";
import TradePlansTab from "../../../../components/TradePlansTab";

function Detail() {
  const params = useParams();
  const search = useSearchParams();
  const id = String(params.id ?? "");
  const isSetup = search.get("kind") === "setup";
  return (
    <div>
      <Link className="chip-link" href={isSetup ? "/plans?view=setups" : "/plans"}>
        ← Plans
      </Link>
      {isSetup ? (
        <TradePlansTab focusPlanId={id} />
      ) : (
        <StrategyTab focusPlanId={id} />
      )}
    </div>
  );
}

export default function PlanDetailPage() {
  return (
    <Suspense fallback={<p className="loading-note">Loading…</p>}>
      <Detail />
    </Suspense>
  );
}

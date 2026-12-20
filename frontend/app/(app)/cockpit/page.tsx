"use client";

// Cockpit (Phase R5): Analyse + Live monitoring + Voice in one place.

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import AnalyseTab from "../../../components/AnalyseTab";
import MonitoringTab from "../../../components/MonitoringTab";
import Segmented from "../../../components/Segmented";
import VoiceTab from "../../../components/VoiceTab";

type View = "analyse" | "live" | "voice";

function Cockpit() {
  const params = useSearchParams();
  const router = useRouter();
  const initial = params.get("view");
  const [view, setView] = useState<View>(
    initial === "live" || initial === "voice" ? initial : "analyse",
  );

  function change(next: View) {
    setView(next);
    router.replace(next === "analyse" ? "/cockpit" : `/cockpit?view=${next}`, {
      scroll: false,
    });
  }

  return (
    <div>
      <div className="cockpit-bar">
        <Segmented<View>
          label="Cockpit view"
          value={view}
          onChange={change}
          options={[
            { value: "analyse", label: "Analyse" },
            { value: "live", label: "Live" },
            { value: "voice", label: "Voice" },
          ]}
        />
        <Link className="chip-link" href="/tools/risk">
          Risk
        </Link>
      </div>
      {view === "analyse" && (
        <AnalyseTab
          onPlanCreated={(id) => router.push(`/plans/${id}?kind=setup`)}
        />
      )}
      {view === "live" && <MonitoringTab />}
      {view === "voice" && <VoiceTab />}
    </div>
  );
}

export default function CockpitPage() {
  return (
    <Suspense fallback={<p className="loading-note">Loading…</p>}>
      <Cockpit />
    </Suspense>
  );
}

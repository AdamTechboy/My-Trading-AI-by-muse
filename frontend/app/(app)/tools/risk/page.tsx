"use client";

import Link from "next/link";
import RiskCalcTab from "../../../../components/RiskCalcTab";

export default function RiskPage() {
  return (
    <div>
      <Link className="chip-link" href="/cockpit">
        ← Cockpit
      </Link>
      <RiskCalcTab />
    </div>
  );
}

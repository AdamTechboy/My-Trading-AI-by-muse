"use client";

// Trade detail (Phase R5): journal opened on one entry.

import Link from "next/link";
import { useParams } from "next/navigation";
import JournalTab from "../../../../components/JournalTab";

export default function JournalDetailPage() {
  const params = useParams();
  const id = String(params.id ?? "");
  return (
    <div>
      <Link className="chip-link" href="/journal">
        ← Journal
      </Link>
      <JournalTab focusEntryId={id} />
    </div>
  );
}

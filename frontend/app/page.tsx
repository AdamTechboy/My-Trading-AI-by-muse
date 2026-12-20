"use client";

// Root (Phase R5): land on the cockpit. Old ?tab= links redirect
// to their real route.

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { legacyTabRedirect } from "../lib/navigation";

function Redirect() {
  const router = useRouter();
  const params = useSearchParams();
  useEffect(() => {
    router.replace(legacyTabRedirect(params.get("tab")));
  }, [router, params]);
  return <p className="loading-note">Loading…</p>;
}

export default function Home() {
  return (
    <Suspense fallback={<p className="loading-note">Loading…</p>}>
      <Redirect />
    </Suspense>
  );
}

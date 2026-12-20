import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  NAV_ITEMS,
  activeNavHref,
  legacyTabRedirect,
  pageTitle,
} from "./navigation.ts";

test("bottom nav is exactly the five phone-app destinations", () => {
  assert.deepEqual(
    NAV_ITEMS.map((i) => i.label),
    ["Cockpit", "Plans", "Journal", "Review", "Settings"],
  );
  assert.deepEqual(
    NAV_ITEMS.map((i) => i.href),
    ["/cockpit", "/plans", "/journal", "/review", "/settings"],
  );
});

test("active nav follows deep links", () => {
  assert.equal(activeNavHref("/cockpit"), "/cockpit");
  assert.equal(activeNavHref("/plans/abc"), "/plans");
  assert.equal(activeNavHref("/journal/42"), "/journal");
  assert.equal(activeNavHref("/review"), "/review");
  assert.equal(activeNavHref("/settings"), "/settings");
  assert.equal(activeNavHref("/tools/risk"), "/cockpit");
  assert.equal(activeNavHref("/login"), null);
});

test("page titles are single words, no filler", () => {
  assert.equal(pageTitle("/cockpit"), "Cockpit");
  assert.equal(pageTitle("/plans/abc"), "Plan");
  assert.equal(pageTitle("/journal/42"), "Trade");
  assert.equal(pageTitle("/tools/risk"), "Risk");
});

test("legacy tab state redirects to real routes", () => {
  assert.equal(legacyTabRedirect(null), "/cockpit");
  assert.equal(legacyTabRedirect("Analyse"), "/cockpit");
  assert.equal(legacyTabRedirect("Monitoring"), "/cockpit?view=live");
  assert.equal(legacyTabRedirect("Voice"), "/cockpit?view=voice");
  assert.equal(legacyTabRedirect("Strategy"), "/plans");
  assert.equal(legacyTabRedirect("Trade plans"), "/plans?view=setups");
  assert.equal(legacyTabRedirect("Risk calc"), "/tools/risk");
  assert.equal(legacyTabRedirect("Broker"), "/settings");
  assert.equal(legacyTabRedirect("Scorecard"), "/review?view=scorecard");
  assert.equal(legacyTabRedirect("nonsense"), "/cockpit");
});

test("shell has bottom nav, sidebar, auth guard and logout", () => {
  const shell = readFileSync(
    new URL("../components/AppShell.tsx", import.meta.url),
    "utf8",
  );
  assert.match(shell, /bottom-nav/);
  assert.match(shell, /sidebar-nav/);
  assert.match(shell, /checkAuth/);
  assert.match(shell, /logout\(\)/);
  assert.match(shell, /aria-current/);
});

test("no Strategy / Trade plans tab labels remain in the shell or pages", () => {
  for (const path of [
    "../components/AppShell.tsx",
    "../app/(app)/cockpit/page.tsx",
    "../app/(app)/plans/page.tsx",
    "../app/(app)/review/page.tsx",
    "../app/(app)/settings/page.tsx",
  ]) {
    const src = readFileSync(new URL(path, import.meta.url), "utf8");
    assert.doesNotMatch(src, /Strategy tab|Trade plans tab|Strategy studio/);
  }
});

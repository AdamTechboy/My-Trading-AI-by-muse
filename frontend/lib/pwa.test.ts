// PWA tests (19 Dec 2026): manifest shape, service-worker cache
// rules — above all that API/trading data is network-only — and
// install-prompt state logic. Plain node, no live calls.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  NETWORK_ONLY_PREFIXES,
  buildManifest,
  cacheDecision,
  isIosSafari,
  isStandalone,
  shouldShowInstall,
} from "./pwa.ts";

const ORIGIN = "https://app.example.com";

test("manifest is installable-shaped and honest", () => {
  const manifest = buildManifest();
  assert.equal(manifest.name, "Muse AI — Trading Intelligence");
  assert.equal(manifest.short_name, "Muse AI");
  assert.equal(manifest.start_url, "/cockpit");
  assert.equal(manifest.scope, "/");
  assert.equal(manifest.display, "standalone");
  assert.equal(manifest.background_color, "#04070d");
  assert.equal(manifest.theme_color, "#04070d");
  assert.match(manifest.description, /never places/);
  assert.doesNotMatch(manifest.description, /win rate|guarantee/i);

  const bySize = new Map(
    manifest.icons.map((icon) => [`${icon.sizes}:${icon.purpose}`, icon]),
  );
  assert.ok(bySize.has("192x192:any"), "192 any icon required");
  assert.ok(bySize.has("512x512:any"), "512 any icon required");
  assert.ok(bySize.has("512x512:maskable"), "512 maskable icon required");
  for (const icon of manifest.icons) {
    assert.equal(icon.type, "image/png");
    assert.match(icon.src, /^\/icons\//);
  }
});

test("API and trading data are network-only, same-origin and cross-origin", () => {
  // Cross-origin backend (Render / localhost) — every path.
  for (const url of [
    "https://api.example.com/auth/me",
    "https://api.example.com/feed/price?instrument=EURUSD",
    "https://api.example.com/monitoring/sessions/1/tick",
    "http://localhost:8000/scorecard",
    "https://api.example.com/broker/account",
  ]) {
    assert.equal(
      cacheDecision({ url, origin: ORIGIN }),
      "network-only",
      url,
    );
  }
  // Phase R1: the API is same-origin through the /api proxy —
  // those paths must stay network-only, never cached.
  for (const url of [
    `${ORIGIN}/api/auth/me`,
    `${ORIGIN}/api/analysis/screenshot`,
    `${ORIGIN}/api/monitoring/sessions/1/tick`,
    // R3 SSE stream: network-only, never cached.
    `${ORIGIN}/api/monitoring/sessions/1/events`,
    `${ORIGIN}/api/scorecard`,
    `${ORIGIN}/api/health`,
  ]) {
    assert.equal(cacheDecision({ url, origin: ORIGIN }), "network-only", url);
  }
  // Same-origin API deployment — every network-only prefix.
  for (const prefix of NETWORK_ONLY_PREFIXES) {
    assert.equal(
      cacheDecision({ url: `${ORIGIN}${prefix}`, origin: ORIGIN }),
      "network-only",
      prefix,
    );
  }
  // Writes are never cached or replayed, anywhere.
  assert.equal(
    cacheDecision({
      url: `${ORIGIN}/_next/static/chunk.js`,
      method: "POST",
      origin: ORIGIN,
    }),
    "network-only",
  );
});

test("only static shell assets are cacheable", () => {
  assert.equal(
    cacheDecision({
      url: `${ORIGIN}/_next/static/chunks/main-abc123.js`,
      origin: ORIGIN,
    }),
    "cache-first",
  );
  assert.equal(
    cacheDecision({ url: `${ORIGIN}/icons/512`, origin: ORIGIN }),
    "stale-while-revalidate",
  );
  assert.equal(
    cacheDecision({ url: `${ORIGIN}/manifest.webmanifest`, origin: ORIGIN }),
    "stale-while-revalidate",
  );
  assert.equal(
    cacheDecision({
      url: "https://fonts.gstatic.com/s/manrope/font.woff2",
      origin: ORIGIN,
    }),
    "stale-while-revalidate",
  );
  // Navigations: network-first, offline page fallback in the worker.
  assert.equal(
    cacheDecision({ url: `${ORIGIN}/`, mode: "navigate", origin: ORIGIN }),
    "network-first",
  );
  assert.equal(
    cacheDecision({
      url: `${ORIGIN}/login`,
      mode: "navigate",
      origin: ORIGIN,
    }),
    "network-first",
  );
  // Unknown same-origin GETs default to network-only, never stale.
  assert.equal(
    cacheDecision({ url: `${ORIGIN}/some-rsc-payload`, origin: ORIGIN }),
    "network-only",
  );
});

test("public/sw.js mirrors the network-only rules and safety properties", () => {
  const sw = readFileSync(new URL("../public/sw.js", import.meta.url), "utf8");
  for (const prefix of NETWORK_ONLY_PREFIXES) {
    assert.ok(sw.includes(`"${prefix}"`), `sw.js missing ${prefix}`);
  }
  // Honest offline fallback, no background sync / replay.
  assert.match(sw, /offline\.html/);
  assert.doesNotMatch(sw, /addEventListener\("sync"/);
  assert.doesNotMatch(sw, /addEventListener\("push"/);
  // Update flow is explicit, not a silent takeover.
  assert.match(sw, /SKIP_WAITING/);
  assert.doesNotMatch(sw, /install[\s\S]{0,200}skipWaiting\(\)/);
});

test("offline page carries the do-not-trade warning", () => {
  const offline = readFileSync(
    new URL("../public/offline.html", import.meta.url),
    "utf8",
  );
  assert.match(offline, /do not\s+trade on this screen/);
  assert.match(offline, /never serves cached prices or instructions/);
});

test("install UI hides when standalone and after dismissal", () => {
  assert.equal(
    isStandalone({ displayModeStandalone: true }),
    true,
  );
  assert.equal(
    isStandalone({ displayModeStandalone: false, navigatorStandalone: true }),
    true,
  );
  assert.equal(isStandalone({ displayModeStandalone: false }), false);

  const now = 1_700_000_000_000;
  assert.equal(
    shouldShowInstall({ standalone: true, dismissedAt: null, now }),
    false,
  );
  assert.equal(
    shouldShowInstall({ standalone: false, dismissedAt: null, now }),
    true,
  );
  assert.equal(
    shouldShowInstall({ standalone: false, dismissedAt: now - 1000, now }),
    false,
  );
  const fifteenDays = 15 * 24 * 60 * 60 * 1000;
  assert.equal(
    shouldShowInstall({
      standalone: false,
      dismissedAt: now - fifteenDays,
      now,
    }),
    true,
  );
});

test("iOS Safari detection for manual install steps", () => {
  assert.equal(
    isIosSafari(
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    ),
    true,
  );
  assert.equal(
    isIosSafari(
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/120.0 Mobile/15E148 Safari/604.1",
    ),
    false,
  );
  assert.equal(
    isIosSafari(
      "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36",
    ),
    false,
  );
});

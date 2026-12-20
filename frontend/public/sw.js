/* Muse AI — Trading Intelligence service worker (PWA, 19 Dec 2026).
 *
 * HARD SAFETY RULE: cache the app shell's static assets only.
 * API calls, prices, instructions, scorecard, journal and
 * account/broker data are NETWORK-ONLY, never served from cache.
 * Navigations are network-first; when the network is gone the
 * honest offline page is shown instead of a cached screen that
 * could present a stale WAIT/ENTER as live.
 *
 * No background sync, no push, no request replay of any kind.
 *
 * Cache rules mirror lib/pwa.ts (cacheDecision) — the frontend
 * tests assert both agree on the network-only paths.
 *
 * Update flow: bump CACHE_VERSION when this file's rules change.
 * A new worker waits instead of taking over silently; the page
 * (components/PwaManager.tsx) shows an "update available" prompt
 * and only then posts SKIP_WAITING, after which the page reloads
 * once. Navigations are network-first and build assets are
 * content-hashed, so a new deploy is picked up online even before
 * the worker itself changes.
 */

const CACHE_VERSION = "muse-ai-v2";
const STATIC_CACHE = CACHE_VERSION + "-static";
const RUNTIME_CACHE = CACHE_VERSION + "-runtime";
const OFFLINE_URL = "/offline.html";

const PRECACHE_URLS = [
  OFFLINE_URL,
  "/manifest.webmanifest",
  "/icons/192",
  "/icons/512",
  "/icons/maskable-512",
];

// Same-origin prefixes that must NEVER be served from cache.
// Since Phase R1 the API is same-origin through the /api proxy,
// so "/api/" is the critical prefix; the bare backend prefixes
// stay as defence in depth. Keep in sync with
// NETWORK_ONLY_PREFIXES in lib/pwa.ts.
const NETWORK_ONLY_PREFIXES = [
  "/api/",
  "/auth/",
  "/analysis",
  "/analyses",
  "/monitoring",
  "/scorecard",
  "/journal",
  "/broker",
  "/feed",
  "/news",
  "/trade-plans",
  "/strategies",
  "/voice",
  "/backtests",
  "/performance",
  "/notifications",
  "/ai-usage",
  "/health",
];

function cacheDecision(request) {
  if (request.method !== "GET") return "network-only";

  let url;
  try {
    url = new URL(request.url);
  } catch (error) {
    return "network-only";
  }

  if (url.origin !== self.location.origin) {
    if (
      url.hostname === "fonts.googleapis.com" ||
      url.hostname === "fonts.gstatic.com"
    ) {
      return "stale-while-revalidate";
    }
    // Backend API and everything else off-origin: network-only.
    return "network-only";
  }

  const path = url.pathname;

  for (const prefix of NETWORK_ONLY_PREFIXES) {
    if (path.startsWith(prefix)) return "network-only";
  }

  if (request.mode === "navigate") return "network-first";

  if (path.startsWith("/_next/static/")) return "cache-first";

  if (
    path === "/manifest.webmanifest" ||
    path === OFFLINE_URL ||
    path.startsWith("/icons/")
  ) {
    return "stale-while-revalidate";
  }

  return "network-only";
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(STATIC_CACHE)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      // A failed precache (e.g. first install while flaky) must not
      // block activation; runtime caching will fill in online.
      .catch(() => undefined),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter(
            (key) =>
              key.startsWith("muse-ai-") &&
              key !== STATIC_CACHE &&
              key !== RUNTIME_CACHE,
          )
          .map((key) => caches.delete(key)),
      );
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response && response.ok) {
    const cache = await caches.open(STATIC_CACHE);
    cache.put(request, response.clone());
  }
  return response;
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(RUNTIME_CACHE);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response && (response.ok || response.type === "opaque")) {
        cache.put(request, response.clone());
      }
      return response;
    })
    .catch(() => cached);
  return cached || network;
}

async function networkFirstNavigation(request) {
  try {
    // Never cache navigation HTML: it is the authenticated shell and
    // a stale copy could present old instructions as live.
    return await fetch(request);
  } catch (error) {
    const offline = await caches.match(OFFLINE_URL);
    if (offline) return offline;
    return new Response(
      "You're offline — instructions and prices may be stale, do not trade on this screen.",
      { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } },
    );
  }
}

self.addEventListener("fetch", (event) => {
  const decision = cacheDecision(event.request);
  if (decision === "network-only") {
    // Straight to the network; the worker does not touch it at all.
    return;
  }
  if (decision === "cache-first") {
    event.respondWith(cacheFirst(event.request));
  } else if (decision === "stale-while-revalidate") {
    event.respondWith(staleWhileRevalidate(event.request));
  } else if (decision === "network-first") {
    event.respondWith(networkFirstNavigation(event.request));
  }
});

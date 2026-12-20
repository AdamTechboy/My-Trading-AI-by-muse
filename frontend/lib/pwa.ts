// PWA logic for the Trading AI frontend (installable app, 19 Dec 2026).
//
// Pure, testable helpers shared by app/manifest.ts, the install UI
// (components/PwaManager.tsx) and the tests. The service worker itself
// lives in public/sw.js (plain JS, served as-is) and mirrors the cache
// rules below — the tests read that file and assert the rules match.
//
// HARD SAFETY RULE: the service worker caches the app shell's static
// assets only. API calls, prices, instructions, scorecard, journal and
// account/broker data are NETWORK-ONLY, never served from cache. If
// the network is gone the app shows an honest offline screen instead
// of a cached WAIT/ENTER dressed up as live.

export const PWA_NAME = "Muse AI — Trading Intelligence";
export const PWA_SHORT_NAME = "Muse AI";
export const PWA_DESCRIPTION =
  "Private single-user trading co-pilot: chart analysis against your saved plan, deterministic risk rules, live monitoring instructions and a measured scorecard. Decision support only — the app never places, modifies or cancels orders.";
export const PWA_BACKGROUND = "#04070d";
export const PWA_THEME = "#04070d";

// Icons are generated at request time by app/icons/[variant]/route.tsx
// (Next.js ImageResponse) from a text source in the repo, because the
// GitHub snapshot-push mechanism cannot push binary PNG files. The
// routes return real PNGs at exactly the declared sizes.
export const PWA_ICONS = [
  { src: "/icons/192", sizes: "192x192", type: "image/png", purpose: "any" },
  { src: "/icons/512", sizes: "512x512", type: "image/png", purpose: "any" },
  {
    src: "/icons/maskable-512",
    sizes: "512x512",
    type: "image/png",
    purpose: "maskable",
  },
] as const;

export function buildManifest() {
  return {
    name: PWA_NAME,
    short_name: PWA_SHORT_NAME,
    description: PWA_DESCRIPTION,
    id: "/",
    start_url: "/",
    scope: "/",
    display: "standalone" as const,
    orientation: "portrait" as const,
    background_color: PWA_BACKGROUND,
    theme_color: PWA_THEME,
    lang: "en",
    dir: "ltr" as const,
    categories: ["finance", "productivity"],
    icons: PWA_ICONS.map((icon) => ({ ...icon })),
  };
}

// ---------------------------------------------------------------------
// Service-worker cache rules (mirrored in public/sw.js)
// ---------------------------------------------------------------------

// Same-origin paths that must NEVER be served from cache. Since
// Phase R1 the API is same-origin through the /api proxy
// (next.config.mjs rewrites), so "/api/" is the critical prefix;
// the bare backend prefixes stay as defence in depth, and a
// direct-API-mode backend on another origin is network-only by
// the cross-origin rule below.
export const NETWORK_ONLY_PREFIXES = [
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
] as const;

export type CacheDecision =
  | "network-only"
  | "cache-first" // immutable hashed static assets
  | "stale-while-revalidate" // icons, manifest, fonts
  | "network-first"; // navigations, with offline-page fallback

export function cacheDecision(input: {
  url: string;
  method?: string;
  mode?: string;
  origin: string;
}): CacheDecision {
  const method = (input.method ?? "GET").toUpperCase();
  if (method !== "GET") return "network-only";

  let url: URL;
  try {
    url = new URL(input.url, input.origin);
  } catch {
    return "network-only";
  }

  // Cross-origin: the backend API (prices, instructions, account data)
  // and anything else off-origin is network-only, except web fonts,
  // which are static and carry no trading data.
  if (url.origin !== input.origin) {
    if (
      url.hostname === "fonts.googleapis.com" ||
      url.hostname === "fonts.gstatic.com"
    ) {
      return "stale-while-revalidate";
    }
    return "network-only";
  }

  const path = url.pathname;

  if (NETWORK_ONLY_PREFIXES.some((prefix) => path.startsWith(prefix))) {
    return "network-only";
  }

  if (input.mode === "navigate") return "network-first";

  // Next.js hashed build assets are immutable.
  if (path.startsWith("/_next/static/")) return "cache-first";

  if (
    path === "/manifest.webmanifest" ||
    path === "/offline.html" ||
    path.startsWith("/icons/")
  ) {
    return "stale-while-revalidate";
  }

  // Anything else same-origin (RSC payloads, unhashed files, …) is
  // network-only: when in doubt, never serve it stale.
  return "network-only";
}

// ---------------------------------------------------------------------
// Install-prompt state logic
// ---------------------------------------------------------------------

export const INSTALL_DISMISS_KEY = "muse-ai-install-dismissed-at";
export const INSTALL_DISMISS_DAYS = 14;

export function isStandalone(input: {
  displayModeStandalone: boolean;
  navigatorStandalone?: boolean;
}): boolean {
  return input.displayModeStandalone || input.navigatorStandalone === true;
}

export function shouldShowInstall(input: {
  standalone: boolean;
  dismissedAt: number | null;
  now: number;
}): boolean {
  if (input.standalone) return false;
  if (input.dismissedAt === null) return true;
  const dismissMs = INSTALL_DISMISS_DAYS * 24 * 60 * 60 * 1000;
  return input.now - input.dismissedAt >= dismissMs;
}

export function isIosSafari(userAgent: string): boolean {
  const ios = /iphone|ipad|ipod/i.test(userAgent);
  const safari = /safari/i.test(userAgent) && !/crios|fxios|edgios/i.test(userAgent);
  return ios && safari;
}

export const OFFLINE_MESSAGE =
  "You're offline — instructions and prices may be stale, do not trade on this screen.";

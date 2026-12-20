// Dark / light theme logic (20 Dec 2026, Techboy's instruction).
//
// Preference is "dark" | "light" | "system", persisted in
// localStorage. Default is the phone system preference
// (prefers-color-scheme); a manual choice overrides it and sticks.
// The resolved theme is written to <html data-theme="dark|light">
// before first paint by THEME_INIT_SCRIPT (app/layout.tsx), so there
// is no flash of the wrong theme. CSS variables in app/globals.css
// carry both palettes; the chart reads those variables and rebuilds
// on data-theme change (components/SetupChart.tsx).
//
// Status colours stay semantic and text-labelled in both themes:
// BUY green, SELL red, WAIT amber, GET READY blue, STOP red,
// MOVE STOP violet, TAKE PARTIAL orange. Contrast ratios for every
// text/background pair are asserted in lib/theme.test.ts (WCAG AA).

export type ThemePreference = "dark" | "light" | "system";
export type ResolvedTheme = "dark" | "light";

export const THEME_STORAGE_KEY = "muse-ai-theme";
export const THEME_CHANGE_EVENT = "muse-ai-theme-change";

// Browser chrome / PWA meta theme-color per resolved theme. The
// web app manifest itself is a static file and keeps the dark brand
// colour for the installed splash screen; the live meta tag follows
// the toggle.
export const THEME_COLORS: Record<ResolvedTheme, string> = {
  dark: "#04070d",
  light: "#f4f7fb",
};

export function parseThemePreference(
  value: string | null | undefined,
): ThemePreference {
  if (value === "dark" || value === "light" || value === "system") {
    return value;
  }
  return "system";
}

/** Stored manual choice wins; "system" follows the phone; when the
 *  system preference is unknown the dark terminal is the default. */
export function resolveTheme(
  preference: ThemePreference,
  systemPrefersDark: boolean | null,
): ResolvedTheme {
  if (preference === "dark" || preference === "light") return preference;
  if (systemPrefersDark === null) return "dark";
  return systemPrefersDark ? "dark" : "light";
}

/** Quick-toggle flips the resolved theme and stores it as a manual
 *  choice (Settings can return to "system"). */
export function toggledPreference(current: ResolvedTheme): ThemePreference {
  return current === "dark" ? "light" : "dark";
}

// Inline pre-paint script. Kept dependency-free and defensive:
// storage or matchMedia may throw in locked-down browsers, and the
// page must still render (dark default).
export const THEME_INIT_SCRIPT = `(function(){try{var p=localStorage.getItem("${THEME_STORAGE_KEY}");var t;if(p==="dark"||p==="light"){t=p}else{t=window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":(window.matchMedia&&window.matchMedia("(prefers-color-scheme: light)").matches?"light":"dark")}document.documentElement.setAttribute("data-theme",t);var m=document.querySelector('meta[name="theme-color"]');if(m){m.setAttribute("content",t==="light"?"${THEME_COLORS.light}":"${THEME_COLORS.dark}")}}catch(e){document.documentElement.setAttribute("data-theme","dark")}})();`;

// Palettes mirrored from app/globals.css so tests can compute WCAG
// contrast and assert the CSS carries the same values.
export const DARK_PALETTE = {
  bg: "#04070d",
  surface: "#0a1220",
  text: "#f4f8fc",
  textSoft: "#d3e0ee",
  muted: "#a9bccd",
  subtle: "#8ba2ba",
  accent: "#22d3ee",
  accentStrong: "#67e8f9",
  onAccent: "#02141c",
  buy: "#34d399",
  sell: "#fb7185",
  wait: "#fbbf24",
  ready: "#38bdf8",
  stop: "#f87171",
  stopBg: "#991b1b",
  hold: "#b6c4d6",
  moveSl: "#c084fc",
  partial: "#fb923c",
} as const;

export const LIGHT_PALETTE = {
  bg: "#f4f7fb",
  surface: "#ffffff",
  text: "#0b1b2e",
  textSoft: "#24384f",
  muted: "#3f5872",
  subtle: "#4a637c",
  accent: "#0369a1",
  accentStrong: "#075985",
  onAccent: "#ffffff",
  buy: "#047857",
  sell: "#be123c",
  wait: "#92400e",
  ready: "#0369a1",
  stop: "#b91c1c",
  stopBg: "#b91c1c",
  hold: "#475569",
  moveSl: "#7e22ce",
  partial: "#9a3412",
} as const;

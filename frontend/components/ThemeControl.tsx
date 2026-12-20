"use client";

// Dark / light controls (20 Dec 2026): quick toggle in the top bar
// (and on login), Dark/Light/System segmented control in Settings.
// Preference persists in localStorage; "system" follows the phone
// via prefers-color-scheme, including live changes. The resolved
// theme lives on <html data-theme> — set pre-paint by the init
// script in app/layout.tsx, so React state here only mirrors it for
// the button label and never gates first paint.

import { useCallback, useEffect, useState } from "react";
import {
  THEME_CHANGE_EVENT,
  THEME_COLORS,
  THEME_STORAGE_KEY,
  parseThemePreference,
  resolveTheme,
  toggledPreference,
  type ResolvedTheme,
  type ThemePreference,
} from "../lib/theme";
import Segmented from "./Segmented";

function systemPrefersDark(): boolean | null {
  if (typeof window === "undefined" || !window.matchMedia) return null;
  if (window.matchMedia("(prefers-color-scheme: dark)").matches) return true;
  if (window.matchMedia("(prefers-color-scheme: light)").matches) return false;
  return null;
}

function readPreference(): ThemePreference {
  try {
    return parseThemePreference(localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return "system";
  }
}

function applyTheme(resolved: ResolvedTheme) {
  document.documentElement.setAttribute("data-theme", resolved);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", THEME_COLORS[resolved]);
}

export function useTheme() {
  const [preference, setPreference] = useState<ThemePreference>("system");
  const [resolved, setResolved] = useState<ResolvedTheme>("dark");

  const sync = useCallback(() => {
    const pref = readPreference();
    const next = resolveTheme(pref, systemPrefersDark());
    setPreference(pref);
    setResolved(next);
    applyTheme(next);
  }, []);

  useEffect(() => {
    sync();
    const onChange = () => sync();
    window.addEventListener(THEME_CHANGE_EVENT, onChange);
    window.addEventListener("storage", onChange);
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    media?.addEventListener?.("change", onChange);
    return () => {
      window.removeEventListener(THEME_CHANGE_EVENT, onChange);
      window.removeEventListener("storage", onChange);
      media?.removeEventListener?.("change", onChange);
    };
  }, [sync]);

  const choose = useCallback((pref: ThemePreference) => {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, pref);
    } catch {
      // Storage blocked: theme still applies for this session.
    }
    const next = resolveTheme(pref, systemPrefersDark());
    setPreference(pref);
    setResolved(next);
    applyTheme(next);
    window.dispatchEvent(new Event(THEME_CHANGE_EVENT));
  }, []);

  return { preference, resolved, choose };
}

export function ThemeToggle() {
  const { resolved, choose } = useTheme();
  const next = toggledPreference(resolved);
  return (
    <button
      type="button"
      className="theme-toggle"
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
      onClick={() => choose(next)}
    >
      {resolved === "dark" ? (
        <svg aria-hidden="true" viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </svg>
      ) : (
        <svg aria-hidden="true" viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z" />
        </svg>
      )}
      <span>{next === "light" ? "Light" : "Dark"}</span>
    </button>
  );
}

export function ThemeSetting() {
  const { preference, choose } = useTheme();
  return (
    <div className="card">
      <h3>Theme</h3>
      <Segmented
        label="Theme"
        value={preference}
        onChange={choose}
        options={[
          { value: "dark", label: "Dark" },
          { value: "light", label: "Light" },
          { value: "system", label: "System" },
        ]}
      />
    </div>
  );
}

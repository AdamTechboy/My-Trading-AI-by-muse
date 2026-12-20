import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  DARK_PALETTE,
  LIGHT_PALETTE,
  THEME_COLORS,
  THEME_INIT_SCRIPT,
  THEME_STORAGE_KEY,
  parseThemePreference,
  resolveTheme,
  toggledPreference,
} from "./theme.ts";

test("stored manual choice wins over system", () => {
  assert.equal(resolveTheme("dark", false), "dark");
  assert.equal(resolveTheme("light", true), "light");
});

test("system follows phone preference, dark when unknown", () => {
  assert.equal(resolveTheme("system", true), "dark");
  assert.equal(resolveTheme("system", false), "light");
  assert.equal(resolveTheme("system", null), "dark");
});

test("invalid stored values fall back to system", () => {
  assert.equal(parseThemePreference(null), "system");
  assert.equal(parseThemePreference(undefined), "system");
  assert.equal(parseThemePreference("blue"), "system");
  assert.equal(parseThemePreference("dark"), "dark");
  assert.equal(parseThemePreference("light"), "light");
  assert.equal(parseThemePreference("system"), "system");
});

test("quick toggle flips resolved theme as manual choice", () => {
  assert.equal(toggledPreference("dark"), "light");
  assert.equal(toggledPreference("light"), "dark");
});

test("init script reads storage, sets data-theme and meta before paint", () => {
  assert.match(THEME_INIT_SCRIPT, new RegExp(THEME_STORAGE_KEY));
  assert.match(THEME_INIT_SCRIPT, /data-theme/);
  assert.match(THEME_INIT_SCRIPT, /prefers-color-scheme: dark/);
  assert.match(THEME_INIT_SCRIPT, /theme-color/);
  assert.ok(THEME_INIT_SCRIPT.includes(THEME_COLORS.light));
  assert.ok(THEME_INIT_SCRIPT.includes(THEME_COLORS.dark));
});

function luminance(hex: string): number {
  const h = hex.replace("#", "");
  const channel = (i: number) => {
    const c = parseInt(h.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(0) + 0.7152 * channel(2) + 0.0722 * channel(4);
}

function contrast(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

const TEXT_KEYS = [
  "text",
  "textSoft",
  "muted",
  "subtle",
  "accent",
  "accentStrong",
  "buy",
  "sell",
  "wait",
  "ready",
  "stop",
  "hold",
  "moveSl",
  "partial",
] as const;

for (const [name, palette] of [
  ["dark", DARK_PALETTE],
  ["light", LIGHT_PALETTE],
] as const) {
  test(`${name} theme text pairs meet WCAG AA on bg and surface`, () => {
    for (const key of TEXT_KEYS) {
      for (const bg of [palette.bg, palette.surface]) {
        const ratio = contrast(palette[key], bg);
        assert.ok(
          ratio >= 4.5,
          `${name} ${key} ${palette[key]} on ${bg} = ${ratio.toFixed(2)}:1`,
        );
      }
    }
    // Filled surfaces: primary button and STOP banner carry white /
    // on-accent text.
    assert.ok(contrast(palette.onAccent, palette.accent) >= 4.5);
    assert.ok(contrast("#ffffff", palette.stopBg) >= 4.5);
  });
}

test("globals.css carries both palettes under data-theme", () => {
  const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(css, /:root\[data-theme="light"\]/);
  for (const value of Object.values(LIGHT_PALETTE)) {
    assert.ok(
      css.toLowerCase().includes(value.toLowerCase()),
      `light palette value ${value} missing from globals.css`,
    );
  }
  for (const value of Object.values(DARK_PALETTE)) {
    assert.ok(
      css.toLowerCase().includes(value.toLowerCase()),
      `dark palette value ${value} missing from globals.css`,
    );
  }
});

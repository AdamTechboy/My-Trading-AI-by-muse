// Step 3: Lagos display + distinct unavailable states.
// Plain node: `node --test lib/news-calendar.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import {
  formatLagosTime,
  isNewsUnavailable,
  newsStatusLabel,
} from "./news-calendar.ts";

test("UTC event time renders in Africa/Lagos (UTC+1)", () => {
  // 13:30 UTC = 14:30 WAT.
  const label = formatLagosTime("2026-12-11T13:30:00+00:00");
  assert.match(label, /14:30 WAT$/);
  assert.match(label, /11 Dec/);
});

test("midnight UTC is 01:00 WAT next day boundary", () => {
  const label = formatLagosTime("2026-12-11T23:30:00+00:00");
  assert.match(label, /00:30 WAT$/);
  assert.match(label, /12 Dec/);
});

test("unconfigured and provider_down labels are distinct", () => {
  const unconfigured = newsStatusLabel("unconfigured");
  const down = newsStatusLabel("provider_down");
  assert.notEqual(unconfigured, down);
  assert.match(unconfigured, /not configured/);
  assert.match(down, /provider is down/);
  assert.match(unconfigured, /News data unavailable/);
  assert.match(down, /News data unavailable/);
});

test("unavailable statuses fail closed in the UI label", () => {
  for (const status of ["unconfigured", "provider_down", "unmappable"] as const) {
    assert.equal(isNewsUnavailable(status), true);
    assert.match(newsStatusLabel(status), /blocked/);
  }
  assert.equal(isNewsUnavailable("ok"), false);
  assert.equal(isNewsUnavailable("off"), false);
});

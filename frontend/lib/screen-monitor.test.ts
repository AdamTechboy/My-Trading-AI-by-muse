// Unit tests for frontend/lib/screen-monitor.ts (Feature 1).
//
// Runs under plain node — no test runner, no DOM:
//   npm test        (node --test lib/screen-monitor.test.ts)
// Node 22+ strips the erasable TypeScript in this file, so no build
// step is needed. The DOM capture helpers (drawVideoFrame,
// canvasToJpegFile) need a browser and are NOT covered here; the
// real-browser screen-share check is recorded as open in the
// checklist.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CHANGE_THRESHOLD,
  FINGERPRINT_HEIGHT,
  FINGERPRINT_WIDTH,
  ScreenMonitor,
  clampNextCheckSeconds,
  computeFingerprint,
  displayAiStatus,
  displayStatusForState,
  hasChanged,
  isFastCadence,
  meanAbsoluteDifference,
  nextCallDueInMs,
  shouldCallAI,
} from "./screen-monitor.ts";

const T0 = 1_000_000; // fixed "now" for the throttle tests

/** Build RGBA pixel data (alpha 255) for a width x height image. */
function rgba(
  width: number,
  height: number,
  fill: (x: number, y: number) => [number, number, number],
): Uint8ClampedArray {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const [r, g, b] = fill(x, y);
      const i = (y * width + x) * 4;
      data[i] = r;
      data[i + 1] = g;
      data[i + 2] = b;
      data[i + 3] = 255;
    }
  }
  return data;
}

// ----------------------------------------------------------------------
// Fingerprint
// ----------------------------------------------------------------------

test("fingerprint: uniform black image is all zeros, 64x36 cells", () => {
  const fp = computeFingerprint(rgba(128, 72, () => [0, 0, 0]), 128, 72);
  assert.equal(fp.length, FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT);
  assert.ok(fp.every((v) => v === 0));
});

test("fingerprint: uniform white image is all 255", () => {
  const fp = computeFingerprint(
    rgba(128, 72, () => [255, 255, 255]),
    128,
    72,
  );
  assert.ok(fp.every((v) => v === 255));
});

test("fingerprint: half black / half white splits left and right", () => {
  const fp = computeFingerprint(
    rgba(128, 72, (x) => (x < 64 ? [0, 0, 0] : [255, 255, 255])),
    128,
    72,
  );
  const left = fp.filter((_, i) => i % FINGERPRINT_WIDTH < 32);
  const right = fp.filter((_, i) => i % FINGERPRINT_WIDTH >= 32);
  assert.ok(left.every((v) => v === 0));
  assert.ok(right.every((v) => v === 255));
});

test("fingerprint: a small bright patch shows up, not washed out", () => {
  // One white 16x16 patch on a black 128x72 frame: the cells it
  // covers must be clearly brighter than the rest.
  const fp = computeFingerprint(
    rgba(128, 72, (x, y) =>
      x >= 56 && x < 72 && y >= 28 && y < 44 ? [255, 255, 255] : [0, 0, 0],
    ),
    128,
    72,
  );
  const bright = fp.filter((v) => v > 100);
  assert.ok(bright.length > 0, "patch must light up some cells");
  assert.ok(bright.length < fp.length / 4, "patch must stay local");
});

// ----------------------------------------------------------------------
// Mean absolute difference + change threshold
// ----------------------------------------------------------------------

test("MAD: identical fingerprints differ by 0", () => {
  const a = computeFingerprint(rgba(64, 36, () => [10, 20, 30]), 64, 36);
  const b = computeFingerprint(rgba(64, 36, () => [10, 20, 30]), 64, 36);
  assert.equal(meanAbsoluteDifference(a, b), 0);
});

test("MAD: black vs white is 255", () => {
  const a = computeFingerprint(rgba(64, 36, () => [0, 0, 0]), 64, 36);
  const b = computeFingerprint(
    rgba(64, 36, () => [255, 255, 255]),
    64,
    36,
  );
  assert.equal(meanAbsoluteDifference(a, b), 255);
});

test("MAD: mismatched lengths throw instead of silently comparing", () => {
  assert.throws(() => meanAbsoluteDifference([1, 2], [1]), RangeError);
});

test("hasChanged: first frame (no previous fingerprint) counts as changed", () => {
  const fp = computeFingerprint(rgba(64, 36, () => [0, 0, 0]), 64, 36);
  assert.equal(hasChanged(null, fp), true);
});

test("hasChanged: identical frames are not a change", () => {
  const a = computeFingerprint(rgba(64, 36, () => [80, 80, 80]), 64, 36);
  const b = computeFingerprint(rgba(64, 36, () => [80, 80, 80]), 64, 36);
  assert.equal(hasChanged(a, b), false);
});

test("hasChanged: a one-grey-level wobble is below the threshold", () => {
  const a = new Array(FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT).fill(100);
  const b = new Array(FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT).fill(101);
  assert.equal(meanAbsoluteDifference(a, b), 1);
  assert.equal(hasChanged(a, b), false);
});

test("hasChanged: MAD exactly at the threshold is NOT a change (strict >)", () => {
  const a = new Array(FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT).fill(100);
  const b = new Array(FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT).fill(
    100 + CHANGE_THRESHOLD,
  );
  assert.equal(meanAbsoluteDifference(a, b), CHANGE_THRESHOLD);
  assert.equal(hasChanged(a, b), false);
});

test("hasChanged: MAD above the threshold is a change", () => {
  const a = new Array(FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT).fill(100);
  const b = new Array(FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT).fill(102);
  assert.equal(hasChanged(a, b), true);
});

// ----------------------------------------------------------------------
// nextCheckSeconds clamping
// ----------------------------------------------------------------------

test("clampNextCheckSeconds: null/undefined stay null, range is 5-900", () => {
  assert.equal(clampNextCheckSeconds(null), null);
  assert.equal(clampNextCheckSeconds(undefined), null);
  assert.equal(clampNextCheckSeconds(3), 5);
  assert.equal(clampNextCheckSeconds(5), 5);
  assert.equal(clampNextCheckSeconds(60), 60);
  assert.equal(clampNextCheckSeconds(900), 900);
  assert.equal(clampNextCheckSeconds(1200), 900);
  assert.equal(clampNextCheckSeconds(NaN), null);
});

// ----------------------------------------------------------------------
// Throttle: 20s floor
// ----------------------------------------------------------------------

test("throttle: first changed frame goes straight through", () => {
  assert.equal(
    shouldCallAI({
      changed: true,
      lastCallAtMs: null,
      nowMs: T0,
      tradeOpen: false,
      displayStatus: "WATCHING",
    }),
    true,
  );
});

test("throttle: first unchanged frame does not call", () => {
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: null,
      nowMs: T0,
      tradeOpen: false,
      displayStatus: "WATCHING",
    }),
    false,
  );
});

test("throttle: changed chart, 19s since last call — no call", () => {
  assert.equal(
    shouldCallAI({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 19_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    false,
  );
});

test("throttle: changed chart, 20s since last call — call", () => {
  assert.equal(
    shouldCallAI({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 20_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    true,
  );
});

test("throttle: unchanged chart, floor long elapsed — still no call", () => {
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 120_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    false,
  );
});

// ----------------------------------------------------------------------
// Throttle: 8s fast cadence
// ----------------------------------------------------------------------

test("throttle: trade open, changed, 7s — no call; 8s — call", () => {
  const base = {
    changed: true,
    lastCallAtMs: T0,
    tradeOpen: true,
    displayStatus: "IN TRADE",
  };
  assert.equal(shouldCallAI({ ...base, nowMs: T0 + 7_000 }), false);
  assert.equal(shouldCallAI({ ...base, nowMs: T0 + 8_000 }), true);
});

test("throttle: GET READY, changed, 7s — no call; 8s — call", () => {
  const base = {
    changed: true,
    lastCallAtMs: T0,
    tradeOpen: false,
    displayStatus: "GET READY",
  };
  assert.equal(shouldCallAI({ ...base, nowMs: T0 + 7_000 }), false);
  assert.equal(shouldCallAI({ ...base, nowMs: T0 + 8_000 }), true);
});

test("throttle: GET READY without a trade still uses the 8s floor, not 20s", () => {
  assert.equal(
    shouldCallAI({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 9_000,
      tradeOpen: false,
      displayStatus: "GET READY",
    }),
    true,
  );
});

// ----------------------------------------------------------------------
// Throttle: nextCheckSeconds
// ----------------------------------------------------------------------

test("throttle: nextCheckSeconds fires without a chart change", () => {
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 59_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 60,
    }),
    false,
  );
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 60_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 60,
    }),
    true,
  );
});

test("throttle: nextCheckSeconds below 5 clamps to 5", () => {
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 5_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 3,
    }),
    true,
  );
});

test("throttle: nextCheckSeconds above 900 clamps to 900", () => {
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 899_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 1200,
    }),
    false,
  );
  assert.equal(
    shouldCallAI({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 900_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 1200,
    }),
    true,
  );
});

// ----------------------------------------------------------------------
// Countdown
// ----------------------------------------------------------------------

test("nextCallDueInMs: no call yet — due now if changed, never if not", () => {
  assert.equal(
    nextCallDueInMs({
      changed: true,
      lastCallAtMs: null,
      nowMs: T0,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    0,
  );
  assert.equal(
    nextCallDueInMs({
      changed: false,
      lastCallAtMs: null,
      nowMs: T0,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    Infinity,
  );
});

test("nextCallDueInMs: 10s after a call, 20s floor — 10s left if changed", () => {
  assert.equal(
    nextCallDueInMs({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 10_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    10_000,
  );
  // Unchanged chart with no nextCheck: nothing is scheduled.
  assert.equal(
    nextCallDueInMs({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 10_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    Infinity,
  );
});

test("nextCallDueInMs: floor elapsed — 0 if changed, Infinity if not", () => {
  assert.equal(
    nextCallDueInMs({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 25_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    0,
  );
  assert.equal(
    nextCallDueInMs({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 25_000,
      tradeOpen: false,
      displayStatus: "WAIT",
    }),
    Infinity,
  );
});

test("nextCallDueInMs: the sooner of floor and nextCheck wins", () => {
  // 10s after the call, chart changed: floor has 10s left, nextCheck
  // (60s) has 50s — the floor wins.
  assert.equal(
    nextCallDueInMs({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 10_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 60,
    }),
    10_000,
  );
  // Same moment, chart unchanged: only the nextCheck can fire — 50s.
  assert.equal(
    nextCallDueInMs({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 10_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 60,
    }),
    50_000,
  );
  // 25s after the call, chart changed: floor is due.
  assert.equal(
    nextCallDueInMs({
      changed: true,
      lastCallAtMs: T0,
      nowMs: T0 + 25_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 60,
    }),
    0,
  );
  // Same moment, chart unchanged: nextCheck still has 35s.
  assert.equal(
    nextCallDueInMs({
      changed: false,
      lastCallAtMs: T0,
      nowMs: T0 + 25_000,
      tradeOpen: false,
      displayStatus: "WAIT",
      nextCheckSeconds: 60,
    }),
    35_000,
  );
});

// ----------------------------------------------------------------------
// Display status + fast cadence
// ----------------------------------------------------------------------

test("displayStatusForState maps session states to the big status text", () => {
  assert.equal(displayStatusForState("WATCHING"), "WATCHING");
  assert.equal(displayStatusForState("WAITING"), "WAIT");
  assert.equal(displayStatusForState("CONFIRMATION"), "GET READY");
  assert.equal(displayStatusForState("IN_TRADE"), "IN TRADE");
  assert.equal(displayStatusForState("MANAGING"), "MANAGING");
  assert.equal(displayStatusForState("EXITED"), "EXITED");
  assert.equal(displayStatusForState("IDLE"), "IDLE");
});

test("displayAiStatus maps structured AI statuses to readable labels", () => {
  assert.equal(displayAiStatus("NO_SETUP"), "NO SETUP");
  assert.equal(displayAiStatus("WAIT"), "WAIT");
  assert.equal(displayAiStatus("GET_READY"), "GET READY");
  assert.equal(displayAiStatus("ENTER_BUY"), "BUY NOW");
  assert.equal(displayAiStatus("ENTER_SELL"), "SELL NOW");
  assert.equal(displayAiStatus("HOLD"), "HOLD");
  assert.equal(displayAiStatus("MOVE_SL"), "MOVE STOP");
  assert.equal(displayAiStatus("TAKE_PARTIAL"), "TAKE PARTIAL");
  assert.equal(displayAiStatus("EXIT"), "EXIT");
  assert.equal(displayAiStatus("STOP_TRADING"), "STOP TRADING");
  assert.equal(displayAiStatus("SOMETHING_NEW"), "SOMETHING_NEW");
});

test("isFastCadence: trade open or GET READY, nothing else", () => {
  assert.equal(isFastCadence(true, "IN TRADE"), true);
  assert.equal(isFastCadence(false, "GET READY"), true);
  assert.equal(isFastCadence(false, "WAIT"), false);
  assert.equal(isFastCadence(false, "WATCHING"), false);
});

// ----------------------------------------------------------------------
// ScreenMonitor controller
// ----------------------------------------------------------------------

test("ScreenMonitor: decide returns wait before start", () => {
  const m = new ScreenMonitor();
  assert.equal(m.isRunning, false);
  assert.equal(m.decide(T0, true, false, "WAIT"), "wait");
  assert.equal(m.aiCalls, 0);
});

test("ScreenMonitor: first changed frame calls, the next tick waits", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  assert.equal(m.aiCalls, 1);
  assert.equal(m.decide(T0 + 1_000, true, false, "WAIT"), "wait");
  assert.equal(m.decide(T0 + 20_000, true, false, "WAIT"), "call");
  assert.equal(m.aiCalls, 2);
});

test("ScreenMonitor: handleShareEnded stops the loop — no more calls", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  m.handleShareEnded();
  assert.equal(m.isRunning, false);
  assert.equal(m.shareEnded, true);
  // Even long after the floor, and even with a changed chart.
  assert.equal(m.decide(T0 + 120_000, true, false, "WAIT"), "wait");
  assert.equal(m.aiCalls, 1);
});

test("ScreenMonitor: stop() also ends the loop without marking share-ended", () => {
  const m = new ScreenMonitor();
  m.start();
  m.stop();
  assert.equal(m.isRunning, false);
  assert.equal(m.shareEnded, false);
  assert.equal(m.decide(T0, true, false, "WAIT"), "wait");
});

test("ScreenMonitor: start() after an ended share re-arms it", () => {
  const m = new ScreenMonitor();
  m.start();
  m.handleShareEnded();
  m.start();
  assert.equal(m.isRunning, true);
  assert.equal(m.shareEnded, false);
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
});

test("ScreenMonitor: noteNextCheck is honoured by decide and the countdown", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  m.noteNextCheck(60);
  assert.equal(m.decide(T0 + 30_000, false, false, "WAIT"), "wait");
  // 30s after the call, chart unchanged: nextCheck has 30s left.
  assert.equal(m.nextDueInMs(T0 + 30_000, false, false, "WAIT"), 30_000);
  // Same moment, chart changed: the 20s floor already elapsed.
  assert.equal(m.nextDueInMs(T0 + 30_000, true, false, "WAIT"), 0);
  assert.equal(m.decide(T0 + 60_000, false, false, "WAIT"), "call");
});

test("ScreenMonitor: countdown is 0 before the first changed frame", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.nextDueInMs(T0, true, false, "WAIT"), 0);
  assert.equal(m.nextDueInMs(T0, false, false, "WAIT"), Infinity);
});

// ----------------------------------------------------------------------
// Feature 9: forceNextCall ("check now")
// ----------------------------------------------------------------------

test("ScreenMonitor: forceNextCall makes the next decide call at once", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  // One second later, chart unchanged, floor not elapsed: normally wait.
  assert.equal(m.decide(T0 + 1_000, false, false, "WAIT"), "wait");
  m.forceNextCall();
  // "Check now": the next decide calls even with no chart change.
  assert.equal(m.decide(T0 + 1_000, false, false, "WAIT"), "call");
  assert.equal(m.aiCalls, 2);
  // The force is consumed: the tick after waits again.
  assert.equal(m.decide(T0 + 2_000, false, false, "WAIT"), "wait");
  assert.equal(m.aiCalls, 2);
});

test("ScreenMonitor: forceNextCall before start does nothing", () => {
  const m = new ScreenMonitor();
  m.forceNextCall();
  m.start();
  // First call is the normal first-changed-frame path, not the force.
  assert.equal(m.decide(T0, false, false, "WAIT"), "wait");
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  assert.equal(m.aiCalls, 1);
});

test("ScreenMonitor: stop() clears a pending force", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  m.forceNextCall();
  m.stop();
  m.start();
  assert.equal(m.decide(T0 + 1_000, false, false, "WAIT"), "wait");
  assert.equal(m.aiCalls, 1);
});

test("ScreenMonitor: handleShareEnded clears a pending force", () => {
  const m = new ScreenMonitor();
  m.start();
  assert.equal(m.decide(T0, true, false, "WAIT"), "call");
  m.forceNextCall();
  m.handleShareEnded();
  m.start();
  assert.equal(m.decide(T0 + 1_000, false, false, "WAIT"), "wait");
  assert.equal(m.aiCalls, 1);
});

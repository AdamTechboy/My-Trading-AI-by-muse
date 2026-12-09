// Tests for the multi-timeframe helpers (Feature 2).
//
// Plain node, same style as lib/screen-monitor.test.ts:
//   npm test  ->  node --test lib/screen-monitor.test.ts lib/multi-timeframe.test.ts
// No DOM, no browser: File objects are stubbed with a minimal shape
// (only `name` is ever read by the helpers under test).

import test from "node:test";
import assert from "node:assert/strict";

import {
  frameLabel,
  framesWithFiles,
  orderFrames,
  otherTimeframes,
  snapshotAgeSeconds,
  type MultiTimeframeFrame,
  type TimeframeSnapshot,
} from "./multi-timeframe.ts";

function fakeFile(name: string): File {
  return { name } as unknown as File;
}

function snap(
  timeframe: string,
  capturedAtMs: number,
): TimeframeSnapshot {
  return { timeframe, file: fakeFile(`${timeframe}.jpg`), capturedAtMs };
}

// ----------------------------------------------------------------------
// Ages
// ----------------------------------------------------------------------

test("snapshotAgeSeconds: exact ages, rounded, never negative", () => {
  assert.equal(snapshotAgeSeconds(1000, 46000), 45);
  assert.equal(snapshotAgeSeconds(1000, 1000), 0);
  // A capture timestamp in the future (clock skew) is 0, not negative.
  assert.equal(snapshotAgeSeconds(50000, 1000), 0);
  // Rounds to whole seconds.
  assert.equal(snapshotAgeSeconds(0, 1499), 1);
  assert.equal(snapshotAgeSeconds(0, 1500), 2);
});

// ----------------------------------------------------------------------
// Labels
// ----------------------------------------------------------------------

test("frameLabel: live frame vs snapshot, age clamped", () => {
  assert.equal(
    frameLabel({ timeframe: "15M", ageSeconds: 0, live: true }),
    "15M — live frame",
  );
  assert.equal(
    frameLabel({ timeframe: "D1", ageSeconds: 45, live: false }),
    "D1 — captured 45s ago",
  );
  assert.equal(
    frameLabel({ timeframe: "H4", ageSeconds: 3600, live: false }),
    "H4 — captured 3600s ago",
  );
  assert.equal(
    frameLabel({ timeframe: "H1", ageSeconds: -5, live: false }),
    "H1 — captured 0s ago",
  );
});

// ----------------------------------------------------------------------
// Timeframe lists
// ----------------------------------------------------------------------

test("otherTimeframes: plan order, live excluded", () => {
  assert.deepEqual(
    otherTimeframes(["D1", "H4", "H1", "M15", "M5"], "M15"),
    ["D1", "H4", "H1", "M5"],
  );
  assert.deepEqual(otherTimeframes(["15M", "5M"], "15M"), ["5M"]);
  assert.deepEqual(otherTimeframes(["15M"], "15M"), []);
  // A live timeframe the plan does not list changes nothing.
  assert.deepEqual(otherTimeframes(["15M", "5M"], "1H"), ["15M", "5M"]);
});

// ----------------------------------------------------------------------
// Frame ordering
// ----------------------------------------------------------------------

test("orderFrames: plan order highest-first whatever the capture order", () => {
  const now = 200_000;
  const frames = orderFrames(
    ["D1", "H4", "15M"],
    [snap("15M", 199_000), snap("D1", 80_000)],
    "H4",
    now,
  );
  assert.deepEqual(
    frames.map((f) => f.timeframe),
    ["D1", "H4", "15M"],
  );
  // The live frame is the H4 entry (age 0, live) even though no
  // snapshot was taken for it.
  assert.deepEqual(frames[1], {
    timeframe: "H4",
    ageSeconds: 0,
    live: true,
  });
  // Ages come from the capture timestamps.
  assert.equal(frames[0].ageSeconds, 120);
  assert.equal(frames[2].ageSeconds, 1);
  assert.equal(frames[0].live, false);
});

test("orderFrames: drops snapshots for timeframes outside the plan", () => {
  const frames = orderFrames(
    ["15M", "5M"],
    [snap("1W", 1000), snap("5M", 1000)],
    "15M",
    2000,
  );
  assert.deepEqual(
    frames.map((f) => f.timeframe),
    ["15M", "5M"],
  );
});

test("orderFrames: a snapshot for the live timeframe is covered by the live frame", () => {
  const frames = orderFrames(
    ["15M", "5M"],
    [snap("15M", 1000), snap("5M", 1000)],
    "15M",
    2000,
  );
  assert.deepEqual(
    frames.map((f) => [f.timeframe, f.live]),
    [
      ["15M", true],
      ["5M", false],
    ],
  );
});

test("orderFrames: live timeframe outside the plan produces snapshot-only frames", () => {
  const frames = orderFrames(
    ["15M", "5M"],
    [snap("5M", 1000)],
    "1H",
    2000,
  );
  assert.deepEqual(
    frames.map((f) => [f.timeframe, f.live]),
    [["5M", false]],
  );
});

test("orderFrames: no snapshots means just the live frame", () => {
  assert.deepEqual(orderFrames(["D1", "H4", "15M"], [], "15M", 1000), [
    { timeframe: "15M", ageSeconds: 0, live: true },
  ]);
});

// ----------------------------------------------------------------------
// Pairing frames with files
// ----------------------------------------------------------------------

test("framesWithFiles: pairs each frame with its file, in order", () => {
  const frames: MultiTimeframeFrame[] = [
    { timeframe: "D1", ageSeconds: 120, live: false },
    { timeframe: "15M", ageSeconds: 0, live: true },
  ];
  const live = fakeFile("live.jpg");
  const paired = framesWithFiles(
    frames,
    [snap("D1", 1000)],
    live,
  );
  assert.ok(paired);
  assert.deepEqual(
    paired.map((p) => [p.frame.timeframe, p.file.name]),
    [
      ["D1", "D1.jpg"],
      ["15M", "live.jpg"],
    ],
  );
});

test("framesWithFiles: null when a frame has no file", () => {
  const frames: MultiTimeframeFrame[] = [
    { timeframe: "D1", ageSeconds: 120, live: false },
    { timeframe: "15M", ageSeconds: 0, live: true },
  ];
  assert.equal(framesWithFiles(frames, [], fakeFile("live.jpg")), null);
});

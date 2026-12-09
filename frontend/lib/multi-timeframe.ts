// Multi-timeframe top-down analysis helpers (Feature 2).
//
// The pure logic lives here, separate from the MonitoringTab
// component, so it can be unit-tested under node without a DOM or a
// browser:
//   - a snapshot's age in seconds (clamped at 0 — a snapshot cannot
//     be from the future);
//   - the label sent with each image so the model can tell the
//     frames apart ("D1 — captured 45s ago", "M15 — live frame");
//   - ordering the frames into the plan's timeframe order (highest
//     first) whatever order the user captured them in, dropping any
//     timeframe the plan does not list (the backend would 422 it).
//
// The DOM work (drawing the shared video to a canvas, turning the
// canvas into a JPEG File) stays in screen-monitor.ts / the
// component. Snapshots live in frontend state for the session only
// — they are not persisted anywhere; the backend's analysis log
// records the frames and ages that were sent, not the images.

/** One captured snapshot: which timeframe, when it was taken. */
export interface TimeframeSnapshot {
  timeframe: string;
  /** The JPEG file captured from the shared screen. */
  file: File;
  /** Date.now() at capture time. */
  capturedAtMs: number;
}

/** One frame in a multi-timeframe call, as the backend expects it. */
export interface MultiTimeframeFrame {
  timeframe: string;
  /** Seconds since the snapshot was captured (0 for the live frame). */
  ageSeconds: number;
  /** True for the frame the trader's screen is showing right now. */
  live: boolean;
}

/** Whole seconds since the snapshot was captured; never negative. */
export function snapshotAgeSeconds(
  capturedAtMs: number,
  nowMs: number,
): number {
  return Math.max(0, Math.round((nowMs - capturedAtMs) / 1000));
}

/** The label sent with one image: "D1 — captured 45s ago" / "M15 — live frame". */
export function frameLabel(frame: MultiTimeframeFrame): string {
  if (frame.live) return `${frame.timeframe} — live frame`;
  return `${frame.timeframe} — captured ${Math.max(0, Math.round(frame.ageSeconds))}s ago`;
}

/** The plan's timeframes other than the live one, in plan order. */
export function otherTimeframes(
  planTimeframes: string[],
  liveTimeframe: string,
): string[] {
  return planTimeframes.filter((tf) => tf !== liveTimeframe);
}

/**
 * Order the frames for one analysis call: the plan's timeframe
 * order (highest first), whatever order the user captured them in.
 * Frames for timeframes the plan does not list are dropped — the
 * backend rejects them with a 422, so they must never be sent.
 * The live frame is the one whose timeframe is the live timeframe
 * and whose age is 0.
 */
export function orderFrames(
  planTimeframes: string[],
  snapshots: TimeframeSnapshot[],
  liveTimeframe: string,
  nowMs: number,
): MultiTimeframeFrame[] {
  const order = new Map(planTimeframes.map((tf, i) => [tf, i]));
  const frames: MultiTimeframeFrame[] = [];
  if (order.has(liveTimeframe)) {
    frames.push({ timeframe: liveTimeframe, ageSeconds: 0, live: true });
  }
  for (const snap of snapshots) {
    if (!order.has(snap.timeframe)) continue; // Not in this plan.
    if (snap.timeframe === liveTimeframe) continue; // Live covers it.
    frames.push({
      timeframe: snap.timeframe,
      ageSeconds: snapshotAgeSeconds(snap.capturedAtMs, nowMs),
      live: false,
    });
  }
  frames.sort((a, b) => order.get(a.timeframe)! - order.get(b.timeframe)!);
  return frames;
}

/**
 * Pair the ordered frames with the actual files to upload, in the
 * same order. Returns null when a frame has no file — the caller
 * must not send a frame it cannot show the model.
 */
export function framesWithFiles(
  frames: MultiTimeframeFrame[],
  snapshots: TimeframeSnapshot[],
  liveFile: File,
): { frame: MultiTimeframeFrame; file: File }[] | null {
  const byTimeframe = new Map(
    snapshots.map((s) => [s.timeframe, s.file]),
  );
  const out: { frame: MultiTimeframeFrame; file: File }[] = [];
  for (const frame of frames) {
    const file = frame.live ? liveFile : byTimeframe.get(frame.timeframe);
    if (!file) return null;
    out.push({ frame, file });
  }
  return out;
}

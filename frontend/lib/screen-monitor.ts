// Live screen monitoring helpers (Feature 1).
//
// The pure logic lives here, separate from the MonitoringTab component,
// so it can be unit-tested under node without a DOM or a browser:
//   - a tiny 64x36 grayscale fingerprint of a video frame, and the mean
//     absolute difference (MAD) between two fingerprints — the chart
//     counts as changed when MAD > ~1.5;
//   - the throttle that decides when the AI may be called, so a static
//     chart does not burn API calls: a changed chart AND at least 20s
//     since the last call (8s while a trade is open or the status is
//     GET READY), or the AI's own nextCheckSeconds (5-900) elapsed.
//   - a small ScreenMonitor controller that owns the per-session call
//     state (last call, AI-call count, running/ended) and is what the
//     component drives from its 1-second interval.
//
// The DOM work (drawing the shared video to a canvas, turning the
// canvas into a JPEG File) is in drawVideoFrame / canvasToJpegFile at
// the bottom. Those need a browser and are not covered by the node
// tests; the pure functions above them are.
//
// NOTE (Feature 3 — wired): the analysis response now carries
// nextCheckSeconds (clamped 5–900) and the monitor notes it after
// every AI call via noteNextCheck, so rule (b) fires on it.

export const FINGERPRINT_WIDTH = 64;
export const FINGERPRINT_HEIGHT = 36;
export const CHANGE_THRESHOLD = 1.5;
export const MIN_INTERVAL_MS = 20_000;
export const FAST_INTERVAL_MS = 8_000;
export const MAX_FRAME_WIDTH = 1280;
export const JPEG_QUALITY = 0.85;

// ----------------------------------------------------------------------
// Fingerprint
// ----------------------------------------------------------------------

/** Grayscale luminance of one RGBA pixel (Rec. 601 weights). */
export function pixelGray(r: number, g: number, b: number): number {
  return 0.299 * r + 0.587 * g + 0.114 * b;
}

/**
 * Downscale RGBA pixel data to a 64x36 grayscale fingerprint: one
 * average luminance per cell. `data` is the raw ImageData array
 * (4 bytes per pixel, row-major) for an image `width` x `height`.
 * Returns FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT values, 0-255.
 */
export function computeFingerprint(
  data: Uint8ClampedArray,
  width: number,
  height: number,
): number[] {
  const cells = FINGERPRINT_WIDTH * FINGERPRINT_HEIGHT;
  const sums = new Float64Array(cells);
  const counts = new Float64Array(cells);
  const total = width * height;
  for (let i = 0; i < total; i++) {
    const gray = pixelGray(data[i * 4], data[i * 4 + 1], data[i * 4 + 2]);
    const x = i % width;
    const y = Math.floor(i / width);
    const cx = Math.min(
      FINGERPRINT_WIDTH - 1,
      Math.floor((x / width) * FINGERPRINT_WIDTH),
    );
    const cy = Math.min(
      FINGERPRINT_HEIGHT - 1,
      Math.floor((y / height) * FINGERPRINT_HEIGHT),
    );
    const idx = cy * FINGERPRINT_WIDTH + cx;
    sums[idx] += gray;
    counts[idx] += 1;
  }
  const out: number[] = new Array(cells);
  for (let i = 0; i < cells; i++) {
    out[i] = counts[i] > 0 ? sums[i] / counts[i] : 0;
  }
  return out;
}

/** Mean absolute difference between two fingerprints (0-255 scale). */
export function meanAbsoluteDifference(
  a: readonly number[],
  b: readonly number[],
): number {
  if (a.length !== b.length) {
    throw new RangeError(
      `fingerprints must have the same length (${a.length} vs ${b.length})`,
    );
  }
  if (a.length === 0) return 0;
  let total = 0;
  for (let i = 0; i < a.length; i++) {
    total += Math.abs(a[i] - b[i]);
  }
  return total / a.length;
}

/**
 * True when the chart changed between two fingerprints. The first
 * frame (no previous fingerprint) always counts as changed, so the
 * first analysis runs immediately after sharing starts.
 */
export function hasChanged(
  prev: readonly number[] | null,
  next: readonly number[],
  threshold: number = CHANGE_THRESHOLD,
): boolean {
  if (prev === null) return true;
  return meanAbsoluteDifference(prev, next) > threshold;
}

// ----------------------------------------------------------------------
// Throttle
// ----------------------------------------------------------------------

/** The AI's own re-check interval, clamped to its allowed 5-900s range. */
export function clampNextCheckSeconds(
  value: number | null | undefined,
): number | null {
  if (value === null || value === undefined) return null;
  if (!Number.isFinite(value)) return null;
  return Math.min(900, Math.max(5, value));
}

/** Fast cadence: a trade is open, or the status is GET READY. */
export function isFastCadence(
  tradeOpen: boolean,
  displayStatus: string,
): boolean {
  return tradeOpen || displayStatus === "GET READY";
}

export interface ThrottleInput {
  /** The chart changed since the last sampled frame. */
  changed: boolean;
  /** Timestamp (ms) of the last AI call, or null before the first. */
  lastCallAtMs: number | null;
  /** Timestamp (ms) of the current tick. */
  nowMs: number;
  /** A trade is open (session IN_TRADE or MANAGING). */
  tradeOpen: boolean;
  /** Display status, e.g. "WAIT" or "GET READY". */
  displayStatus: string;
  /** The AI's own re-check interval in seconds, if it gave one. */
  nextCheckSeconds?: number | null;
}

/**
 * May the AI be called on this tick?
 *
 * (a) the chart changed AND the floor elapsed — 20s normally, 8s
 * while a trade is open or the status is GET READY; or
 * (b) the AI's own nextCheckSeconds elapsed since the last call
 * (no chart change required — the AI asked to be re-checked).
 * Before the first call, a changed frame goes straight through.
 */
export function shouldCallAI(input: ThrottleInput): boolean {
  const { changed, lastCallAtMs, nowMs, tradeOpen, displayStatus } = input;
  const nextCheckSeconds = clampNextCheckSeconds(input.nextCheckSeconds);
  if (lastCallAtMs === null) {
    return changed;
  }
  const elapsed = nowMs - lastCallAtMs;
  const floorMs = isFastCadence(tradeOpen, displayStatus)
    ? FAST_INTERVAL_MS
    : MIN_INTERVAL_MS;
  if (changed && elapsed >= floorMs) return true;
  if (nextCheckSeconds !== null && elapsed >= nextCheckSeconds * 1000) {
    return true;
  }
  return false;
}

/**
 * Milliseconds until the next AI call could be due. Infinity when no
 * call is scheduled: the chart is unchanged and the AI gave no
 * nextCheck — the next call waits on a chart change. 0 when a call
 * is already due (or no call has happened yet and the chart changed).
 *
 * The answer depends on whether the chart just changed: a changed
 * chart can call as soon as the floor expires; an unchanged chart
 * can only call when the AI's own nextCheck expires.
 */
export function nextCallDueInMs(input: ThrottleInput): number {
  const { changed, lastCallAtMs, nowMs, tradeOpen, displayStatus } = input;
  const nextCheckSeconds = clampNextCheckSeconds(input.nextCheckSeconds);
  if (lastCallAtMs === null) {
    // No call yet: a changed frame goes straight through; an
    // unchanged one waits for a chart change (no nextCheck exists).
    return changed ? 0 : Infinity;
  }
  const elapsed = nowMs - lastCallAtMs;
  const checkRemaining =
    nextCheckSeconds === null
      ? Infinity
      : nextCheckSeconds * 1000 - elapsed;
  if (!changed) {
    // Unchanged chart: only the AI's own re-check can fire.
    return checkRemaining === Infinity
      ? Infinity
      : Math.max(0, checkRemaining);
  }
  const floorMs = isFastCadence(tradeOpen, displayStatus)
    ? FAST_INTERVAL_MS
    : MIN_INTERVAL_MS;
  return Math.max(0, Math.min(floorMs - elapsed, checkRemaining));
}

/** Friendly display label for a monitoring session state. */
export function displayStatusForState(state: string): string {
  switch (state) {
    case "WAITING":
      return "WAIT";
    case "CONFIRMATION":
      return "GET READY";
    case "IN_TRADE":
      return "IN TRADE";
    case "MANAGING":
      return "MANAGING";
    case "EXITED":
      return "EXITED";
    case "IDLE":
      return "IDLE";
    default:
      return "WATCHING";
  }
}

/**
 * Friendly display label for a structured AI status (Feature 3).
 * The raw enum (e.g. "STOP_TRADING") is shown nowhere in the live
 * panel — the trader reads "STOP TRADING" instead.
 */
export function displayAiStatus(status: string): string {
  switch (status) {
    case "NO_SETUP":
      return "NO SETUP";
    case "WAIT":
      return "WAIT";
    case "GET_READY":
      return "GET READY";
    case "ENTER_BUY":
      return "BUY NOW";
    case "ENTER_SELL":
      return "SELL NOW";
    case "HOLD":
      return "HOLD";
    case "MOVE_SL":
      return "MOVE STOP";
    case "TAKE_PARTIAL":
      return "TAKE PARTIAL";
    case "EXIT":
      return "EXIT";
    case "STOP_TRADING":
      return "STOP TRADING";
    default:
      return status;
  }
}

// ----------------------------------------------------------------------
// Per-session controller
// ----------------------------------------------------------------------

/**
 * Owns one live-monitoring run's call state. The component drives it
 * from a 1-second interval: on each tick it calls decide() with the
 * freshly computed chart-change flag; on "call" it captures the frame
 * and runs the analysis + tick, on "wait" it does nothing. Ending the
 * screen share (or stop()) makes every later decide() return "wait",
 * so no API call can happen after the share ends.
 */
export class ScreenMonitor {
  private running = false;
  private ended = false;
  private lastCallAtMs: number | null = null;
  private nextCheckSeconds: number | null = null;
  private calls = 0;
  // Feature 9: the trader said "check now" — the next decide() call
  // fires an AI call regardless of the chart-change / floor rules.
  // Set only while running, consumed by the next decide(), cleared
  // by stop() / handleShareEnded().
  private forceNext = false;

  start(): void {
    this.running = true;
    this.ended = false;
  }

  stop(): void {
    this.running = false;
    this.forceNext = false;
  }

  /** The user (or the browser) ended the screen share: stop for good. */
  handleShareEnded(): void {
    this.running = false;
    this.ended = true;
    this.forceNext = false;
  }

  /** Feature 9: force the next decide() to call the AI immediately. */
  forceNextCall(): void {
    if (this.running) this.forceNext = true;
  }

  get isRunning(): boolean {
    return this.running;
  }

  get shareEnded(): boolean {
    return this.ended;
  }

  /** AI calls attempted in this run (attempts are what cost money). */
  get aiCalls(): number {
    return this.calls;
  }

  decide(
    nowMs: number,
    changed: boolean,
    tradeOpen: boolean,
    displayStatus: string,
  ): "call" | "wait" {
    if (!this.running) return "wait";
    if (this.forceNext) {
      // "Check now": bypass the chart-change / floor rules once.
      this.forceNext = false;
      this.lastCallAtMs = nowMs;
      this.calls += 1;
      return "call";
    }
    const ok = shouldCallAI({
      changed,
      lastCallAtMs: this.lastCallAtMs,
      nowMs,
      tradeOpen,
      displayStatus,
      nextCheckSeconds: this.nextCheckSeconds,
    });
    if (!ok) return "wait";
    this.lastCallAtMs = nowMs;
    this.calls += 1;
    return "call";
  }

  /** Record the AI's own re-check interval (null = no interval). */
  noteNextCheck(seconds: number | null | undefined): void {
    this.nextCheckSeconds = clampNextCheckSeconds(seconds);
  }

  nextDueInMs(
    nowMs: number,
    changed: boolean,
    tradeOpen: boolean,
    displayStatus: string,
  ): number {
    return nextCallDueInMs({
      changed,
      lastCallAtMs: this.lastCallAtMs,
      nowMs,
      tradeOpen,
      displayStatus,
      nextCheckSeconds: this.nextCheckSeconds,
    });
  }
}

// ----------------------------------------------------------------------
// DOM capture (browser only — not covered by the node tests)
// ----------------------------------------------------------------------

/**
 * Draw the shared video's current frame onto `canvas`, downscaled to
 * at most MAX_FRAME_WIDTH wide, and return its fingerprint. Returns
 * null while the video has no frame yet, or the canvas has no 2d
 * context. The canvas keeps the drawn frame, so the caller can turn
 * the same frame into a JPEG with canvasToJpegFile.
 */
export function drawVideoFrame(
  video: HTMLVideoElement,
  canvas: HTMLCanvasElement,
  maxWidth: number = MAX_FRAME_WIDTH,
): number[] | null {
  if (
    video.readyState < 2 ||
    video.videoWidth === 0 ||
    video.videoHeight === 0
  ) {
    return null;
  }
  const scale = Math.min(1, maxWidth / video.videoWidth);
  const width = Math.max(1, Math.round(video.videoWidth * scale));
  const height = Math.max(1, Math.round(video.videoHeight * scale));
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(video, 0, 0, width, height);
  const image = ctx.getImageData(0, 0, width, height);
  return computeFingerprint(image.data, width, height);
}

/** Turn the canvas (which holds the frame drawVideoFrame drew) into a JPEG File. */
export function canvasToJpegFile(
  canvas: HTMLCanvasElement,
  filename: string = "live-frame.jpg",
): Promise<File | null> {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => {
      if (!blob) {
        resolve(null);
        return;
      }
      resolve(new File([blob], filename, { type: "image/jpeg" }));
    }, "image/jpeg", JPEG_QUALITY);
  });
}

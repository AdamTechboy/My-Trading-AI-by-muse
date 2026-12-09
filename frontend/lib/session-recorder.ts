// Session recording (Feature 10).
//
// The pure logic lives here, separate from the MonitoringTab
// component, so it can be unit-tested under node without a DOM, a
// microphone, or a browser:
//   - a SessionRecorder state machine (idle -> recording -> stopped)
//     that records the shared screen + microphone to .webm via
//     MediaRecorder on a combined stream;
//   - the plain-text session log builder: every AI instruction from
//     the monitoring session's instruction_log (timestamped by the
//     backend) plus the hands-free conversation, merged in time order;
//   - the recording file name.
//
// The browser work (MediaRecorder, getUserMedia, MediaStream,
// downloading a blob) is behind injectable factories, so the node
// tests drive the recorder with fakes — the same pattern Feature 9
// used for the speech APIs.
//
// What is recorded, and what is not:
//   - the .webm holds the shared screen video and the trader's
//     microphone audio. If the microphone is denied, recording goes
//     ahead video-only and says so plainly — it never fails the
//     whole recording.
//   - the .webm does NOT capture the AI's synthetic voice (browser
//     speech synthesis is not routable into a MediaRecorder stream).
//     The log below records what the AI SAID, so the spoken
//     instruction is still in the record — just not in the audio.
//   - the recorder never touches the screen-share tracks: the
//     component owns the share and stops it. The recorder only stops
//     the microphone tracks it asked for.

export type RecorderState = "idle" | "recording" | "stopped";

/** One AI instruction, as the backend records it (see backend/monitoring.py: log_instruction). */
export interface InstructionLogEntryLike {
  at: string; // ISO timestamp, set by the backend when the instruction was issued
  state: string;
  instruction: string;
  rule: string;
  reasons: string[];
}

/** One line of the hands-free conversation on the Monitoring tab. */
export interface ConversationLine {
  at: string; // ISO timestamp, set in the browser when the line happened
  speaker: "you" | "ai";
  text: string;
}

// ----------------------------------------------------------------------
// Minimal media shapes (structural — fakes satisfy them too)
// ----------------------------------------------------------------------

export interface MediaStreamTrackLike {
  kind: string;
  stop: () => void;
}

export interface MediaStreamLike {
  getTracks(): MediaStreamTrackLike[];
  getVideoTracks(): MediaStreamTrackLike[];
  getAudioTracks(): MediaStreamTrackLike[];
  addTrack(track: MediaStreamTrackLike): void;
}

export interface MediaRecorderLike {
  readonly state: string;
  ondataavailable: ((event: { data: Blob }) => void) | null;
  onstop: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export interface SessionRecorderDeps {
  /** Microphone capture. Rejects (e.g. NotAllowedError) when denied. */
  getUserMedia: (
    constraints: MediaStreamConstraints,
  ) => Promise<MediaStreamLike>;
  /** Combine tracks into one stream for the recorder. */
  createStream: (tracks: MediaStreamTrackLike[]) => MediaStreamLike;
  /** Build the recorder for the combined stream. */
  createRecorder: (
    stream: MediaStreamLike,
    options?: { mimeType?: string },
  ) => MediaRecorderLike;
  /** Optional: pick the first supported mime type (browser default when omitted). */
  isTypeSupported?: (mimeType: string) => boolean;
  /** Clock, injectable for tests. Defaults to Date.now. */
  now?: () => number;
}

export interface SessionRecorderCallbacks {
  onStateChange?: (state: RecorderState) => void;
  onError?: (message: string) => void;
}

/** Mime types tried in order; the first supported one wins. */
export const RECORDER_MIME_TYPES = [
  "video/webm;codecs=vp9,opus",
  "video/webm;codecs=vp8,opus",
  "video/webm",
];

/**
 * Pick the first mime type the browser supports. Returns undefined
 * when no checker is supplied or nothing matches — the recorder
 * then uses its own default.
 */
export function pickMimeType(
  isTypeSupported?: (mimeType: string) => boolean,
): string | undefined {
  if (!isTypeSupported) return undefined;
  for (const mimeType of RECORDER_MIME_TYPES) {
    try {
      if (isTypeSupported(mimeType)) return mimeType;
    } catch {
      // A throwing checker is treated as "not supported".
    }
  }
  return undefined;
}

/**
 * File name for a recording or its log, UTC, no spaces:
 * trading-ai-session-<sessionId>-20261209-213000.webm
 */
export function recordingFileName(
  sessionId: string,
  startedAtMs: number,
  extension: "webm" | "txt",
): string {
  const d = new Date(startedAtMs);
  const pad = (n: number) => String(n).padStart(2, "0");
  const stamp = `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}-${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}`;
  const safeId = sessionId.replace(/[^A-Za-z0-9_-]/g, "_");
  return `trading-ai-session-${safeId}-${stamp}.${extension}`;
}

/**
 * Trigger a browser download of a blob. Returns false outside a
 * browser (no document/URL) instead of crashing — the node tests
 * assert exactly that.
 */
export function downloadBlob(blob: Blob, filename: string): boolean {
  try {
    if (
      typeof document === "undefined" ||
      typeof URL === "undefined" ||
      !URL.createObjectURL
    ) {
      return false;
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return true;
  } catch {
    return false;
  }
}

/**
 * Factories for the real browser APIs, adapted to the narrow
 * structural interfaces above — the same pattern as
 * browserVoiceDeps() in voice-chat.ts. Returns null outside a
 * browser or when recording is unavailable, so the component can
 * say so plainly instead of crashing.
 */
export function browserSessionRecorderDeps(): SessionRecorderDeps | null {
  if (
    typeof navigator === "undefined" ||
    !navigator.mediaDevices?.getUserMedia ||
    typeof MediaRecorder === "undefined"
  ) {
    return null;
  }
  return {
    getUserMedia: (constraints) =>
      navigator.mediaDevices.getUserMedia(constraints),
    createStream: (tracks) =>
      new MediaStream(tracks as unknown as MediaStreamTrack[]),
    createRecorder: (stream, options) => {
      const real = new MediaRecorder(
        stream as unknown as MediaStream,
        options,
      );
      // Adapt the real recorder to the narrow interface: its
      // ondataavailable carries a full BlobEvent, ours only needs
      // the data. The handlers are wired through accessors so
      // assigning adapted.ondataavailable sets real.ondataavailable.
      let dataHandler: MediaRecorderLike["ondataavailable"] = null;
      let stopHandler: MediaRecorderLike["onstop"] = null;
      const adapted: MediaRecorderLike = {
        get state() {
          return real.state;
        },
        ondataavailable: null,
        onstop: null,
        start: () => real.start(),
        stop: () => real.stop(),
      };
      Object.defineProperty(adapted, "ondataavailable", {
        configurable: true,
        enumerable: true,
        get: () => dataHandler,
        set: (handler: MediaRecorderLike["ondataavailable"]) => {
          dataHandler = handler;
          real.ondataavailable = handler
            ? (event) => handler({ data: event.data })
            : null;
        },
      });
      Object.defineProperty(adapted, "onstop", {
        configurable: true,
        enumerable: true,
        get: () => stopHandler,
        set: (handler: MediaRecorderLike["onstop"]) => {
          stopHandler = handler;
          real.onstop = handler ? () => handler() : null;
        },
      });
      return adapted;
    },
    isTypeSupported: (mimeType) => MediaRecorder.isTypeSupported(mimeType),
  };
}

/**
 * Owns one recording: the shared screen (video) plus the trader's
 * microphone (audio), combined into one MediaRecorder stream.
 *
 * State machine: idle -> recording -> stopped (blob available).
 *   - start() while recording is a no-op: it never creates a second
 *     recorder.
 *   - stop() while idle is a no-op.
 *   - start() after a stop begins a fresh recording and replaces
 *     the previous blob.
 *   - a denied microphone never fails the recording: it proceeds
 *     video-only and reports micDenied so the UI can say so.
 *   - the recorder stops only the microphone tracks it created;
 *     the screen-share tracks belong to the component.
 */
export class SessionRecorder {
  private readonly deps: SessionRecorderDeps;
  private readonly callbacks: SessionRecorderCallbacks;
  private recorder: MediaRecorderLike | null = null;
  private micStream: MediaStreamLike | null = null;
  private chunks: Blob[] = [];
  private finalized = false;

  private _state: RecorderState = "idle";
  private _micIncluded = false;
  private _micDenied = false;
  private _startedAtMs: number | null = null;
  private _stoppedAtMs: number | null = null;
  private _blob: Blob | null = null;
  private _mimeType: string | null = null;

  constructor(deps: SessionRecorderDeps, callbacks: SessionRecorderCallbacks = {}) {
    this.deps = deps;
    this.callbacks = callbacks;
  }

  get state(): RecorderState {
    return this._state;
  }

  get isRecording(): boolean {
    return this._state === "recording";
  }

  /** True when the microphone track made it into the recording. */
  get micIncluded(): boolean {
    return this._micIncluded;
  }

  /** True when the microphone was asked for and denied/unavailable. */
  get micDenied(): boolean {
    return this._micDenied;
  }

  get startedAtMs(): number | null {
    return this._startedAtMs;
  }

  get stoppedAtMs(): number | null {
    return this._stoppedAtMs;
  }

  /** The finished .webm once state is "stopped", else null. */
  get blob(): Blob | null {
    return this._blob;
  }

  get mimeType(): string | null {
    return this._mimeType;
  }

  private nowMs(): number {
    return this.deps.now ? this.deps.now() : Date.now();
  }

  private setState(next: RecorderState): void {
    if (this._state === next) return;
    this._state = next;
    this.callbacks.onStateChange?.(next);
  }

  /**
   * Start recording `screenStream` (the getDisplayMedia stream the
   * component already holds) plus the microphone. A denied mic
   * falls back to video-only; only a missing screen stream or a
   * recorder that cannot start at all reports an error.
   */
  async start(screenStream: MediaStreamLike): Promise<void> {
    if (this._state === "recording") return; // Never two recorders.
    const videoTracks = screenStream.getVideoTracks();
    if (videoTracks.length === 0) {
      this.callbacks.onError?.(
        "Nothing to record — the shared screen has no video track.",
      );
      return;
    }
    // Fresh run: drop any previous blob.
    this._blob = null;
    this._mimeType = null;
    this._micIncluded = false;
    this._micDenied = false;
    this.finalized = false;
    this.chunks = [];

    // Microphone: ask once. Denied (or unavailable) means video
    // only — the recording still goes ahead.
    let audioTracks: MediaStreamTrackLike[] = [];
    try {
      this.micStream = await this.deps.getUserMedia({ audio: true });
      audioTracks = this.micStream.getAudioTracks();
      this._micIncluded = audioTracks.length > 0;
      if (!this._micIncluded) this._micDenied = true;
    } catch {
      this.micStream = null;
      this._micIncluded = false;
      this._micDenied = true;
    }

    const combined = this.deps.createStream([...videoTracks, ...audioTracks]);
    const mimeType = pickMimeType(this.deps.isTypeSupported);
    let recorder: MediaRecorderLike;
    try {
      recorder = this.deps.createRecorder(
        combined,
        mimeType ? { mimeType } : undefined,
      );
    } catch (err) {
      this.stopMicTracks();
      this.callbacks.onError?.(
        err instanceof Error
          ? `Recording could not start: ${err.message}`
          : "Recording could not start.",
      );
      return;
    }
    this.recorder = recorder;
    this._mimeType = mimeType ?? null;
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) this.chunks.push(event.data);
    };
    recorder.onstop = () => this.finalize();
    try {
      recorder.start();
    } catch (err) {
      this.recorder = null;
      this.stopMicTracks();
      this.callbacks.onError?.(
        err instanceof Error
          ? `Recording could not start: ${err.message}`
          : "Recording could not start.",
      );
      return;
    }
    this._startedAtMs = this.nowMs();
    this._stoppedAtMs = null;
    this.setState("recording");
  }

  /**
   * Stop the recording. No-op when not recording. The .webm blob
   * is built in finalize(), which the recorder's onstop fires (in
   * the browser, asynchronously); if stop() itself throws, finalize
   * runs immediately instead so the blob is never lost silently.
   */
  stop(): void {
    if (this._state !== "recording" || !this.recorder) return;
    const recorder = this.recorder;
    try {
      recorder.stop();
    } catch {
      this.finalize();
    }
  }

  private finalize(): void {
    if (this.finalized || this._state !== "recording") return;
    this.finalized = true;
    this._stoppedAtMs = this.nowMs();
    this._blob = new Blob(this.chunks, {
      type: this._mimeType ?? "video/webm",
    });
    this.chunks = [];
    this.recorder = null;
    this.stopMicTracks();
    this.setState("stopped");
  }

  private stopMicTracks(): void {
    if (!this.micStream) return;
    try {
      this.micStream.getTracks().forEach((track) => track.stop());
    } catch {
      // Tracks already stopped — nothing to do.
    }
    this.micStream = null;
  }
}

// ----------------------------------------------------------------------
// Session log — plain text, one line per event, ISO timestamps
// ----------------------------------------------------------------------

export interface SessionLogInput {
  sessionId: string;
  instrument: string;
  timeframe: string;
  strategyName: string;
  /** ISO timestamp the recording started, or null when never recorded. */
  recordingStartedAt: string | null;
  /** ISO timestamp the recording stopped, or null when still recording / never recorded. */
  recordingStoppedAt: string | null;
  /**
   * Whether the microphone made it into the recording. Null when
   * nothing was recorded — then the header says "not recorded"
   * instead of implying the mic was denied.
   */
  micIncluded: boolean | null;
  instructions: InstructionLogEntryLike[];
  conversation: ConversationLine[];
}

interface LogEvent {
  atMs: number;
  at: string;
  line: string;
}

function parseAtMs(at: string): number {
  const ms = Date.parse(at);
  return Number.isFinite(ms) ? ms : Number.MAX_SAFE_INTEGER;
}

/**
 * Build the downloadable session log. Instructions (from the
 * backend's instruction_log — timestamped when issued) and the
 * hands-free conversation are merged into one time-ordered list, so
 * the trader can see what the AI said, what they said, and when.
 * The log covers the whole session, not just the recording window;
 * the header says so, and names the recording window explicitly.
 * The AI's synthetic voice is not in the .webm — the log records
 * what it SAID instead, and the header says that plainly.
 */
export function buildSessionLog(input: SessionLogInput): string {
  const header = [
    "Trading AI — session recording log",
    `Session: ${input.sessionId} · ${input.instrument} ${input.timeframe} · ${input.strategyName}`,
    `Recording started: ${input.recordingStartedAt ?? "not recorded"}`,
    `Recording stopped: ${input.recordingStoppedAt ?? "still recording / not recorded"}`,
    `Microphone: ${input.micIncluded === null ? "not recorded" : input.micIncluded ? "included" : "not included — video only (microphone denied or unavailable)"}`,
    "Note: the .webm does not capture the AI's synthetic voice. What the AI said is in this log instead.",
    "Note: instructions and conversation below cover the whole session, not just the recording window.",
    "---",
  ];

  const events: LogEvent[] = [];
  for (const entry of input.instructions) {
    const reasons =
      entry.reasons.length > 0 ? ` — ${entry.reasons.join("; ")}` : "";
    events.push({
      atMs: parseAtMs(entry.at),
      at: entry.at,
      line:
        `[${entry.at}] [AI ${entry.state}] ${entry.instruction} ` +
        `(rule: ${entry.rule}${reasons})`,
    });
  }
  for (const line of input.conversation) {
    events.push({
      atMs: parseAtMs(line.at),
      at: line.at,
      line: `[${line.at}] [${line.speaker === "you" ? "YOU" : "AI spoken"}] ${line.text}`,
    });
  }
  events.sort((a, b) => a.atMs - b.atMs);

  if (events.length === 0) {
    return [...header, "No AI instructions and no conversation in this session."].join("\n");
  }
  return [...header, ...events.map((e) => e.line)].join("\n");
}

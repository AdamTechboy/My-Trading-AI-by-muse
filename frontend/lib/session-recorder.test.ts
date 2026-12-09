// Unit tests for frontend/lib/session-recorder.ts (Feature 10).
//
// Runs under plain node — no test runner, no DOM, no microphone:
//   npm test        (node --test lib/session-recorder.test.ts)
// Node 22+ strips the erasable TypeScript in this file, so no build
// step is needed. The browser pieces (real MediaRecorder,
// getUserMedia, blob download) need Chrome/Edge and are NOT covered
// here; the real-browser recording check is recorded as open in
// the checklist.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  browserSessionRecorderDeps,
  buildSessionLog,
  downloadBlob,
  pickMimeType,
  recordingFileName,
  SessionRecorder,
  type ConversationLine,
  type InstructionLogEntryLike,
  type MediaRecorderLike,
  type MediaStreamLike,
  type MediaStreamTrackLike,
  type SessionRecorderDeps,
} from "./session-recorder.ts";

// ----------------------------------------------------------------------
// Fakes
// ----------------------------------------------------------------------

type FakeTrack = MediaStreamTrackLike & { stopped: boolean };

function fakeTrack(kind: string): FakeTrack {
  const track: FakeTrack = {
    kind,
    stopped: false,
    stop() {
      track.stopped = true;
    },
  };
  return track;
}

function fakeStream(
  tracks: FakeTrack[],
): MediaStreamLike & { tracks: FakeTrack[] } {
  const stream = {
    tracks: [...tracks],
    getTracks() {
      return [...stream.tracks];
    },
    getVideoTracks() {
      return stream.tracks.filter((t) => t.kind === "video");
    },
    getAudioTracks() {
      return stream.tracks.filter((t) => t.kind === "audio");
    },
    addTrack(track: FakeTrack) {
      stream.tracks.push(track);
    },
  };
  return stream;
}

/** Emits its chunks on stop(), then fires onstop — like a real recorder. */
class FakeRecorder implements MediaRecorderLike {
  state = "inactive";
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  readonly stream: MediaStreamLike;
  private readonly chunks: Blob[];
  constructor(stream: MediaStreamLike, chunks: Blob[]) {
    this.stream = stream;
    this.chunks = chunks;
  }
  start(): void {
    this.state = "recording";
  }
  stop(): void {
    this.state = "inactive";
    for (const chunk of this.chunks) {
      this.ondataavailable?.({ data: chunk });
    }
    this.onstop?.();
  }
}

class ThrowingRecorder implements MediaRecorderLike {
  state = "inactive";
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  start(): void {
    throw new Error("nope");
  }
  stop(): void {}
}

interface DepsHarness {
  deps: SessionRecorderDeps;
  createdRecorders: () => number;
  lastStream: () => MediaStreamLike | null;
  micStream: MediaStreamLike & { tracks: FakeTrack[] };
  screenStream: MediaStreamLike & { tracks: FakeTrack[] };
  setNow: (ms: number) => void;
}

function makeDeps(options?: {
  micDenied?: boolean;
  recorderThrowsOnStart?: boolean;
}): DepsHarness {
  let nowMs = 1_700_000_000_000;
  let created = 0;
  let lastStream: MediaStreamLike | null = null;
  const micStream = fakeStream([fakeTrack("audio")]);
  const screenStream = fakeStream([fakeTrack("video")]);
  const chunks = [new Blob(["chunk-one"]), new Blob(["chunk-two"])];
  const deps: SessionRecorderDeps = {
    getUserMedia: async () => {
      if (options?.micDenied) throw new Error("NotAllowedError");
      return micStream;
    },
    createStream: (tracks) => {
      const combined = fakeStream(tracks as FakeTrack[]);
      lastStream = combined;
      return combined;
    },
    createRecorder: (stream) => {
      created += 1;
      return options?.recorderThrowsOnStart
        ? new ThrowingRecorder()
        : new FakeRecorder(stream, chunks);
    },
    isTypeSupported: (mimeType) =>
      mimeType === "video/webm;codecs=vp9,opus",
    now: () => nowMs,
  };
  return {
    deps,
    createdRecorders: () => created,
    lastStream: () => lastStream,
    micStream,
    screenStream,
    setNow: (ms: number) => {
      nowMs = ms;
    },
  };
}

// ----------------------------------------------------------------------
// State machine
// ----------------------------------------------------------------------

/**
 * Read the recorder's blob through a declared return type. Asserting
 * on the getter directly would narrow the getter-only property for
 * the rest of the scope (TS keeps narrowing across calls for
 * getters), so the blob read below would type as never.
 */
function currentBlob(recorder: SessionRecorder): Blob | null {
  return recorder.blob;
}

test("start -> recording -> stop -> stopped with a .webm blob", async () => {
  const h = makeDeps();
  const recorder = new SessionRecorder(h.deps);
  assert.equal(recorder.state, "idle");
  // Read through a helper: asserting on the getter directly would
  // narrow the getter-only property to null for the rest of this
  // scope, and the blob read below would type as never.
  assert.ok(currentBlob(recorder) === null);

  await recorder.start(h.screenStream);
  assert.equal(recorder.state, "recording");
  assert.equal(recorder.micIncluded, true);
  assert.equal(recorder.micDenied, false);
  assert.equal(recorder.startedAtMs, 1_700_000_000_000);
  // Combined stream: the screen video track + the mic audio track.
  const combined = h.lastStream();
  assert.ok(combined);
  assert.equal(combined.getVideoTracks().length, 1);
  assert.equal(combined.getAudioTracks().length, 1);

  h.setNow(1_700_000_005_000);
  recorder.stop();
  assert.equal(recorder.state, "stopped");
  assert.equal(recorder.stoppedAtMs, 1_700_000_005_000);
  const blob = recorder.blob;
  assert.ok(blob instanceof Blob);
  assert.equal(blob.type, "video/webm;codecs=vp9,opus");
  assert.ok(blob.size > 0);
});

test("stop without start is a no-op", () => {
  const h = makeDeps();
  const recorder = new SessionRecorder(h.deps);
  recorder.stop();
  assert.equal(recorder.state, "idle");
  assert.equal(recorder.blob, null);
  assert.equal(h.createdRecorders(), 0);
});

test("starting twice while recording does not create two recorders", async () => {
  const h = makeDeps();
  const recorder = new SessionRecorder(h.deps);
  await recorder.start(h.screenStream);
  await recorder.start(h.screenStream);
  assert.equal(h.createdRecorders(), 1);
  assert.equal(recorder.state, "recording");
  recorder.stop();
  assert.equal(recorder.state, "stopped");
});

test("starting after a stop begins a fresh recording and replaces the blob", async () => {
  const h = makeDeps();
  const recorder = new SessionRecorder(h.deps);
  await recorder.start(h.screenStream);
  recorder.stop();
  const firstBlob = recorder.blob;
  assert.ok(firstBlob);

  await recorder.start(h.screenStream);
  assert.equal(recorder.state, "recording");
  assert.ok(currentBlob(recorder) === null); // Old blob dropped at start.
  recorder.stop();
  assert.equal(recorder.state, "stopped");
  assert.ok(recorder.blob);
  assert.notEqual(recorder.blob, firstBlob);
  assert.equal(h.createdRecorders(), 2);
});

test("microphone denied -> video-only recording, still succeeds", async () => {
  const h = makeDeps({ micDenied: true });
  const errors: string[] = [];
  const recorder = new SessionRecorder(h.deps, {
    onError: (message) => errors.push(message),
  });
  await recorder.start(h.screenStream);
  assert.equal(recorder.state, "recording");
  assert.equal(recorder.micIncluded, false);
  assert.equal(recorder.micDenied, true);
  assert.deepEqual(errors, []);
  const combined = h.lastStream();
  assert.ok(combined);
  assert.equal(combined.getVideoTracks().length, 1);
  assert.equal(combined.getAudioTracks().length, 0);
  recorder.stop();
  assert.equal(recorder.state, "stopped");
  assert.ok(recorder.blob);
  // The mic track was never created, so there is nothing to stop —
  // and the screen track is NOT ours to stop.
  assert.equal(h.screenStream.tracks[0]?.kind, "video");
});

test("microphone tracks are stopped on stop; screen tracks are left alone", async () => {
  const h = makeDeps();
  const recorder = new SessionRecorder(h.deps);
  await recorder.start(h.screenStream);
  recorder.stop();
  assert.equal(h.micStream.tracks[0]?.stopped, true);
  assert.equal(h.screenStream.tracks[0]?.stopped, false);
});

test("screen stream with no video track reports an error and stays idle", async () => {
  const h = makeDeps();
  const errors: string[] = [];
  const recorder = new SessionRecorder(h.deps, {
    onError: (message) => errors.push(message),
  });
  await recorder.start(fakeStream([]));
  assert.equal(recorder.state, "idle");
  assert.equal(h.createdRecorders(), 0);
  assert.equal(errors.length, 1);
});

test("recorder that throws on start reports an error and stays idle", async () => {
  const h = makeDeps({ recorderThrowsOnStart: true });
  const errors: string[] = [];
  const recorder = new SessionRecorder(h.deps, {
    onError: (message) => errors.push(message),
  });
  await recorder.start(h.screenStream);
  assert.equal(recorder.state, "idle");
  assert.equal(recorder.blob, null);
  assert.equal(errors.length, 1);
  // The mic was already asked for: its track must be stopped.
  assert.equal(h.micStream.tracks[0]?.stopped, true);
});

// ----------------------------------------------------------------------
// Mime type selection
// ----------------------------------------------------------------------

test("pickMimeType takes the first supported type", () => {
  assert.equal(
    pickMimeType((m) => m === "video/webm;codecs=vp8,opus"),
    "video/webm;codecs=vp8,opus",
  );
  assert.equal(pickMimeType(() => false), undefined);
  assert.equal(pickMimeType(undefined), undefined);
  assert.equal(
    pickMimeType(() => {
      throw new Error("boom");
    }),
    undefined,
  );
});

// ----------------------------------------------------------------------
// File name
// ----------------------------------------------------------------------

test("recordingFileName is UTC, has no spaces, and sanitizes the id", () => {
  const startedAtMs = Date.parse("2026-12-09T21:30:00.000Z");
  assert.equal(
    recordingFileName("abc123", startedAtMs, "webm"),
    "trading-ai-session-abc123-20261209-213000.webm",
  );
  assert.equal(
    recordingFileName("abc123", startedAtMs, "txt"),
    "trading-ai-session-abc123-20261209-213000.txt",
  );
  assert.equal(
    recordingFileName("weird/id here!", startedAtMs, "webm"),
    "trading-ai-session-weird_id_here_-20261209-213000.webm",
  );
});

// ----------------------------------------------------------------------
// Log builder
// ----------------------------------------------------------------------

const INSTRUCTIONS: InstructionLogEntryLike[] = [
  {
    at: "2026-12-09T21:00:00.000Z",
    state: "WAITING",
    instruction: "WAIT — no sweep yet, watching for displacement.",
    rule: "entry requires sweep + displacement + MSS",
    reasons: ["no liquidity sweep on M15"],
  },
  {
    at: "2026-12-09T21:02:00.000Z",
    state: "CONFIRMATION",
    instruction: "GET READY — sweep seen, waiting for the retrace into the FVG.",
    rule: "entry model: sweep, displacement + MSS, retrace",
    reasons: [],
  },
];

const CONVERSATION: ConversationLine[] = [
  {
    at: "2026-12-09T21:01:00.000Z",
    speaker: "you",
    text: "check now",
  },
  {
    at: "2026-12-09T21:01:01.000Z",
    speaker: "ai",
    text: "Checking now.",
  },
];

test("buildSessionLog merges instructions and conversation in time order", () => {
  const log = buildSessionLog({
    sessionId: "s1",
    instrument: "EUR/USD",
    timeframe: "15M",
    strategyName: "ICT scalping",
    recordingStartedAt: "2026-12-09T20:59:00.000Z",
    recordingStoppedAt: "2026-12-09T21:05:00.000Z",
    micIncluded: true,
    instructions: INSTRUCTIONS,
    conversation: CONVERSATION,
  });
  const lines = log.split("\n");
  // Header first.
  assert.ok(lines[0].startsWith("Trading AI — session recording log"));
  assert.ok(lines[1].includes("Session: s1 · EUR/USD 15M · ICT scalping"));
  assert.ok(lines[2].includes("Recording started: 2026-12-09T20:59:00.000Z"));
  assert.ok(lines[4].includes("Microphone: included"));
  assert.ok(lines[5].includes("does not capture the AI's synthetic voice"));
  // Events after the --- separator, in time order.
  const body = lines.slice(lines.indexOf("---") + 1);
  assert.equal(body.length, 4);
  assert.ok(body[0].startsWith("[2026-12-09T21:00:00.000Z] [AI WAITING]"));
  assert.ok(body[0].includes("WAIT — no sweep yet"));
  assert.ok(body[0].includes("rule: entry requires sweep + displacement + MSS"));
  assert.ok(body[0].includes("no liquidity sweep on M15"));
  assert.equal(body[1], '[2026-12-09T21:01:00.000Z] [YOU] check now');
  assert.equal(body[2], '[2026-12-09T21:01:01.000Z] [AI spoken] Checking now.');
  assert.ok(body[3].startsWith("[2026-12-09T21:02:00.000Z] [AI CONFIRMATION]"));
});

test("buildSessionLog says so when the mic was denied, and handles an empty session", () => {
  const log = buildSessionLog({
    sessionId: "s2",
    instrument: "GBP/USD",
    timeframe: "5M",
    strategyName: "SMC",
    recordingStartedAt: null,
    recordingStoppedAt: null,
    micIncluded: null,
    instructions: [],
    conversation: [],
  });
  assert.ok(log.includes("Microphone: not recorded"));
  assert.ok(log.includes("No AI instructions and no conversation in this session."));
});

test("buildSessionLog reports video-only when the mic was denied", () => {
  const log = buildSessionLog({
    sessionId: "s2",
    instrument: "GBP/USD",
    timeframe: "5M",
    strategyName: "SMC",
    recordingStartedAt: "2026-12-09T20:59:00.000Z",
    recordingStoppedAt: "2026-12-09T21:05:00.000Z",
    micIncluded: false,
    instructions: [],
    conversation: [],
  });
  assert.ok(log.includes("Microphone: not included — video only"));
});

test("buildSessionLog keeps every instruction even when timestamps are out of order in the input", () => {
  const log = buildSessionLog({
    sessionId: "s3",
    instrument: "EUR/USD",
    timeframe: "15M",
    strategyName: "ICT scalping",
    recordingStartedAt: "2026-12-09T20:59:00.000Z",
    recordingStoppedAt: null,
    micIncluded: true,
    instructions: [INSTRUCTIONS[1], INSTRUCTIONS[0]],
    conversation: [],
  });
  const body = log.split("\n").slice(log.split("\n").indexOf("---") + 1);
  assert.equal(body.length, 2);
  assert.ok(body[0].includes("21:00:00"));
  assert.ok(body[1].includes("21:02:00"));
});

// ----------------------------------------------------------------------
// Download helper
// ----------------------------------------------------------------------

test("downloadBlob returns false outside a browser", () => {
  assert.equal(
    downloadBlob(new Blob(["x"]), "trading-ai-session-s1-20261209-213000.webm"),
    false,
  );
});

test("browserSessionRecorderDeps returns null outside a browser", () => {
  assert.equal(browserSessionRecorderDeps(), null);
});

// Unit tests for frontend/lib/voice-chat.ts (Feature 9).
//
// Runs under plain node — no test runner, no DOM, no microphone:
//   npm test        (node --test lib/voice-chat.test.ts)
// Node 22+ strips the erasable TypeScript in this file, so no build
// step is needed. The browser pieces (real SpeechRecognition,
// speechSynthesis, AudioContext) need Chrome/Edge and are NOT
// covered here; the real-browser mic check is recorded as open in
// the checklist.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  alertToneForStatus,
  alertTonePattern,
  containsCheckNow,
  playAlertTone,
  splitReplyIntoSentences,
  VoiceChatController,
  type AudioContextLike,
  type GainNodeLike,
  type OscillatorLike,
  type SpeechRecognitionEventLike,
  type SpeechRecognitionLike,
  type SpeechRecognitionResultLike,
  type SpeechSynthesisLike,
  type SpeechSynthesisUtteranceLike,
} from "./voice-chat.ts";

// ----------------------------------------------------------------------
// Fakes
// ----------------------------------------------------------------------

class FakeRecognition implements SpeechRecognitionLike {
  continuous = false;
  interimResults = false;
  lang = "";
  starts = 0;
  stops = 0;
  aborts = 0;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null = null;
  onend: (() => void) | null = null;
  onerror:
    | ((event: { error: string; message?: string }) => void)
    | null = null;
  onstart: (() => void) | null = null;

  start(): void {
    this.starts += 1;
  }

  stop(): void {
    this.stops += 1;
  }

  abort(): void {
    this.aborts += 1;
  }

  emitResult(transcript: string, isFinal: boolean): void {
    // A real SpeechRecognitionResult is array-like over its
    // alternatives AND carries isFinal — mirror that shape.
    const alternatives = [{ transcript }];
    const result = alternatives as unknown as {
      isFinal: boolean;
      length: number;
      [index: number]: { transcript: string };
    };
    result.isFinal = isFinal;
    const event: SpeechRecognitionEventLike = {
      resultIndex: 0,
      results: [result as unknown as SpeechRecognitionResultLike],
    };
    this.onresult?.(event);
  }

  emitEnd(): void {
    this.onend?.();
  }

  emitError(error: string): void {
    this.onerror?.({ error });
  }
}

class FakeUtterance implements SpeechSynthesisUtteranceLike {
  text: string;
  lang = "";
  rate = 1;
  pitch = 1;
  onend: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(text: string) {
    this.text = text;
  }

  finish(): void {
    this.onend?.();
  }
}

class FakeSynthesis implements SpeechSynthesisLike {
  spoken: FakeUtterance[] = [];
  cancels = 0;

  get speaking(): boolean {
    return this.spoken.length > 0;
  }

  speak(utterance: SpeechSynthesisUtteranceLike): void {
    this.spoken.push(utterance as FakeUtterance);
  }

  cancel(): void {
    this.cancels += 1;
  }
}

class FakeOscillator implements OscillatorLike {
  frequency = { value: 0 };
  starts: number[] = [];
  stops: number[] = [];
  connectedTo: unknown[] = [];

  connect(destination: unknown): void {
    this.connectedTo.push(destination);
  }

  start(when?: number): void {
    this.starts.push(when ?? 0);
  }

  stop(when?: number): void {
    this.stops.push(when ?? 0);
  }
}

class FakeGain implements GainNodeLike {
  gain = {
    value: 0,
    setValueAtTime: (_value: number, _time: number): void => {},
    linearRampToValueAtTime: (_value: number, _time: number): void => {},
  };
  connectedTo: unknown[] = [];

  connect(destination: unknown): void {
    this.connectedTo.push(destination);
  }
}

class FakeAudioContext implements AudioContextLike {
  currentTime = 0;
  destination = {};
  state = "running";
  resumeCalls = 0;
  oscillators: FakeOscillator[] = [];
  gains: FakeGain[] = [];

  async resume(): Promise<void> {
    this.resumeCalls += 1;
  }

  createOscillator(): OscillatorLike {
    const osc = new FakeOscillator();
    this.oscillators.push(osc);
    return osc;
  }

  createGain(): GainNodeLike {
    const gain = new FakeGain();
    this.gains.push(gain);
    return gain;
  }
}

function makeController(overrides: {
  recognition?: FakeRecognition | null;
  synthesis?: FakeSynthesis | null;
} = {}): {
  controller: VoiceChatController;
  recognition: FakeRecognition;
  synthesis: FakeSynthesis;
  audioContext: FakeAudioContext;
  commands: string[];
  checkNows: string[];
  states: string[];
  interims: string[];
  errors: string[];
} {
  const recognition =
    overrides.recognition === undefined
      ? new FakeRecognition()
      : overrides.recognition;
  const synthesis =
    overrides.synthesis === undefined
      ? new FakeSynthesis()
      : overrides.synthesis;
  const audioContext = new FakeAudioContext();
  const commands: string[] = [];
  const checkNows: string[] = [];
  const states: string[] = [];
  const interims: string[] = [];
  const errors: string[] = [];
  const controller = new VoiceChatController(
    {
      recognition: () => recognition,
      synthesis,
      createUtterance: (text) => new FakeUtterance(text),
      createAudioContext: () => audioContext,
    },
    {
      onCommand: (text) => commands.push(text),
      onCheckNow: (text) => checkNows.push(text),
      onStateChange: (state) => states.push(state),
      onInterim: (text) => interims.push(text),
      onError: (message) => errors.push(message),
    },
  );
  return {
    controller,
    recognition: recognition as FakeRecognition,
    synthesis: synthesis as FakeSynthesis,
    audioContext,
    commands,
    checkNows,
    states,
    interims,
    errors,
  };
}

// ----------------------------------------------------------------------
// "check now" detection
// ----------------------------------------------------------------------

test('containsCheckNow: "check now" fires', () => {
  assert.equal(containsCheckNow("check now"), true);
  assert.equal(containsCheckNow("CHECK NOW"), true);
  assert.equal(containsCheckNow("Hey, can you check now please?"), true);
  assert.equal(containsCheckNow("  check   now  "), true);
});

test("containsCheckNow: near-misses do not fire", () => {
  assert.equal(containsCheckNow("checknow"), false);
  assert.equal(containsCheckNow("check the chart now"), false);
  assert.equal(containsCheckNow("now check the chart"), false);
  assert.equal(containsCheckNow("what are you seeing"), false);
  assert.equal(containsCheckNow(""), false);
});

test("onCheckNow receives the full transcript, for the session log", () => {
  const h = makeController();
  h.controller.start();
  h.recognition.emitResult("Hey, can you check now please?", true);
  assert.deepEqual(h.checkNows, ["Hey, can you check now please?"]);
});

// ----------------------------------------------------------------------
// Reply splitting — 1-4 short spoken sentences
// ----------------------------------------------------------------------

test("splitReplyIntoSentences: empty input gives []", () => {
  assert.deepEqual(splitReplyIntoSentences(""), []);
  assert.deepEqual(splitReplyIntoSentences("   "), []);
});

test("splitReplyIntoSentences: one sentence stays one", () => {
  assert.deepEqual(splitReplyIntoSentences("Watching EUR/USD."), [
    "Watching EUR/USD.",
  ]);
  assert.deepEqual(splitReplyIntoSentences("No setup yet"), ["No setup yet"]);
});

test("splitReplyIntoSentences: more than four sentences are capped at four", () => {
  const text =
    "One. Two. Three. Four. Five. Six.";
  assert.deepEqual(splitReplyIntoSentences(text), [
    "One.",
    "Two.",
    "Three.",
    "Four.",
  ]);
});

test("splitReplyIntoSentences: a long sentence splits at '; '", () => {
  const text =
    "No trade because: the sweep has not happened yet; displacement is missing; " +
    "the fair value gap is not confirmed; the risk-to-reward is below the plan minimum.";
  const out = splitReplyIntoSentences(text);
  assert.ok(out.length <= 4);
  assert.ok(out.every((s) => s.length <= 180));
  assert.ok(out[0].startsWith("No trade because:"));
});

test("splitReplyIntoSentences: terminators ! and ? count as sentence ends", () => {
  assert.deepEqual(splitReplyIntoSentences("Ready? Go! Wait."), [
    "Ready?",
    "Go!",
    "Wait.",
  ]);
});

// ----------------------------------------------------------------------
// Alert tones
// ----------------------------------------------------------------------

test("alertToneForStatus: only entry, exit and get-ready earn a tone", () => {
  assert.equal(alertToneForStatus("ENTER_BUY"), "entry");
  assert.equal(alertToneForStatus("ENTER_SELL"), "entry");
  assert.equal(alertToneForStatus("EXIT"), "exit");
  assert.equal(alertToneForStatus("GET_READY"), "get-ready");
  assert.equal(alertToneForStatus("WAIT"), null);
  assert.equal(alertToneForStatus("HOLD"), null);
  assert.equal(alertToneForStatus("MOVE_SL"), null);
  assert.equal(alertToneForStatus("TAKE_PARTIAL"), null);
  assert.equal(alertToneForStatus("STOP_TRADING"), null);
  assert.equal(alertToneForStatus("NO_SETUP"), null);
  assert.equal(alertToneForStatus(""), null);
  assert.equal(alertToneForStatus("nonsense"), null);
});

test("alertTonePattern: entry ascends, exit descends, get-ready repeats", () => {
  const entry = alertTonePattern("entry");
  assert.equal(entry.length, 3);
  assert.ok(entry[0].frequencyHz < entry[1].frequencyHz);
  assert.ok(entry[1].frequencyHz < entry[2].frequencyHz);

  const exit = alertTonePattern("exit");
  assert.equal(exit.length, 2);
  assert.ok(exit[0].frequencyHz > exit[1].frequencyHz);

  const ready = alertTonePattern("get-ready");
  assert.equal(ready.length, 2);
  assert.equal(ready[0].frequencyHz, ready[1].frequencyHz);

  for (const note of [...entry, ...exit, ...ready]) {
    assert.ok(note.durationMs > 0);
    assert.ok(note.gapAfterMs >= 0);
  }
});

test("playAlertTone: schedules one oscillator per note, returns true", () => {
  const ctx = new FakeAudioContext();
  assert.equal(playAlertTone("entry", () => ctx), true);
  assert.equal(ctx.oscillators.length, 3);
  assert.deepEqual(
    ctx.oscillators.map((o) => o.frequency.value),
    [660, 880, 1320],
  );
  assert.ok(ctx.oscillators.every((o) => o.starts.length === 1));
  assert.ok(ctx.oscillators.every((o) => o.stops.length === 1));
});

test("playAlertTone: no audio context means silence, not a crash", () => {
  assert.equal(playAlertTone("exit", () => null), false);
  assert.equal(
    playAlertTone("exit", () => {
      throw new Error("no audio");
    }),
    false,
  );
});

test("playAlertTone: a suspended context is resumed before scheduling", () => {
  const ctx = new FakeAudioContext();
  ctx.state = "suspended";
  assert.equal(playAlertTone("get-ready", () => ctx), true);
  assert.equal(ctx.resumeCalls, 1);
  assert.equal(ctx.oscillators.length, 2);
});

test("playAlertTone: a running context is not resumed", () => {
  const ctx = new FakeAudioContext();
  ctx.state = "running";
  assert.equal(playAlertTone("get-ready", () => ctx), true);
  assert.equal(ctx.resumeCalls, 0);
});

// ----------------------------------------------------------------------
// Controller: start / unsupported
// ----------------------------------------------------------------------

test("controller: start listens, stop goes idle", () => {
  const { controller, recognition, synthesis, states } = makeController();
  controller.start();
  assert.equal(recognition.starts, 1);
  assert.equal(controller.currentState, "listening");
  assert.deepEqual(states, ["listening"]);
  controller.stop();
  assert.equal(recognition.stops, 1);
  assert.equal(synthesis.cancels, 1);
  assert.equal(controller.currentState, "idle");
  assert.deepEqual(states, ["listening", "idle"]);
});

test("controller: no recognition means unsupported, never a crash", () => {
  const { controller, states } = makeController({ recognition: null });
  controller.start();
  assert.equal(controller.currentState, "unsupported");
  assert.deepEqual(states, ["unsupported"]);
});

test("controller: no synthesis means unsupported", () => {
  const { controller, states } = makeController({ synthesis: null });
  controller.start();
  assert.equal(controller.currentState, "unsupported");
  assert.deepEqual(states, ["unsupported"]);
});

test("controller: start twice starts recognition once", () => {
  const { controller, recognition } = makeController();
  controller.start();
  controller.start();
  assert.equal(recognition.starts, 1);
});

// ----------------------------------------------------------------------
// Controller: routing final transcripts
// ----------------------------------------------------------------------

test('controller: "check now" triggers an immediate analysis, not a command', () => {
  const { controller, recognition, commands, checkNows } = makeController();
  controller.start();
  recognition.emitResult("please check now", true);
  assert.equal(checkNows.length, 1);
  assert.deepEqual(commands, []);
});

test("controller: other final transcripts go to the command handler", () => {
  const { controller, recognition, commands, checkNows } = makeController();
  controller.start();
  recognition.emitResult("what are you seeing?", true);
  assert.deepEqual(commands, ["what are you seeing?"]);
  assert.deepEqual(checkNows, []);
});

test("controller: interim results are shown, never routed", () => {
  const { controller, recognition, commands, checkNows, interims } =
    makeController();
  controller.start();
  recognition.emitResult("what are you see", false);
  assert.deepEqual(interims, ["what are you see"]);
  assert.deepEqual(commands, []);
  assert.deepEqual(checkNows, []);
});

test("controller: empty final results are ignored", () => {
  const { controller, recognition, commands, checkNows } = makeController();
  controller.start();
  recognition.emitResult("   ", true);
  assert.deepEqual(commands, []);
  assert.deepEqual(checkNows, []);
});

// ----------------------------------------------------------------------
// Controller: self-speech suppression
// ----------------------------------------------------------------------

test("controller: speak stops recognition and restarts it when done", () => {
  const { controller, recognition, synthesis, states } = makeController();
  controller.start();
  assert.equal(recognition.starts, 1);
  controller.speak("Wait for the sweep.");
  // Speaking stops the recogniser so the mic never hears the app.
  assert.equal(recognition.stops, 1);
  assert.equal(controller.isSpeaking, true);
  assert.equal(controller.currentState, "speaking");
  assert.equal(synthesis.spoken.length, 1);
  assert.equal(synthesis.spoken[0].text, "Wait for the sweep.");
  // Finish the only utterance: listening resumes.
  synthesis.spoken[0].finish();
  assert.equal(controller.isSpeaking, false);
  assert.equal(controller.currentState, "listening");
  assert.equal(recognition.starts, 2);
  assert.deepEqual(states, ["listening", "speaking", "listening"]);
});

test("controller: results arriving while speaking are dropped", () => {
  const { controller, recognition, synthesis, commands, checkNows } =
    makeController();
  controller.start();
  controller.speak("Wait for the sweep.");
  // The app's own speech (or its echo) must never become a command.
  recognition.emitResult("what are you seeing", true);
  recognition.emitResult("check now", true);
  assert.deepEqual(commands, []);
  assert.deepEqual(checkNows, []);
  synthesis.spoken[0].finish();
  // After speaking, the same words route normally again.
  recognition.emitResult("check now", true);
  assert.equal(checkNows.length, 1);
});

test("controller: recognition ending while speaking does not restart it", () => {
  const { controller, recognition, synthesis } = makeController();
  controller.start();
  controller.speak("Wait.");
  const startsAfterSpeak = recognition.starts;
  recognition.emitEnd();
  assert.equal(recognition.starts, startsAfterSpeak);
  synthesis.spoken[0].finish();
  assert.equal(recognition.starts, startsAfterSpeak + 1);
});

test("controller: recognition ending while listening restarts it", () => {
  const { controller, recognition } = makeController();
  controller.start();
  assert.equal(recognition.starts, 1);
  // Chrome ends recognition after a silence; the controller re-arms.
  recognition.emitEnd();
  assert.equal(recognition.starts, 2);
});

test("controller: a newer speak cancels the older one", () => {
  const { controller, synthesis } = makeController();
  controller.start();
  controller.speak("First instruction.");
  controller.speak("Second instruction.");
  // The first utterance's onend is now stale and must not resume
  // listening early or speak anything else.
  synthesis.spoken[0].finish();
  assert.equal(synthesis.spoken.length, 2);
  assert.equal(synthesis.spoken[1].text, "Second instruction.");
  assert.equal(controller.isSpeaking, true);
  synthesis.spoken[1].finish();
  assert.equal(controller.isSpeaking, false);
});

test("controller: speak splits a long reply into at most four utterances", () => {
  const { controller, synthesis } = makeController();
  controller.start();
  controller.speak("One. Two. Three. Four. Five. Six.");
  // Utterances chain through onend: only the first is spoken at once.
  assert.equal(synthesis.spoken.length, 1);
  assert.equal(synthesis.spoken[0].text, "One.");
  synthesis.spoken[0].finish();
  assert.equal(synthesis.spoken.length, 2);
  assert.equal(synthesis.spoken[1].text, "Two.");
  synthesis.spoken[1].finish();
  assert.equal(synthesis.spoken.length, 3);
  assert.equal(synthesis.spoken[2].text, "Three.");
  synthesis.spoken[2].finish();
  assert.equal(synthesis.spoken.length, 4);
  assert.equal(synthesis.spoken[3].text, "Four.");
  // The fifth and sixth sentences are dropped, not queued.
  synthesis.spoken[3].finish();
  assert.equal(synthesis.spoken.length, 4);
  assert.equal(controller.isSpeaking, false);
});

test("controller: speak with no text does nothing", () => {
  const { controller, recognition, synthesis } = makeController();
  controller.start();
  controller.speak("   ");
  assert.equal(synthesis.spoken.length, 0);
  assert.equal(recognition.stops, 0);
  assert.equal(controller.isSpeaking, false);
});

test("controller: stop mid-speech cancels and goes idle", () => {
  const { controller, recognition, synthesis } = makeController();
  controller.start();
  controller.speak("Wait for the sweep.");
  controller.stop();
  assert.equal(synthesis.cancels, 1);
  assert.equal(recognition.stops, 1);
  assert.equal(controller.currentState, "idle");
  // The stale utterance ending afterwards must not restart anything.
  synthesis.spoken[0].finish();
  assert.equal(recognition.starts, 1);
  assert.equal(controller.currentState, "idle");
});

test("controller: microphone denied surfaces an error", () => {
  const { controller, recognition, errors } = makeController();
  controller.start();
  recognition.emitError("not-allowed");
  assert.equal(errors.length, 1);
  assert.match(errors[0], /Microphone access was denied/);
});

test("controller: routine no-speech errors are ignored", () => {
  const { controller, recognition, errors } = makeController();
  controller.start();
  recognition.emitError("no-speech");
  assert.deepEqual(errors, []);
});

test("controller: playAlert plays the tone for the status", () => {
  const { controller, audioContext } = makeController();
  assert.equal(controller.playAlert("exit"), true);
  assert.equal(audioContext.oscillators.length, 2);
  assert.deepEqual(
    audioContext.oscillators.map((o) => o.frequency.value),
    [880, 440],
  );
});

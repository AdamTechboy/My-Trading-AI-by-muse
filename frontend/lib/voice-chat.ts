// Hands-free voice chat (Feature 9).
//
// The pure logic lives here, separate from the VoiceTab / MonitoringTab
// components, so it can be unit-tested under node without a DOM, a
// microphone, or a browser:
//   - "check now" detection (case-insensitive, anywhere in a final
//     transcript) — it forces an immediate analysis, it is NOT sent to
//     the grounded command handler (which would answer "I didn't
//     understand that");
//   - splitting a reply into 1-4 short spoken sentences;
//   - which analysis status earns an alert tone, and the tone patterns;
//   - a small VoiceChatController that owns the browser speech
//     recognition + synthesis lifecycle and the self-speech guard.
//
// The browser work (SpeechRecognition / speechSynthesis / AudioContext)
// is behind injectable factories, so the node tests drive the
// controller with fakes. The DOM types for the Web Speech API are
// minimal structural interfaces declared below: lib.dom ships the
// result types but no SpeechRecognition constructor, and Chrome
// exposes it as webkitSpeechRecognition.
//
// Self-speech suppression — the app must never transcribe itself:
//   1. speak() stops the recogniser before the first utterance;
//   2. a `speaking` flag makes the result handler drop anything that
//      arrives while the app is speaking;
//   3. when the last utterance ends, the recogniser restarts (only if
//      hands-free is still on).
// Server audio (the Phase 5 hold-to-talk replies) is a second source
// of the app's own speech: while hands-free is on, the components
// disable the hold-to-talk / "speak this instruction" buttons, so the
// microphone only ever hears the trader.
//
// Safety: voice commands go through the existing grounded command
// handler (backend/voice_commands.py) via the existing
// POST /voice/sessions/{id}/commands endpoint. Voice never places,
// modifies or closes a trade — no such path exists, and this feature
// adds none.

export const HANDS_FREE_STORAGE_KEY = "trading_ai_hands_free";

/** Max spoken sentences per reply (brief: 1-4 short sentences). */
export const MAX_SPOKEN_SENTENCES = 4;

/** A spoken sentence longer than this is split at "; " / ", ". */
export const MAX_SPOKEN_SENTENCE_CHARS = 180;

/** Statuses that earn an alert tone (brief: entry, exit, get-ready). */
export type AlertToneKind = "entry" | "exit" | "get-ready";

export type VoiceChatState = "idle" | "listening" | "speaking" | "unsupported";

// ----------------------------------------------------------------------
// Minimal Web Speech API shapes (structural — fakes satisfy them too)
// ----------------------------------------------------------------------

export interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

/**
 * One recognition result: array-like over its alternatives (index 0
 * is the best guess) AND carries isFinal — exactly like the real
 * SpeechRecognitionResult in the browser.
 */
export interface SpeechRecognitionResultLike
  extends ArrayLike<SpeechRecognitionAlternativeLike> {
  isFinal: boolean;
}

export interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultLike>;
}

export interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onend: (() => void) | null;
  onerror:
    | ((event: { error: string; message?: string }) => void)
    | null;
  onstart: (() => void) | null;
}

export interface SpeechRecognitionConstructorLike {
  new (): SpeechRecognitionLike;
}

export interface SpeechSynthesisUtteranceLike {
  text: string;
  lang: string;
  rate: number;
  pitch: number;
  onend: (() => void) | null;
  onerror: (() => void) | null;
}

export interface SpeechSynthesisLike {
  speak: (utterance: SpeechSynthesisUtteranceLike) => void;
  cancel: () => void;
  readonly speaking: boolean;
}

export interface OscillatorLike {
  frequency: { value: number };
  connect: (destination: unknown) => void;
  start: (when?: number) => void;
  stop: (when?: number) => void;
}

export interface GainNodeLike {
  gain: {
    value: number;
    setValueAtTime: (value: number, time: number) => void;
    linearRampToValueAtTime: (value: number, time: number) => void;
  };
  connect: (destination: unknown) => void;
}

export interface AudioContextLike {
  readonly currentTime: number;
  readonly destination: unknown;
  /** "suspended" when created outside a user gesture — resume() wakes it. */
  readonly state?: string;
  resume?: () => Promise<void>;
  createOscillator: () => OscillatorLike;
  createGain: () => GainNodeLike;
}

// ----------------------------------------------------------------------
// Shared hands-free flag (one mode for the whole app — VoiceTab and
// MonitoringTab read and write the same key)
// ----------------------------------------------------------------------

export function readHandsFreeEnabled(): boolean {
  try {
    if (typeof window === "undefined" || !window.localStorage) return false;
    return window.localStorage.getItem(HANDS_FREE_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeHandsFreeEnabled(enabled: boolean): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    if (enabled) window.localStorage.setItem(HANDS_FREE_STORAGE_KEY, "1");
    else window.localStorage.removeItem(HANDS_FREE_STORAGE_KEY);
  } catch {
    // Private mode / blocked storage: hands-free still works for
    // this mount, it just is not remembered.
  }
}

/** True when this browser has the Web Speech API (Chrome/Edge only). */
export function isWebSpeechSupported(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructorLike;
    webkitSpeechRecognition?: SpeechRecognitionConstructorLike;
    speechSynthesis?: SpeechSynthesisLike;
  };
  return Boolean(
    (w.SpeechRecognition ?? w.webkitSpeechRecognition) && w.speechSynthesis,
  );
}

/** The SpeechRecognition constructor for this browser, or null. */
export function speechRecognitionConstructor(): SpeechRecognitionConstructorLike | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructorLike;
    webkitSpeechRecognition?: SpeechRecognitionConstructorLike;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/**
 * Factories for the real browser APIs, adapted to the narrow
 * structural interfaces above. The adaptation lives here (not in the
 * components) because the DOM types are wider than the interfaces:
 * a real SpeechSynthesisUtterance carries handlers the controller
 * never uses, and AudioNode.connect has overloads the fake
 * interfaces do not. Call only in the browser (effects / handlers).
 */
export function browserVoiceDeps(): VoiceChatDeps {
  const Ctor = speechRecognitionConstructor();
  const synthesis =
    typeof window !== "undefined" ? window.speechSynthesis ?? null : null;
  return {
    recognition: () => (Ctor ? new Ctor() : null),
    synthesis: synthesis
      ? {
          speak: (utterance) =>
            synthesis.speak(utterance as unknown as SpeechSynthesisUtterance),
          cancel: () => synthesis.cancel(),
          get speaking() {
            return synthesis.speaking;
          },
        }
      : null,
    createUtterance: (text) =>
      new SpeechSynthesisUtterance(text) as unknown as SpeechSynthesisUtteranceLike,
    createAudioContext: () => {
      try {
        const AC =
          window.AudioContext ??
          (
            window as unknown as {
              webkitAudioContext?: typeof AudioContext;
            }
          ).webkitAudioContext;
        if (!AC) return null;
        const ctx = new AC();
        return {
          get currentTime() {
            return ctx.currentTime;
          },
          destination: ctx.destination,
          get state() {
            return ctx.state;
          },
          resume: () => ctx.resume(),
          createOscillator: () =>
            ctx.createOscillator() as unknown as OscillatorLike,
          createGain: () => ctx.createGain() as unknown as GainNodeLike,
        };
      } catch {
        return null;
      }
    },
  };
}

// ----------------------------------------------------------------------
// "check now" — forces an immediate analysis
// ----------------------------------------------------------------------

/**
 * True when a final transcript contains the phrase "check now"
 * (case-insensitive, anywhere in the text). The phrase alone — not
 * "check" and "now" separately — so "check the chart now" does not
 * fire, and "checknow" does not fire either.
 */
export function containsCheckNow(transcript: string): boolean {
  const text = transcript.toLowerCase().replace(/\s+/g, " ").trim();
  return text.includes("check now");
}

// ----------------------------------------------------------------------
// Reply splitting — 1-4 short spoken sentences
// ----------------------------------------------------------------------

/**
 * Split a reply into at most `maxSentences` short spoken sentences.
 * Splits on sentence terminators first; a sentence still longer than
 * MAX_SPOKEN_SENTENCE_CHARS is split at "; " (then ", ") so a long
 * grounded reply ("No trade because: ...; ...") stays speakable.
 * Empty input gives [].
 */
export function splitReplyIntoSentences(
  text: string,
  maxSentences: number = MAX_SPOKEN_SENTENCES,
): string[] {
  if (!text || !text.trim()) return [];
  const sentences: string[] = [];
  // Sentence terminators: . ! ? (runs of them count as one).
  const parts = text
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
  for (const part of parts) {
    if (part.length <= MAX_SPOKEN_SENTENCE_CHARS) {
      sentences.push(part);
      continue;
    }
    // Over-long sentence: split at "; " first, then ", ".
    const chunks: string[] = [];
    for (const piece of part.split(/;\s+/)) {
      if (piece.length <= MAX_SPOKEN_SENTENCE_CHARS) {
        chunks.push(piece);
        continue;
      }
      for (const sub of piece.split(/,\s+/)) {
        chunks.push(sub.trim());
      }
    }
    for (const chunk of chunks) {
      if (chunk.length > 0) sentences.push(chunk);
    }
  }
  return sentences.slice(0, Math.max(0, maxSentences));
}

// ----------------------------------------------------------------------
// Alert tones — entry, exit, get-ready
// ----------------------------------------------------------------------

/**
 * Which alert tone (if any) an analysis status earns. Only the three
 * brief events get a tone; every other status is silent.
 */
export function alertToneForStatus(status: string): AlertToneKind | null {
  switch (status) {
    case "ENTER_BUY":
    case "ENTER_SELL":
      return "entry";
    case "EXIT":
      return "exit";
    case "GET_READY":
      return "get-ready";
    default:
      return null;
  }
}

export interface ToneNote {
  frequencyHz: number;
  durationMs: number;
  /** Silence after this note before the next one starts. */
  gapAfterMs: number;
}

/** Distinct WebAudio patterns per event — no audio files needed. */
export function alertTonePattern(kind: AlertToneKind): ToneNote[] {
  switch (kind) {
    case "get-ready":
      // Two short beeps, same pitch: "pay attention".
      return [
        { frequencyHz: 880, durationMs: 120, gapAfterMs: 120 },
        { frequencyHz: 880, durationMs: 120, gapAfterMs: 0 },
      ];
    case "entry":
      // Three ascending beeps: "act now".
      return [
        { frequencyHz: 660, durationMs: 150, gapAfterMs: 100 },
        { frequencyHz: 880, durationMs: 150, gapAfterMs: 100 },
        { frequencyHz: 1320, durationMs: 200, gapAfterMs: 0 },
      ];
    case "exit":
      // Two descending beeps: "get out".
      return [
        { frequencyHz: 880, durationMs: 200, gapAfterMs: 120 },
        { frequencyHz: 440, durationMs: 250, gapAfterMs: 0 },
      ];
  }
}

/**
 * Play an alert tone through a fresh AudioContext. Returns false
 * when no context could be created (then the caller stays silent
 * instead of crashing). The context is created lazily here — inside
 * a user gesture or a live run — never at import time.
 */
export function playAlertTone(
  kind: AlertToneKind,
  createAudioContext: () => AudioContextLike | null,
): boolean {
  let ctx: AudioContextLike | null = null;
  try {
    ctx = createAudioContext();
  } catch {
    return false;
  }
  if (!ctx) return false;
  try {
    // A context created outside a user gesture starts suspended and
    // its scheduled notes would never sound: wake it first. The
    // notes are scheduled ahead of the frozen currentTime, so they
    // still play once it resumes.
    if (ctx.state === "suspended") {
      void ctx.resume?.().catch(() => {});
    }
    const notes = alertTonePattern(kind);
    let at = ctx.currentTime + 0.02;
    for (const note of notes) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = note.frequencyHz;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.linearRampToValueAtTime(0.25, at + 0.01);
      gain.gain.linearRampToValueAtTime(
        0.0001,
        at + note.durationMs / 1000,
      );
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(at);
      osc.stop(at + note.durationMs / 1000 + 0.05);
      at += (note.durationMs + note.gapAfterMs) / 1000;
    }
    return true;
  } catch {
    return false;
  }
}

// ----------------------------------------------------------------------
// Controller
// ----------------------------------------------------------------------

export interface VoiceChatCallbacks {
  /** A final transcript that is a command (not "check now"). */
  onCommand: (text: string) => void;
  /**
   * A final transcript contained "check now". Receives the full
   * transcript — the Monitoring tab logs it in the session log
   * (Feature 10), so "check the chart now please" is recorded as
   * said, not reduced to the bare phrase.
   */
  onCheckNow: (text: string) => void;
  /** Listening / speaking / idle / unsupported. */
  onStateChange?: (state: VoiceChatState) => void;
  /** Interim (not yet final) transcript, for display. */
  onInterim?: (text: string) => void;
  /** Microphone denied, or the speech service errored. */
  onError?: (message: string) => void;
}

export interface VoiceChatDeps {
  recognition: () => SpeechRecognitionLike | null;
  synthesis: SpeechSynthesisLike | null;
  createUtterance: (text: string) => SpeechSynthesisUtteranceLike;
  createAudioContext: () => AudioContextLike | null;
}

/**
 * Owns one hands-free run: continuous browser speech recognition
 * with interim results, browser speech synthesis for replies, and
 * the self-speech guard. The component drives it: start() when
 * hands-free is enabled, stop() when it is disabled or the tab
 * unmounts, speak() for replies and instruction changes.
 *
 * Recognition restarts itself after it ends (Chrome stops listening
 * after a silence) — but never while the app is speaking.
 */
export class VoiceChatController {
  private readonly deps: VoiceChatDeps;
  private readonly callbacks: VoiceChatCallbacks;
  private recognition: SpeechRecognitionLike | null = null;
  private recognitionActive = false;
  private started = false;
  private speaking = false;
  private speakRunId = 0;
  private state: VoiceChatState = "idle";

  constructor(deps: VoiceChatDeps, callbacks: VoiceChatCallbacks) {
    this.deps = deps;
    this.callbacks = callbacks;
  }

  get currentState(): VoiceChatState {
    return this.state;
  }

  get isSpeaking(): boolean {
    return this.speaking;
  }

  get isStarted(): boolean {
    return this.started;
  }

  private setState(next: VoiceChatState): void {
    if (this.state === next) return;
    this.state = next;
    this.callbacks.onStateChange?.(next);
  }

  /** Start listening. Unsupported browsers report "unsupported". */
  start(): void {
    if (this.started) return;
    const recognition = this.deps.recognition();
    if (!recognition || !this.deps.synthesis) {
      this.setState("unsupported");
      return;
    }
    this.started = true;
    this.recognition = recognition;
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = "en-US";
    recognition.onresult = (event) => this.handleResult(event);
    recognition.onend = () => {
      this.recognitionActive = false;
      // Chrome ends recognition after a silence: restart while
      // hands-free is still on — but never while speaking.
      if (this.started && !this.speaking) this.startRecognition();
    };
    recognition.onerror = (event) => {      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        this.callbacks.onError?.(
          "Microphone access was denied. Allow the microphone in " +
            "the browser, or turn hands-free voice off.",
        );
      } else if (event.error === "network") {
        this.callbacks.onError?.(
          "The browser speech service is unreachable (it needs " +
            "network). Hands-free voice is paused — try again.",
        );
      }
      // "no-speech" / "aborted" are routine in continuous mode and
      // are ignored; onend restarts listening.
    };
    this.startRecognition();
    this.setState("listening");
  }

  /** Stop listening and cancel any speech. Safe to call twice. */
  stop(): void {
    if (!this.started && !this.recognition) return;
    this.started = false;
    this.speaking = false;
    this.speakRunId += 1;
    if (this.recognition) {
      try {
        this.recognition.onresult = null;
        this.recognition.onend = null;
        this.recognition.onerror = null;
        if (this.recognitionActive) this.recognition.stop();
      } catch {
        // Already stopped — nothing to do.
      }
      this.recognition = null;
      this.recognitionActive = false;
    }
    try {
      this.deps.synthesis?.cancel();
    } catch {
      // Nothing speaking — nothing to do.
    }
    this.setState("idle");
  }

  private startRecognition(): void {
    if (!this.recognition || this.recognitionActive || !this.started) return;
    try {
      this.recognition.start();
      this.recognitionActive = true;
    } catch {
      // Already started (a race with onend): onend will restart it.
      this.recognitionActive = true;
    }
  }

  private stopRecognition(): void {
    if (!this.recognition || !this.recognitionActive) return;
    try {
      this.recognition.stop();
    } catch {
      // Already stopped.
    }
    this.recognitionActive = false;
  }

  /**
   * Speak a reply (or an instruction) in at most 4 short sentences.
   * Stops the recogniser first — the app never transcribes itself —
   * and restarts it when the last sentence ends. A newer speak()
   * cancels the older one: the newest instruction wins.
   */
  speak(text: string): void {
    const sentences = splitReplyIntoSentences(text);
    if (sentences.length === 0) return;
    const runId = ++this.speakRunId;
    this.speaking = true;
    this.setState("speaking");
    this.stopRecognition();
    const queue = [...sentences];
    const speakNext = (): void => {
      if (runId !== this.speakRunId || !this.started) return;
      const sentence = queue.shift();
      if (!sentence) {
        // Last sentence done: resume listening.
        this.speaking = false;
        this.setState("listening");
        this.startRecognition();
        return;
      }
      let utterance: SpeechSynthesisUtteranceLike;
      try {
        utterance = this.deps.createUtterance(sentence);
      } catch {
        this.speaking = false;
        this.setState("listening");
        this.startRecognition();
        return;
      }
      utterance.lang = "en-US";
      utterance.rate = 1;
      utterance.pitch = 1;
      utterance.onend = speakNext;
      utterance.onerror = speakNext;
      try {
        this.deps.synthesis?.speak(utterance);
      } catch {
        speakNext();
      }
    };
    speakNext();
  }

  /** Play an alert tone (entry / exit / get-ready). Silent when audio is unavailable. */
  playAlert(kind: AlertToneKind): boolean {
    return playAlertTone(kind, this.deps.createAudioContext);
  }

  /**
   * Route one recognition result. Interim results are reported for
   * display only. Final results are routed — "check now" forces an
   * immediate analysis, everything else goes to the command handler.
   * Anything arriving while the app is speaking is the app's own
   * speech and is dropped.
   */
  handleResult(event: SpeechRecognitionEventLike): void {
    if (this.speaking) return;
    let interim = "";
    let finalText = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const result = event.results[i];
      if (!result || result.length === 0) continue;
      const transcript = result[0]?.transcript ?? "";
      if (!transcript) continue;
      if (result.isFinal) finalText += transcript;
      else interim += transcript;
    }
    if (interim.trim()) this.callbacks.onInterim?.(interim.trim());
    const text = finalText.trim();
    if (!text) return;
    if (containsCheckNow(text)) {
      this.callbacks.onCheckNow(text);
      return;
    }
    this.callbacks.onCommand(text);
  }
}

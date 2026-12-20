"use client";

import { formatPrice } from "../lib/price-format";

import { useCallback, useEffect, useRef, useState } from "react";
import { SessionHeaderPanel, StartSessionPanel } from "./monitoring/panels";
import { CapturePanel, RecordTickPanel } from "./monitoring/capture-panels";
import { StatusBadge, StatusBanner, StickyStatusBar } from "./StatusBanner";
import { DataFirstPanel } from "./DataFirstPanel";
import SetupChart from "./SetupChart";
import {
  closeTrade,
  confirmMonitoringEntry,
  createMonitoringSession,
  declineMonitoringEntry,
  getActiveStrategy,
  getMonitoringSession,
  getNewsEvents,
  getSafetyStatus,
  listAnalyses,
  listJournal,
  listMonitoringSessions,
  listStrategies,
  listTradePlans,
  monitoringTick,
  resetMonitoringSession,
  sessionEventsUrl,
  stopMonitoringSession,
  submitSessionFrame,
  tookTrade,
  type AnalysisRecord,
  type AnalysisResult,
  type AnalysisTimeframeBias,
  type JournalEntry,
  type MonitoringSession,
  type NewsEventsResponse,
  type TradePlan,
  type TradingPlan,
} from "../lib/api";
import {
  framesWithFiles,
  orderFrames,
  otherTimeframes,
  snapshotAgeSeconds,
  type TimeframeSnapshot,
} from "../lib/multi-timeframe";
import { analysisCandles } from "../lib/analysis-candles";
import {
  eventTypeLabel,
  frameIdempotencyKey,
  mergeEvents,
  nextTransport,
  parseSseData,
  workerStatusLabel,
  POLLING_FALLBACK_MS,
  type LiveTransport,
  type SessionEvent,
} from "../lib/session-events";
import {
  killSwitchBanner,
  killSwitchToggleLabel,
  type SafetyStatus,
} from "../lib/safety";
import {
  formatLagosTime,
  isNewsUnavailable,
  newsStatusLabel,
} from "../lib/news-calendar";
import {
  canvasToJpegFile,
  displayStatusForState,
  drawVideoFrame,
  hasChanged,
  ScreenMonitor,
} from "../lib/screen-monitor";
import {
  browserSessionRecorderDeps,
  buildSessionLog,
  downloadBlob,
  recordingFileName,
  SessionRecorder,
  type ConversationLine,
} from "../lib/session-recorder";
import {
  alertToneForStatus,
  browserVoiceDeps,
  isWebSpeechSupported,
  readHandsFreeEnabled,
  VoiceChatController,
  writeHandsFreeEnabled,
  type VoiceChatState,
} from "../lib/voice-chat";

const inputStyle: React.CSSProperties = {
  width: "100%",
  padding: "8px",
  boxSizing: "border-box",
  fontSize: 15,
};

const labelStyle: React.CSSProperties = {
  display: "block",
  marginBottom: 12,
  fontSize: 14,
};

const buttonStyle: React.CSSProperties = {
  padding: "8px 14px",
  fontSize: 14,
  cursor: "pointer",
};


export default function MonitoringTab() {
  const [sessions, setSessions] = useState<MonitoringSession[]>([]);
  const [selected, setSelected] = useState<MonitoringSession | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // News-calendar guard (Step 3): upcoming events panel state.
  const [news, setNews] = useState<NewsEventsResponse | null>(null);
  const [newsError, setNewsError] = useState<string | null>(null);
  // AI spend counter (Step 4): today's estimated cost + daily cap.
  // Kill switch (Step 6): backend is source of truth.
  const [safety, setSafety] = useState<SafetyStatus | null>(null);
  const [safetyError, setSafetyError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);

  // Start-session form.
  const [strategies, setStrategies] = useState<TradingPlan[]>([]);
  const [tradePlans, setTradePlans] = useState<TradePlan[]>([]);
  // The active plan, shown read-only in the form. New sessions
  // ALWAYS use the active plan (Feature 5): the backend resolves
  // it at creation time from `strategy_id: null`, so switching the
  // active plan on Plans takes effect for the next
  // session without reloading this page. There used to be a plan
  // picker here — it let a non-active plan's rules drive a
  // session, which the brief forbids.
  const [activePlan, setActivePlan] = useState<TradingPlan | null>(null);
  const [tradePlanId, setTradePlanId] = useState("");
  const [instrument, setInstrument] = useState("EUR/USD");
  const [timeframe, setTimeframe] = useState("15M");
  const [feedMode, setFeedMode] = useState<"simulated" | "live">("simulated");
  const [simulationPrices, setSimulationPrices] = useState("");
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Tick form.
  const [tickPrice, setTickPrice] = useState("");
  const [tickDirection, setTickDirection] = useState<
    "BUY" | "SELL" | "NONE" | ""
  >("");
  const [tickEntry, setTickEntry] = useState("");
  const [tickStopLoss, setTickStopLoss] = useState("");
  const [tickTakeProfit, setTickTakeProfit] = useState("");
  const [tickHtfBias, setTickHtfBias] = useState<
    "bullish" | "bearish" | "neutral" | "conflicting" | ""
  >("");
  const [tickInvalidation, setTickInvalidation] = useState("");
  const [tickAnalysisId, setTickAnalysisId] = useState("");
  const [tickConditions, setTickConditions] = useState<
    Record<string, boolean>
  >({});
  const [analyses, setAnalyses] = useState<AnalysisRecord[]>([]);
  const [entryConditions, setEntryConditions] = useState<string[]>([]);
  const [ticking, setTicking] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);

  // Live screen monitoring (Feature 1).
  //
  // The user shares a chart window with getDisplayMedia. A 1-second
  // interval samples the video, fingerprints the frame, and asks the
  // ScreenMonitor (frontend/lib/screen-monitor.ts) whether a frame
  // may be submitted. On "call" the frame goes to the ONE idempotent
  // POST /monitoring/sessions/{id}/frame (Phase R3), which analyses
  // and advances the session atomically server-side. The session
  // itself is advanced by the server worker tab-closed; this timer
  // only paces optional frame capture, it does not drive ticks.
  // A failed AI call never stops the loop; the next eligible frame
  // retries. Ending the share (button or browser UI) stops the loop
  // and makes no further API calls; the session itself is left alone.
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const monitorRef = useRef<ScreenMonitor | null>(null);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const inFlightRef = useRef(false);
  const prevFingerprintRef = useRef<number[] | null>(null);
  const selectedRef = useRef<MonitoringSession | null>(null);
  const [liveActive, setLiveActive] = useState(false);
  // Phase R3: server worker viewer state (SSE primary, polling
  // fallback). The browser no longer drives monitoring ticks; it
  // renders server state and optionally submits captured frames.
  const [sessionEvents, setSessionEvents] = useState<SessionEvent[]>([]);
  const [liveTransport, setLiveTransport] =
    useState<LiveTransport>("connecting");
  const frameCounterRef = useRef(0);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [liveNote, setLiveNote] = useState<string | null>(null);
  const [liveAiCalls, setLiveAiCalls] = useState(0);
  const [liveCountdownS, setLiveCountdownS] = useState<number | null>(null);
  const [liveConfidence, setLiveConfidence] = useState<string | null>(null);
  const [liveRr, setLiveRr] = useState<number | null>(null);
  // Feature 3: the structured answer's status + spoken instruction
  // from the latest analysis call.
  const [liveStatus, setLiveStatus] = useState<string | null>(null);
  const [liveSpoken, setLiveSpoken] = useState<string | null>(null);
  // Feature 11: the guard reasons behind the latest status — shown
  // when the AI says STOP TRADING, so the trader sees WHY (daily
  // limit reached, with the numbers) instead of a bare label.
  const [liveReasons, setLiveReasons] = useState<string[] | null>(null);
  // Feature 8 follow-up: the measured structure the latest analysis
  // call carried (MT5 candles), or null when the call was
  // screenshots-only.
  const [liveStructure, setLiveStructure] = useState<
    NonNullable<AnalysisResult["structure"]> | null
  >(null);
  // Phase R4: data-first facts/conflicts/banner for the latest
  // frame analysis.
  const [liveDataFirst, setLiveDataFirst] = useState<
    AnalysisResult["data_first"] | null
  >(null);
  // Phase R6: validated levels + news from the latest frame, for
  // the overlay chart before session levels exist.
  const [liveChartLevels, setLiveChartLevels] = useState<
    AnalysisResult["levels"]
  >(null);
  const [liveChartNews, setLiveChartNews] = useState<
    AnalysisResult["news"]
  >(null);

  // Trade management after entry (Feature 11).
  //
  // "I took this trade" records that the trader took the AI's entry
  // in their broker — the app never places trades. The journal entry
  // comes from the session's validated levels. "I closed it" asks
  // for the exit price; the backend computes the outcome in R.
  // takenEntry is the session's still-open journal entry, if any.
  const [takenEntry, setTakenEntry] = useState<JournalEntry | null>(null);
  const [exitPrice, setExitPrice] = useState("");
  const [showCloseForm, setShowCloseForm] = useState(false);
  const [closeResult, setCloseResult] = useState<string | null>(null);

  // Hands-free voice (Feature 9): browser speech recognition +
  // synthesis, driven by the same localStorage flag as the Voice
  // tab. While a share is live it listens for "check now" and speaks
  // every new instruction (with an alert tone for entry / exit /
  // get-ready). It only listens while sharing — the microphone is
  // never on for a tab that is not watching a chart.
  const [handsFree, setHandsFree] = useState(false);
  const [handsFreeSupported, setHandsFreeSupported] = useState(false);
  const [voiceState, setVoiceState] = useState<VoiceChatState>("idle");
  const [handsFreeError, setHandsFreeError] = useState<string | null>(null);
  const voiceChatRef = useRef<VoiceChatController | null>(null);
  const handsFreeRef = useRef(false);
  const lastSpokenRef = useRef<string | null>(null);

  // Session recording (Feature 10).
  //
  // The Record button records the shared screen + microphone to a
  // .webm via SessionRecorder (frontend/lib/session-recorder.ts),
  // plus a downloadable text log: every AI instruction from the
  // session's backend instruction_log (timestamped when issued) and
  // the hands-free conversation below. The log covers the whole
  // session, not just the recording window — the header says so.
  // The .webm does NOT capture the AI's synthetic voice (browser
  // speech synthesis is not routable into a MediaRecorder stream);
  // what the AI said is in the text log instead. Files are made in
  // the browser and are never uploaded anywhere.
  const recorderRef = useRef<SessionRecorder | null>(null);
  const conversationRef = useRef<ConversationLine[]>([]);
  const [recordingState, setRecordingState] = useState<
    "idle" | "recording" | "stopped"
  >("idle");
  const [recordingMicDenied, setRecordingMicDenied] = useState(false);
  const [recordingBlob, setRecordingBlob] = useState<Blob | null>(null);
  const [recordingStartedAtMs, setRecordingStartedAtMs] = useState<
    number | null
  >(null);
  const [recordingError, setRecordingError] = useState<string | null>(null);
  const [recordingElapsedS, setRecordingElapsedS] = useState(0);
  const [conversationCount, setConversationCount] = useState(0);

  // One line of the hands-free conversation, for the session log.
  // "you" = a final transcript the trader said; "ai" = a sentence
  // the app spoke aloud. Called from the voice callbacks and from
  // the live loop when a new instruction is spoken.
  const pushConversation = useCallback(
    (speaker: "you" | "ai", text: string) => {
      conversationRef.current.push({
        at: new Date().toISOString(),
        speaker,
        text,
      });
      setConversationCount(conversationRef.current.length);
    },
    []
  );

  useEffect(() => {
    setHandsFreeSupported(isWebSpeechSupported());
    setHandsFree(readHandsFreeEnabled());
  }, []);

  useEffect(() => {
    handsFreeRef.current = handsFree;
  }, [handsFree]);

  const toggleHandsFree = (enabled: boolean) => {
    writeHandsFreeEnabled(enabled);
    setHandsFree(enabled);
    setHandsFreeError(null);
  };

  // Multi-timeframe top-down analysis (Feature 2).
  //
  // The active plan lists timeframes in order (highest first). The
  // trader picks which one the shared screen shows; for each other
  // timeframe they tap "Capture" to store a snapshot (JPEG from the
  // shared video) with a timestamp. When the monitor fires an AI
  // call, the live frame plus all snapshots go in ONE call, labelled
  // with timeframe and age, and the backend reads them top-down
  // (highest first, HTF wins conflicts). Snapshots live in frontend
  // state for the session only — they are never persisted; the
  // backend's analysis log records the frames and ages sent.
  const [liveTimeframe, setLiveTimeframe] = useState("");
  const [snapshots, setSnapshots] = useState<TimeframeSnapshot[]>([]);
  const [liveBias, setLiveBias] = useState<AnalysisTimeframeBias[] | null>(
    null
  );
  const snapshotsRef = useRef<TimeframeSnapshot[]>([]);
  const liveTimeframeRef = useRef("");
  const strategiesRef = useRef<TradingPlan[]>([]);

  // The plan's timeframes for the selected session, in order
  // (highest first). Falls back to the session's own timeframe.
  const planTimeframes = useCallback((): string[] => {
    const session = selectedRef.current;
    if (!session) return [];
    const plan = strategiesRef.current.find(
      (p) => p.id === session.strategy_id
    );
    return plan && plan.timeframes.length > 0
      ? plan.timeframes
      : [session.timeframe];
  }, []);

  // Upcoming events (Step 3): fetch for the selected session's
  // instrument, else the start-form instrument. Backend caches
  // the calendar for an hour; this is a read, never a trade call.
  const newsInstrument = selected?.instrument ?? instrument;
  useEffect(() => {
    let cancelled = false;
    getNewsEvents(newsInstrument)
      .then((body) => {
        if (!cancelled) {
          setNews(body);
          setNewsError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setNews(null);
          setNewsError(
            err instanceof Error ? err.message : "News events failed to load."
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [newsInstrument]);


  const refreshSafety = useCallback(() => {
    getSafetyStatus()
      .then((body) => {
        setSafety(body);
        setSafetyError(null);
      })
      .catch((err) => {
        setSafetyError(
          err instanceof Error ? err.message : "Safety status failed."
        );
      });
  }, []);
  useEffect(() => {
    refreshSafety();
  }, [refreshSafety]);


  // The interval reads the session through a ref so it never works
  // on a stale closure after the trader picks another session.
  useEffect(() => {
    selectedRef.current = selected;
  }, [selected]);

  // The interval also reads the snapshots, live timeframe and plans
  // through refs for the same reason.
  useEffect(() => {
    snapshotsRef.current = snapshots;
  }, [snapshots]);
  useEffect(() => {
    liveTimeframeRef.current = liveTimeframe;
  }, [liveTimeframe]);
  useEffect(() => {
    strategiesRef.current = strategies;
  }, [strategies]);

  // A new session gets a fresh top-down setup: the live timeframe
  // defaults to the session's timeframe, snapshots are cleared.
  useEffect(() => {
    if (!selected) return;
    setLiveTimeframe(selected.timeframe);
    setSnapshots([]);
    setLiveBias(null);
    lastSpokenRef.current = null;
    // A different session starts with no recording attached: the
    // recorder (if any) was stopped by the session switch, and its
    // .webm belongs to the old session. Same for the conversation.
    conversationRef.current = [];
    setConversationCount(0);
    recorderRef.current = null;
    setRecordingState("idle");
    setRecordingBlob(null);
    setRecordingStartedAtMs(null);
    setRecordingMicDenied(false);
    setRecordingElapsedS(0);
    setRecordingError(null);
  }, [selected?.id]);

  // Phase R3 viewer: subscribe to worker events + live state over
  // SSE for the selected session. Snapshot on connect re-syncs full
  // state (reload resumes where the worker left it); on SSE error
  // fall back to polling the session — polling only READS server
  // state, it never drives ticks.
  const viewerSessionId = selected?.id ?? null;
  useEffect(() => {
    if (!viewerSessionId) return;
    setSessionEvents([]);
    setLiveTransport("connecting");
    let closed = false;
    let pollId: ReturnType<typeof setInterval> | null = null;
    const applySession = (session: MonitoringSession) => {
      if (closed || session.id !== viewerSessionId) return;
      setSelected(session);
      setSessions((prev) =>
        prev.map((s) => (s.id === session.id ? session : s))
      );
      if (session.events) {
        setSessionEvents((prev) => mergeEvents(prev, session.events ?? []));
      }
    };
    const startPolling = () => {
      if (pollId !== null) return;
      const poll = async () => {
        try {
          applySession(await getMonitoringSession(viewerSessionId));
        } catch {
          // Keep polling; the worker state is server-side either way.
        }
      };
      void poll();
      pollId = setInterval(() => void poll(), POLLING_FALLBACK_MS);
    };
    let source: EventSource | null = null;
    if (typeof EventSource !== "undefined") {
      source = new EventSource(sessionEventsUrl(viewerSessionId));
      source.onopen = () => {
        if (!closed) setLiveTransport((t) => nextTransport(t, "sse_open"));
      };
      source.onerror = () => {
        if (closed) return;
        setLiveTransport((t) => nextTransport(t, "sse_error"));
        startPolling();
      };
      source.addEventListener("snapshot", (message) => {
        const data = parseSseData((message as MessageEvent).data);
        if (data?.session) applySession(data.session as MonitoringSession);
      });
      source.addEventListener("session", (message) => {
        const data = parseSseData((message as MessageEvent).data);
        if (data?.session) applySession(data.session as MonitoringSession);
      });
      source.addEventListener("session_event", (message) => {
        const data = parseSseData((message as MessageEvent).data);
        if (data) {
          setSessionEvents((prev) =>
            mergeEvents(prev, [data as unknown as SessionEvent])
          );
        }
      });
    } else {
      setLiveTransport("polling");
      startPolling();
    }
    return () => {
      closed = true;
      source?.close();
      if (pollId !== null) clearInterval(pollId);
    };
  }, [viewerSessionId]);

  // Elapsed recording time, ticking once a second while recording.
  useEffect(() => {
    if (recordingState !== "recording" || recordingStartedAtMs === null) {
      return;
    }
    const tick = () =>
      setRecordingElapsedS(
        Math.floor((Date.now() - recordingStartedAtMs) / 1000)
      );
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [recordingState, recordingStartedAtMs]);

  const stopLiveShare = useCallback(() => {
    // Stop any recording first: the .webm is finalised and stays
    // available for download; the share tracks are stopped below.
    // (On tab unmount the blob is lost with the component state —
    // the UI says to download before leaving the tab.)
    recorderRef.current?.stop();
    if (intervalRef.current !== null) {
      clearInterval(intervalRef.current);
      intervalRef.current = null;
    }
    const stream = streamRef.current;
    if (stream) {
      stream.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (videoRef.current) videoRef.current.srcObject = null;
    monitorRef.current?.stop();
    prevFingerprintRef.current = null;
    inFlightRef.current = false;
    lastSpokenRef.current = null;
    // Snapshots are pictures of a chart that has since moved on:
    // a new share starts with a clean top-down set.
    setSnapshots([]);
    setLiveActive(false);
    setLiveCountdownS(null);
  }, []);

  const handleShareEnded = useCallback(() => {
    monitorRef.current?.handleShareEnded();
    stopLiveShare();
    setLiveNote(
      "Screen share ended — live monitoring stopped cleanly. " +
        "No further AI calls will be made."
    );
  }, [stopLiveShare]);

  // Stop sharing when the component unmounts (tab switch / logout).
  useEffect(() => {
    return () => stopLiveShare();
  }, [stopLiveShare]);

  // Hands-free voice lifecycle (Feature 9): listen only while a
  // share is live and hands-free is on. The controller is created
  // fresh for each run and stopped on cleanup, so switching tabs or
  // stopping the share never leaves the microphone on.
  useEffect(() => {
    if (!handsFree || !handsFreeSupported || !liveActive) return;
    const controller = new VoiceChatController(
      browserVoiceDeps(),
      {
        onCommand: (text) => {
          // Questions are answered on the Voice tab, where the
          // grounded command handler and a voice session live.
          // This tab only listens for "check now".
          pushConversation("you", text);
          const reply =
            "Voice commands live on the Voice tab. Here, say check " +
            "now for an immediate analysis.";
          pushConversation("ai", reply);
          controller.speak(reply);
        },
        onCheckNow: (text) => {
          pushConversation("you", text);
          const monitor = monitorRef.current;
          if (!monitor?.isRunning) {
            const reply =
              "Start screen share first — I need your chart to check it.";
            pushConversation("ai", reply);
            controller.speak(reply);
            return;
          }
          monitor.forceNextCall();
          pushConversation("ai", "Checking now.");
          controller.speak("Checking now.");
        },
        onStateChange: (state) => setVoiceState(state),
        onError: (message) => setHandsFreeError(message),
      },
    );
    voiceChatRef.current = controller;
    controller.start();
    return () => {
      controller.stop();
      voiceChatRef.current = null;
    };
  }, [handsFree, handsFreeSupported, liveActive]);

  const liveTick = useCallback(async () => {
    const session = selectedRef.current;
    const monitor = monitorRef.current;
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!session || !monitor || !monitor.isRunning || !video || !canvas) {
      return;
    }
    const tradeOpen =
      session.state === "IN_TRADE" || session.state === "MANAGING";
    const displayStatus = displayStatusForState(session.state);
    const now = Date.now();
    if (inFlightRef.current) {
      // A call is still running: keep the countdown fresh, skip the
      // frame — the floor in decide() already prevents a second call
      // from starting while this one is out.
      return;
    }
    const fingerprint = drawVideoFrame(video, canvas);
    if (!fingerprint) return; // Video has no frame yet.
    const changed = hasChanged(prevFingerprintRef.current, fingerprint);
    prevFingerprintRef.current = fingerprint;
    const dueInMs = monitor.nextDueInMs(now, changed, tradeOpen, displayStatus);
    setLiveCountdownS(
      dueInMs === Infinity ? null : Math.ceil(dueInMs / 1000)
    );
    if (monitor.decide(now, changed, tradeOpen, displayStatus) !== "call") {
      return;
    }
    inFlightRef.current = true;
    try {
      const file = await canvasToJpegFile(canvas);
      if (!file) {
        throw new Error("Could not capture a frame from the shared screen.");
      }
      // Feature 8 follow-up: when the MT5 bridge is configured and
      // reachable, its candles for the live timeframe ride along as
      // candles_json, so the backend measures structure from exact
      // data. When the bridge is offline or unset, this returns
      // null and the call is screenshots-only, exactly as before —
      // the fetch never throws and never blocks the loop beyond the
      // bridge's own timeout.
      const candlesJson = await analysisCandles.fetchCandlesJson(
        session.instrument,
        liveTimeframeRef.current || session.timeframe
      );
      // Feature 2: when snapshots exist, the live frame plus all
      // snapshots go in ONE multi-timeframe call (top-down, highest
      // first). Otherwise the single-image call, exactly as before.
      const frames = orderFrames(
        planTimeframes(),
        snapshotsRef.current,
        liveTimeframeRef.current || session.timeframe,
        now
      );
      const paired = framesWithFiles(frames, snapshotsRef.current, file);
      const frameInputs =
        paired !== null && frames.length > 1
          ? paired.map(({ frame, file: f }) => ({
              file: f,
              timeframe: frame.timeframe,
              ageSeconds: frame.ageSeconds,
            }))
          : [
              {
                file,
                timeframe:
                  liveTimeframeRef.current || session.timeframe,
                ageSeconds: 0,
              },
            ];
      frameCounterRef.current += 1;
      const frameResult = await submitSessionFrame(
        session.id,
        frameInputs,
        {
          clientTimestamp: new Date(now).toISOString(),
          idempotencyKey: frameIdempotencyKey(
            now,
            frameCounterRef.current,
            file.size
          ),
          liveTimeframe: liveTimeframeRef.current || session.timeframe,
          candles_json: candlesJson,
        }
      );
      const result = frameResult.analysis;
      const updated = frameResult.session;
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
      setLiveAiCalls(monitor.aiCalls);
      setLiveConfidence(result.confidence_note || null);
      setLiveStatus(result.status ?? null);
      // Feature 11: the reasons behind the status — the daily-limit
      // detail when the guard says STOP TRADING.
      setLiveReasons(
        result.reasons && result.reasons.length > 0
          ? result.reasons
          : null
      );
      setLiveSpoken(result.spoken_instruction ?? null);
      // Feature 9: speak every NEW instruction while hands-free is
      // on, with an alert tone for entry / exit / get-ready. The
      // spoken text is the model's ONE instruction sentence — never
      // invented here. Repeating the same instruction is not spoken
      // again.
      const newSpoken = result.spoken_instruction ?? null;
      if (
        handsFreeRef.current &&
        newSpoken &&
        newSpoken !== lastSpokenRef.current
      ) {
        lastSpokenRef.current = newSpoken;
        // The spoken instruction is part of the conversation for
        // the session log; the instruction itself is also in the
        // backend instruction_log, labelled [AI <state>] there.
        pushConversation("ai", newSpoken);
        const tone = alertToneForStatus(result.status ?? "");
        if (tone) voiceChatRef.current?.playAlert(tone);
        voiceChatRef.current?.speak(newSpoken);
      }
      setLiveBias(result.timeframe_bias ?? null);
      setLiveStructure(result.structure ?? null);
      setLiveDataFirst(result.data_first ?? null);
      setLiveChartLevels(result.levels ?? null);
      setLiveChartNews(result.news ?? null);
      setLiveRr(
        result.risk
          ? result.risk.risk_reward_ratio
          : updated.risk
            ? updated.risk.risk_reward_ratio
            : null
      );
      // Feature 3: the model asked to be re-checked after
      // nextCheckSeconds (clamped 5–900); the monitor's rule (b)
      // now fires on it instead of the floor alone.
      monitor.noteNextCheck(result.next_check_seconds ?? null);
      setLiveError(null);
    } catch (err) {
      // A failed AI call never stops the loop: the next eligible
      // frame retries. The error is shown, not swallowed.
      setLiveError(
        err instanceof Error ? err.message : "Live AI call failed."
      );
    } finally {
      inFlightRef.current = false;
    }
  }, []);

  const startLiveShare = useCallback(async () => {
    const session = selectedRef.current;
    if (!session) {
      setLiveError("Select or start a monitoring session first.");
      return;
    }
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getDisplayMedia
    ) {
      setLiveError(
        "Screen sharing is not available in this browser. Use Chrome or Edge."
      );
      return;
    }
    setLiveError(null);
    setLiveNote(null);
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: true,
        audio: false,
      });
      streamRef.current = stream;
      const video = videoRef.current;
      if (video) {
        video.srcObject = stream;
        await video.play().catch(() => undefined);
      }
      // The browser's own "Stop sharing" button ends the tracks:
      // treat that exactly like our Stop button.
      stream.getTracks().forEach((track) => {
        track.addEventListener("ended", handleShareEnded);
      });
      const monitor = new ScreenMonitor();
      monitor.start();
      monitorRef.current = monitor;
      prevFingerprintRef.current = null;
      setLiveAiCalls(0);
      setLiveConfidence(null);
      setLiveRr(null);
      setLiveActive(true);
      intervalRef.current = setInterval(() => {
        void liveTick();
      }, 1000);
    } catch (err) {
      setLiveError(
        err instanceof Error
          ? `Screen share failed: ${err.message}`
          : "Screen share failed."
      );
    }
  }, [handleShareEnded, liveTick]);

  // Session recording (Feature 10): the shared screen + mic to
  // .webm, plus the text log. The recorder is created fresh per run
  // and its callbacks ignore late events from a previous session's
  // recorder (the ref is cleared on session change).
  const startRecording = useCallback(async () => {
    const stream = streamRef.current;
    if (!stream || !liveActive) {
      setRecordingError("Start screen share first, then record.");
      return;
    }
    const deps = browserSessionRecorderDeps();
    if (!deps) {
      setRecordingError(
        "This browser cannot record (MediaRecorder is unavailable). " +
          "Use Chrome or Edge."
      );
      return;
    }
    setRecordingError(null);
    const recorder = new SessionRecorder(deps, {
      onStateChange: (state) => {
        if (recorderRef.current !== recorder) return;
        setRecordingState(state);
        setRecordingMicDenied(recorder.micDenied);
        setRecordingStartedAtMs(recorder.startedAtMs);
        if (state === "stopped") {
          setRecordingBlob(recorder.blob);
          if (
            recorder.startedAtMs !== null &&
            recorder.stoppedAtMs !== null
          ) {
            setRecordingElapsedS(
              Math.floor(
                (recorder.stoppedAtMs - recorder.startedAtMs) / 1000
              )
            );
          }
        }
      },
      onError: (message) => {
        if (recorderRef.current !== recorder) return;
        setRecordingError(message);
      },
    });
    recorderRef.current = recorder;
    await recorder.start(stream);
  }, [liveActive]);

  const stopRecording = useCallback(() => {
    recorderRef.current?.stop();
  }, []);

  const downloadRecording = useCallback(() => {
    const session = selectedRef.current;
    if (!recordingBlob || recordingStartedAtMs === null || !session) return;
    downloadBlob(
      recordingBlob,
      recordingFileName(session.id, recordingStartedAtMs, "webm")
    );
  }, [recordingBlob, recordingStartedAtMs]);

  // The log is built from a FRESH session fetch so it is complete
  // even for instructions issued since the last tick refresh; on
  // failure it falls back to the instruction log on screen.
  const downloadSessionLog = useCallback(async () => {
    const session = selectedRef.current;
    if (!session) return;
    let instructions = session.instruction_log;
    try {
      const fresh = await getMonitoringSession(session.id);
      instructions = fresh.instruction_log;
      setSelected(fresh);
      setSessions((prev) =>
        prev.map((s) => (s.id === fresh.id ? fresh : s))
      );
    } catch {
      // Offline / backend down: use the log on screen.
    }
    const recorder = recorderRef.current;
    const text = buildSessionLog({
      sessionId: session.id,
      instrument: session.instrument,
      timeframe: session.timeframe,
      strategyName: session.strategy_name,
      recordingStartedAt:
        recordingStartedAtMs === null
          ? null
          : new Date(recordingStartedAtMs).toISOString(),
      recordingStoppedAt:
        recorder?.stoppedAtMs == null
          ? null
          : new Date(recorder.stoppedAtMs).toISOString(),
      micIncluded: recorder ? recorder.micIncluded : null,
      instructions,
      conversation: conversationRef.current,
    });
    downloadBlob(
      new Blob([text], { type: "text/plain" }),
      recordingFileName(
        session.id,
        recordingStartedAtMs ?? Date.now(),
        "txt"
      )
    );
  }, [recordingStartedAtMs]);

  // Capture the current shared frame as the snapshot for one
  // timeframe. Replaces any earlier snapshot for that timeframe —
  // the newest picture of that timeframe is the one the model
  // should see. Snapshots only exist for timeframes other than the
  // live one; the live frame is captured fresh on every AI call.
  const captureSnapshot = useCallback(async (timeframe: string) => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || !liveActive) {
      setLiveError("Start screen share first, then capture a snapshot.");
      return;
    }
    const fingerprint = drawVideoFrame(video, canvas);
    if (!fingerprint) {
      setLiveError("The shared screen has no frame yet — try again.");
      return;
    }
    const file = await canvasToJpegFile(canvas, `${timeframe}.jpg`);
    if (!file) {
      setLiveError("Could not capture a snapshot from the shared screen.");
      return;
    }
    setSnapshots((prev) => [
      ...prev.filter((s) => s.timeframe !== timeframe),
      { timeframe, file, capturedAtMs: Date.now() },
    ]);
    setLiveError(null);
  }, [liveActive]);

  const clearSnapshot = useCallback((timeframe: string) => {
    setSnapshots((prev) => prev.filter((s) => s.timeframe !== timeframe));
  }, []);

  const loadSessions = useCallback(async () => {
    try {
      const listed = await listMonitoringSessions();
      setSessions(listed);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load sessions.");
    } finally {
      setLoaded(true);
    }
  }, []);

  const loadSession = useCallback(async (id: string) => {
    try {
      const fresh = await getMonitoringSession(id);
      setSelected(fresh);
      setSessions((prev) =>
        prev.map((s) => (s.id === id ? fresh : s))
      );
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Could not reload session."
      );
    }
  }, []);

  // Feature 11: the session's still-open journal entry, if the
  // trader took the trade. The journal is the source of truth —
  // no second flag is kept in the session.
  const loadTakenEntry = useCallback(async (sessionId: string) => {
    try {
      const entries = await listJournal();
      const open = entries.find(
        (e) =>
          e.monitoring_session_id === sessionId && e.status === "open"
      );
      setTakenEntry(open ?? null);
    } catch {
      // The journal list is a nicety; the buttons still work.
      setTakenEntry(null);
    }
  }, []);

  // Refresh the taken-trade state whenever another session is picked.
  const selectedId = selected?.id ?? null;
  useEffect(() => {
    setExitPrice("");
    setShowCloseForm(false);
    setCloseResult(null);
    if (selectedId) void loadTakenEntry(selectedId);
    else setTakenEntry(null);
  }, [selectedId, loadTakenEntry]);

  useEffect(() => {
    loadSessions();
    getActiveStrategy()
      .then((plan) => {
        if (plan) {
          setActivePlan(plan);
          setEntryConditions(plan.entry_conditions);
        }
      })
      .catch(() => {
        // Plan list is a nicety; the form still works with the active plan.
      });
    listStrategies().then(setStrategies).catch(() => {});
    listTradePlans()
      .then((plans) => setTradePlans(plans.filter((p) => p.status === "planned")))
      .catch(() => {});
    listAnalyses(10).then(setAnalyses).catch(() => {});
  }, [loadSessions]);

  // Entry conditions follow the selected session's plan.
  useEffect(() => {
    if (!selected) return;
    const plan = strategies.find((p) => p.id === selected.strategy_id);
    if (plan) setEntryConditions(plan.entry_conditions);
  }, [selected, strategies]);

  const startSession = async () => {
    setCreating(true);
    setFormError(null);
    try {
      const prices = simulationPrices
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
        .map(Number)
        .filter((n) => Number.isFinite(n));
      const session = await createMonitoringSession({
        // null: the backend resolves the CURRENT active plan at
        // creation time. Never send a stored plan id here — a
        // session must never run on a non-active plan's rules.
        strategy_id: null,
        trade_plan_id: tradePlanId || null,
        instrument: instrument.trim() || null,
        timeframe: timeframe.trim() || null,
        feed_mode: feedMode,
        simulation_prices: prices.length > 0 ? prices : null,
      });
      setSessions((prev) => [session, ...prev]);
      setSelected(session);
      setShowForm(false);
      setTickConditions({});
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not start session.");
    } finally {
      setCreating(false);
    }
  };

  const sendTick = async () => {
    if (!selected) return;
    setTicking(true);
    setActionError(null);
    try {
      const conditions = Object.entries(tickConditions).map(
        ([rule, passed]) => ({ rule, passed, evidence: "" })
      );
      const updated = await monitoringTick(selected.id, {
        price: tickPrice.trim() === "" ? null : Number(tickPrice),
        conditions: conditions.length > 0 ? conditions : null,
        direction: tickDirection === "" ? null : tickDirection,
        entry: tickEntry.trim() === "" ? null : Number(tickEntry),
        stop_loss: tickStopLoss.trim() === "" ? null : Number(tickStopLoss),
        take_profit:
          tickTakeProfit.trim() === "" ? null : Number(tickTakeProfit),
        htf_bias: tickHtfBias === "" ? null : tickHtfBias,
        invalidation:
          tickInvalidation.trim() === "" ? null : Number(tickInvalidation),
        screenshot_analysis_id: tickAnalysisId === "" ? null : tickAnalysisId,
      });
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Tick failed.");
    } finally {
      setTicking(false);
    }
  };

  const runAction = async (
    fn: (id: string) => Promise<MonitoringSession>
  ) => {
    if (!selected) return;
    setActing(true);
    setActionError(null);
    try {
      const updated = await fn(selected.id);
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setActing(false);
    }
  };

  const confirmEntry = async () => {
    if (!selected) return;
    setActing(true);
    setActionError(null);
    try {
      const updated = await confirmMonitoringEntry(selected.id);
      setSelected(updated);
      setSessions((prev) =>
        prev.map((s) => (s.id === updated.id ? updated : s))
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setActing(false);
    }
  };

  // Feature 11: "I took this trade" — the trader took the AI's
  // entry in their broker. From CONFIRMATION it confirms the entry
  // first (same as Confirm entry); from IN_TRADE / MANAGING it only
  // logs. The backend is idempotent: a double-click returns the
  // same open journal entry and counts nothing twice.
  const takeTrade = async () => {
    if (!selected) return;
    setActing(true);
    setActionError(null);
    try {
      const result = await tookTrade(selected.id);
      setSelected(result.session);
      setSessions((prev) =>
        prev.map((s) => (s.id === result.session.id ? result.session : s))
      );
      setTakenEntry(result.journal_entry);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setActing(false);
    }
  };

  // Feature 11: "I closed it" — the trader closed the trade at the
  // exit price they type. The outcome in R is computed by the
  // backend risk engine and comes back in the response; nothing
  // here computes it.
  const closeTradeAction = async () => {
    if (!selected) return;
    const price = Number(exitPrice);
    if (!Number.isFinite(price) || price <= 0) {
      setActionError("Enter the exit price you closed at.");
      return;
    }
    setActing(true);
    setActionError(null);
    try {
      const result = await closeTrade(selected.id, price);
      setSelected(result.session);
      setSessions((prev) =>
        prev.map((s) => (s.id === result.session.id ? result.session : s))
      );
      setTakenEntry(null);
      setShowCloseForm(false);
      setCloseResult(
        result.outcome_r !== null && result.outcome_r !== undefined
          ? `Closed at ${price} — outcome ${result.outcome_r >= 0 ? "+" : ""}${result.outcome_r.toFixed(2)}R.`
          : `Closed at ${price}.`
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setActing(false);
    }
  };

  const latest = selected?.instruction_log[selected.instruction_log.length - 1];

  const ctx: Record<string, unknown> = { acting, actionError, activePlan, analyses, buttonStyle, canvasRef, captureSnapshot, clearSnapshot, closeResult, closeTradeAction, confirmEntry, conversationCount, conversationRef, creating, downloadRecording, downloadSessionLog, entryConditions, error, exitPrice, feedMode, formError, frameCounterRef, handleShareEnded, handsFree, handsFreeError, handsFreeRef, handsFreeSupported, inFlightRef, inputStyle, instrument, intervalRef, labelStyle, lastSpokenRef, latest, liveActive, liveAiCalls, liveBias, liveConfidence, liveCountdownS, liveDataFirst, liveError, liveNote, liveReasons, liveRr, liveSpoken, liveStatus, liveStructure, liveTick, liveTimeframe, liveTimeframeRef, liveTransport, loadSession, loadSessions, loadTakenEntry, loaded, monitorRef, news, newsError, newsInstrument, planTimeframes, prevFingerprintRef, pushConversation, recorderRef, recordingBlob, recordingElapsedS, recordingError, recordingMicDenied, recordingStartedAtMs, recordingState, refreshSafety, runAction, safety, safetyError, selected, selectedId, selectedRef, sendTick, sessionEvents, sessions, setActing, setActionError, setActivePlan, setAnalyses, setCloseResult, setConversationCount, setCreating, setEntryConditions, setError, setExitPrice, setFeedMode, setFormError, setHandsFree, setHandsFreeError, setHandsFreeSupported, setInstrument, setLiveActive, setLiveAiCalls, setLiveBias, setLiveConfidence, setLiveCountdownS, setLiveDataFirst, setLiveError, setLiveNote, setLiveReasons, setLiveRr, setLiveSpoken, setLiveStatus, setLiveStructure, setLiveTimeframe, setLiveTransport, setLoaded, setNews, setNewsError, setRecordingBlob, setRecordingElapsedS, setRecordingError, setRecordingMicDenied, setRecordingStartedAtMs, setRecordingState, setSafety, setSafetyError, setSelected, setSessionEvents, setSessions, setShowCloseForm, setShowForm, setSimulationPrices, setSnapshots, setStrategies, setTakenEntry, setTickAnalysisId, setTickConditions, setTickDirection, setTickEntry, setTickHtfBias, setTickInvalidation, setTickPrice, setTickStopLoss, setTickTakeProfit, setTicking, setTimeframe, setTradePlanId, setTradePlans, setVoiceState, showCloseForm, showForm, simulationPrices, snapshots, snapshotsRef, startLiveShare, startRecording, startSession, stopLiveShare, stopRecording, strategies, strategiesRef, streamRef, takeTrade, takenEntry, tickAnalysisId, tickConditions, tickDirection, tickEntry, tickHtfBias, tickInvalidation, tickPrice, tickStopLoss, tickTakeProfit, ticking, timeframe, toggleHandsFree, tradePlanId, tradePlans, videoRef, viewerSessionId, voiceChatRef, voiceState };

  return (
    <div>
      {killSwitchBanner(safety) && (
        <StatusBanner status="STOP_TRADING" instruction={killSwitchBanner(safety) ?? ""} />
      )}
      {news && (news.status === "blackout" || isNewsUnavailable(news.status)) && (
        <p className="alert alert-warning" role="alert">
          {newsStatusLabel(news.status)}
          {news.blackout_event
            ? ` — ${news.blackout_event.currency} ${news.blackout_event.name} ${formatLagosTime(news.blackout_event.starts_at_utc)}`
            : ""}
        </p>
      )}
      {newsError && (
        <p className="alert alert-warning" role="alert">News unavailable — {newsError}</p>
      )}
      <StartSessionPanel ctx={ctx} />
      <SessionHeaderPanel ctx={ctx} />
      {selected && (
        <>
          <CapturePanel ctx={ctx} />
          <div className="card" style={{ display: "grid", gap: 10 }}>
            <SetupChart
              structure={liveStructure ?? selected.worker?.structure}
              levels={
                liveChartLevels ??
                (selected.trade
                  ? {
                      entry: selected.trade.entry,
                      stop_loss: selected.trade.stop_loss,
                      take_profit: selected.trade.take_profit,
                      take_profit_2: selected.trade.take_profit_2,
                    }
                  : selected.levels)
              }
              news={liveChartNews ?? news}
              instrument={selected.instrument}
              source={
                liveStructure?.source ??
                selected.worker?.candle_source ??
                (selected.feed_mode === "simulated" ? "simulated" : null)
              }
            />
          </div>
          <RecordTickPanel ctx={ctx} />
        </>
      )}
    </div>
  );
}

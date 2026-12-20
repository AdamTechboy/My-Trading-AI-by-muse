"use client";

import { formatPrice } from "../lib/price-format";

import { useCallback, useEffect, useRef, useState } from "react";
import NotificationsPanel from "./NotificationsPanel";
import { StatusBadge, StatusBanner, StickyStatusBar } from "./StatusBanner";
import { DataFirstPanel } from "./DataFirstPanel";
import {
  closeTrade,
  confirmMonitoringEntry,
  createMonitoringSession,
  declineMonitoringEntry,
  getActiveStrategy,
  getAiUsageToday,
  getMonitoringSession,
  getNewsEvents,
  getSafetyStatus,
  setKillSwitch,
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
  type AiUsageToday,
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
import { aiUsageLabel } from "../lib/ai-usage";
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
  const [aiUsage, setAiUsage] = useState<AiUsageToday | null>(null);
  const [aiUsageError, setAiUsageError] = useState<string | null>(null);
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
  // active plan on the Strategy tab takes effect for the next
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

  // AI spend counter (Step 4): fetch on mount; the refresh button
  // re-reads it after analysis calls. Read-only display — the hard
  // cap is enforced on the backend before each AI call.
  const refreshAiUsage = useCallback(() => {
    getAiUsageToday()
      .then((body) => {
        setAiUsage(body);
        setAiUsageError(null);
      })
      .catch((err) => {
        setAiUsage(null);
        setAiUsageError(
          err instanceof Error ? err.message : "AI usage failed to load."
        );
      });
  }, []);
  useEffect(() => {
    refreshAiUsage();
  }, [refreshAiUsage]);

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

  const toggleKillSwitch = () => {
    if (!safety || safety.kill_switch_env_forced) return;
    setKillSwitch(!safety.kill_switch_ui)
      .then((body) => {
        setSafety(body);
        setSafetyError(null);
      })
      .catch((err) => {
        setSafetyError(
          err instanceof Error ? err.message : "Kill switch failed."
        );
      });
  };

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

  return (
    <div>
      <details className="details-card">
        <summary>How monitoring works</summary>
        <div className="details-body">
      <p>
        The loop watches one instrument against one plan, continuously:
        WATCHING → WAITING → CONFIRMATION → IN_TRADE → MANAGING →
        EXITED. While WAITING it tells you to wait and names what is
        missing. When the AI calls an entry, “I took this trade” logs
        it in the journal from the validated levels — the app never
        places trades — and “I closed it” records the outcome in R
        from the exit price you type. Confirming an entry can
        optionally place a paper order from the linked trade plan
        (Broker tab) — never automatically, and never a live order
        from here.
      </p>
        </div>
      </details>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>
          Upcoming events — {newsInstrument}
        </h3>
        {newsError && (
          <p style={{ color: "#b3261e" }}>
            News data unavailable — {newsError}
          </p>
        )}
        {!news && !newsError && <p>Loading news calendar…</p>}
        {news && (
          <>
            <p
              style={{
                color:
                  news.status === "blackout" || isNewsUnavailable(news.status)
                    ? "#b3261e"
                    : undefined,
                fontWeight:
                  news.status === "blackout" || isNewsUnavailable(news.status)
                    ? 600
                    : undefined,
              }}
            >
              {newsStatusLabel(news.status)}
            </p>
            {news.blackout_event && (
              <p>
                Blackout: {news.blackout_event.currency}{" "}
                {news.blackout_event.name} at{" "}
                {formatLagosTime(news.blackout_event.starts_at_utc)}
                {news.blackout_ends_at_utc
                  ? ` — WAIT until ${formatLagosTime(news.blackout_ends_at_utc)}`
                  : ""}
                . Open trades get a warning, never a forced exit.
              </p>
            )}
            {news.upcoming_events.length > 0 ? (
              <ul style={{ margin: 0, paddingLeft: 20 }}>
                {news.upcoming_events.map((event, i) => (
                  <li key={`${event.starts_at_utc}-${event.name}-${i}`}>
                    {formatLagosTime(event.starts_at_utc)} —{" "}
                    {event.currency} {event.name} ({event.impact} impact)
                    {event.estimate !== null
                      ? ` · forecast ${event.estimate}`
                      : ""}
                    {event.previous !== null
                      ? ` · previous ${event.previous}`
                      : ""}
                  </li>
                ))}
              </ul>
            ) : (
              news.status === "ok" && (
                <p>No qualifying events in the next 7 days for this instrument.</p>
              )
            )}
            <p style={{ fontSize: 13, color: "#555" }}>
              Blackout window: {news.plan.news_blackout_minutes_before} min
              before to {news.plan.news_blackout_minutes_after} min after,{" "}
              {news.plan.news_min_impact}-impact and above. Times shown in
              Africa/Lagos (WAT); the backend guard works in UTC.
            </p>
          </>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Kill switch</h3>
        {killSwitchBanner(safety) && (
          <StatusBanner
            status="STOP_TRADING"
            instruction={killSwitchBanner(safety) ?? ""}
          />
        )}
        {safetyError && (
          <p className="alert alert-error" role="alert">
            Safety status unavailable — {safetyError}
          </p>
        )}
        {!safety && !safetyError && <p>Loading safety status…</p>}
        {safety && (
          <>
            <p style={{ fontSize: 14 }}>
              {safety.kill_switch
                ? "New entries are blocked. Open-trade management still works."
                : "New entries allowed (all other guards still apply)."}
            </p>
            <button
              type="button"
              style={buttonStyle}
              disabled={safety.kill_switch_env_forced}
              onClick={toggleKillSwitch}
            >
              {killSwitchToggleLabel(safety)}
            </button>
          </>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>AI spend today</h3>
        {aiUsageError && (
          <p style={{ color: "#b3261e" }}>
            AI usage unavailable — {aiUsageError}
          </p>
        )}
        {!aiUsage && !aiUsageError && <p>Loading AI usage…</p>}
        {aiUsage && (
          <div className="stat-grid">
            <div className="stat stat-accent">
              <span className="stat-label">Estimated spend today</span>
              <span className="stat-value">
                ${aiUsage.estimated_cost_usd.toFixed(2)}
              </span>
              <span className="stat-note">{aiUsageLabel(aiUsage)}</span>
            </div>
            <div className="stat">
              <span className="stat-label">AI calls</span>
              <span className="stat-value">{aiUsage.calls}</span>
              <span className="stat-note">
                {aiUsage.daily_cap_usd !== null
                  ? `Daily cap $${aiUsage.daily_cap_usd.toFixed(2)}`
                  : "No daily cap set"}
              </span>
            </div>
          </div>
        )}
        <button style={buttonStyle} onClick={refreshAiUsage}>
          Refresh AI spend
        </button>
      </div>

      {!loaded && <p className="loading-note">Loading sessions…</p>}
      {error && <p className="alert alert-error" role="alert">{error}</p>}

      <button
        type="button"
        className={showForm ? undefined : "btn-primary"}
        onClick={() => setShowForm((v) => !v)}
      >
        {showForm ? "Hide start form" : "Start a session"}
      </button>

      {showForm && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>Start a monitoring session</h3>
          <p style={{ fontSize: 14, margin: "0 0 12px" }}>
            Trading plan:{" "}
            <strong>
              {activePlan
                ? `${activePlan.name} (${activePlan.strategy})`
                : "active plan"}
            </strong>{" "}
            — new sessions always use the active plan. Change it on
            the Strategy tab.
          </p>
          <label style={labelStyle}>
            Trade plan to manage (optional)
            <select
              style={inputStyle}
              value={tradePlanId}
              onChange={(e) => setTradePlanId(e.target.value)}
            >
              <option value="">None — the loop manages from the tick levels</option>
              {tradePlans.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.direction} {p.instrument} @ {formatPrice(p.entry, p.instrument)} (RR 1:{p.risk_reward_ratio})
                </option>
              ))}
            </select>
          </label>
          <label style={labelStyle}>
            Instrument
            <input
              style={inputStyle}
              value={instrument}
              onChange={(e) => setInstrument(e.target.value)}
            />
          </label>
          <label style={labelStyle}>
            Timeframe
            <input
              style={inputStyle}
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
            />
          </label>
          <div style={{ marginBottom: 12, fontSize: 14 }}>
            <label style={{ marginRight: 16 }}>
              <input
                type="radio"
                checked={feedMode === "simulated"}
                onChange={() => setFeedMode("simulated")}
              />{" "}
              Simulated feed — deterministic, labelled, for demos and
              tests. Not live market data.
            </label>
            <label>
              <input
                type="radio"
                checked={feedMode === "live"}
                onChange={() => setFeedMode("live")}
              />{" "}
              Live feed — requires FEED_API_KEY on the backend. Without
              it, the session refuses to start.
            </label>
          </div>
          <label style={labelStyle}>
            Scripted simulated prices (optional, comma-separated — one
            price per tick)
            <input
              style={inputStyle}
              value={simulationPrices}
              onChange={(e) => setSimulationPrices(e.target.value)}
              placeholder="1.08500, 1.08700, 1.08900"
            />
          </label>
          {formError && <p style={{ color: "#b3261e" }}>{formError}</p>}
          <button style={buttonStyle} onClick={startSession} disabled={creating}>
            {creating ? "Starting…" : "Start session"}
          </button>
        </div>
      )}

      {sessions.length > 0 && (
        <div style={{ marginBottom: 20 }}>
          <h3>Sessions</h3>
          {sessions.map((s) => (
            <button
              key={s.id}
              type="button"
              aria-pressed={selected?.id === s.id}
              onClick={() => {
                if (liveActive && s.id !== selected?.id) stopLiveShare();
                setSelected(s);
                setTickConditions({});
                setActionError(null);
              }}
              style={{
                ...buttonStyle,
                marginRight: 8,
                marginBottom: 8,
                background: selected?.id === s.id ? "#111" : "#fff",
                color: selected?.id === s.id ? "#fff" : "#111",
                border: "1px solid #111",
                borderRadius: 6,
              }}
            >
              {s.instrument} {s.timeframe} — {s.state}
              {s.stopped ? " (stopped)" : ""}
            </button>
          ))}
        </div>
      )}

      {selected && (
        <div className="card" style={{ display: "grid", gap: 14 }}>
          <StickyStatusBar
            status={liveStatus ?? selected.state}
            text={
              liveSpoken ??
              (latest ? latest.instruction : selected.feed_label)
            }
          />
          <h3 style={{ marginTop: 0 }}>
            {selected.instrument} {selected.timeframe} — {selected.strategy_name}
          </h3>
          <p>
            <StatusBadge status={selected.state} />{" "}
            <span className="muted-note">{selected.feed_label}</span>
          </p>
          <p style={{ fontSize: 14 }}>
            Last price:{" "}
            {formatPrice(selected.last_price, selected.instrument)}
            {selected.last_price !== null &&
              (selected.price_simulated ? " (simulated)" : " (live)")}
            {" · "}Trades today: {selected.trades_today}
            {selected.outcome_r !== null &&
              ` · Last outcome: ${selected.outcome_r > 0 ? "+" : ""}${selected.outcome_r}R`}
          </p>

          {latest && (
            <StatusBanner
              status={latest.state}
              instruction={latest.instruction}
              reasons={[`Rule: ${latest.rule}`, ...latest.reasons]}
            />
          )}

          {selected.state === "WAITING" && (
            <div style={{ marginBottom: 12, fontSize: 14 }}>
              <strong>What is missing:</strong>{" "}
              {selected.missing_conditions.length > 0
                ? selected.missing_conditions.join(", ")
                : "nothing — waiting for the engine to approve the levels"}
              <br />
              <strong>Watching for:</strong> {selected.watch_for}
              <br />
              <strong>What would kill this setup:</strong>
              <ul style={{ margin: "4px 0" }}>
                {selected.kill_conditions.map((k) => (
                  <li key={k}>{k}</li>
                ))}
              </ul>
            </div>
          )}

          {selected.levels && (
            <div>
              <strong>Levels</strong>
              <div className="levels-grid">
                <div className="stat stat-accent">
                  <span className="stat-label">Entry</span>
                  <span className="stat-value">{formatPrice(selected.levels.entry, selected.instrument)}</span>
                </div>
                <div className="stat stat-sell">
                  <span className="stat-label">
                    {selected.trade?.trailing_stop
                      ? "Stop loss (trailed)"
                      : "Stop loss"}
                  </span>
                  <span className="stat-value">{formatPrice(selected.trade?.stop_loss ?? selected.levels.stop_loss, selected.instrument)}</span>
                </div>
                <div className="stat stat-buy">
                  <span className="stat-label">Take profit</span>
                  <span className="stat-value">{formatPrice(selected.levels.take_profit, selected.instrument)}</span>
                </div>
                {selected.risk && (
                  <>
                    <div className="stat">
                      <span className="stat-label">Risk-to-reward</span>
                      <span className="stat-value">
                        1:{selected.risk.risk_reward_ratio}
                      </span>
                    </div>
                    <div className="stat">
                      <span className="stat-label">Risk amount</span>
                      <span className="stat-value">
                        ${selected.risk.risk_amount}
                      </span>
                    </div>
                    <div className="stat stat-accent">
                      <span className="stat-label">Position size</span>
                      <span className="stat-value">
                        {selected.risk.position_size_lots}
                      </span>
                      <span className="stat-note">lots</span>
                    </div>
                  </>
                )}
              </div>
            </div>
          )}

          {selected.state === "CONFIRMATION" && (
            <div style={{ marginBottom: 12 }}>
              <button
                type="button"
                className="btn-primary"
                style={{ marginRight: 8 }}
                disabled={acting}
                onClick={confirmEntry}
              >
                Confirm entry
              </button>
              <button
                className="btn-buy"
                style={{ marginRight: 8 }}
                disabled={acting}
                onClick={takeTrade}
              >
                I took this trade
              </button>
              <button
                style={buttonStyle}
                disabled={acting}
                onClick={() => runAction(declineMonitoringEntry)}
              >
                Decline — no chasing
              </button>
              <p style={{ fontSize: 13, color: "#555", margin: "8px 0 0" }}>
                “I took this trade” logs it in the journal from the
                validated entry, stop loss and take profit — the app
                never places trades. Confirming alone does not log it.
              </p>
            </div>
          )}

          {(selected.state === "IN_TRADE" ||
            selected.state === "MANAGING") && (
            <div style={{ marginBottom: 12 }}>
              {takenEntry ? (
                <p style={{ fontSize: 14, margin: "0 0 8px" }}>
                  <strong>Trade logged in the journal — open.</strong>{" "}
                  {takenEntry.direction} {takenEntry.instrument} @{" "}
                  {formatPrice(takenEntry.entry, takenEntry.instrument)}, stop loss {formatPrice(takenEntry.stop_loss, takenEntry.instrument)},
                  take profit {formatPrice(takenEntry.take_profit, takenEntry.instrument)}
                  {takenEntry.lots != null &&
                    `, ${takenEntry.lots} lots`}
                  . The monitor now runs on the fast 8s cadence and the
                  AI manages it: HOLD, MOVE STOP, TAKE PARTIAL, EXIT.
                </p>
              ) : (
                <>
                  <button
                    style={{
                      ...buttonStyle,
                      marginRight: 8,
                      background: "#188038",
                      color: "#fff",
                    }}
                    disabled={acting}
                    onClick={takeTrade}
                  >
                    I took this trade
                  </button>
                  <span style={{ fontSize: 13, color: "#555" }}>
                    Log this trade in the journal (from the validated
                    levels) — the app never places trades.
                  </span>
                  <br />
                </>
              )}
              <button
                style={{ ...buttonStyle, marginTop: 8 }}
                disabled={acting}
                onClick={() => setShowCloseForm((v) => !v)}
              >
                I closed it
              </button>
              {showCloseForm && (
                <span style={{ marginLeft: 8 }}>
                  <label style={{ fontSize: 14 }}>
                    Exit price{" "}
                    <input
                      style={{ ...inputStyle, width: 140 }}
                      value={exitPrice}
                      onChange={(e) => setExitPrice(e.target.value)}
                      placeholder="e.g. 1.08900"
                      inputMode="decimal"
                    />
                  </label>{" "}
                  <button
                    style={buttonStyle}
                    disabled={acting}
                    onClick={closeTradeAction}
                  >
                    Close trade
                  </button>
                </span>
              )}
              {closeResult && (
                <p style={{ color: "#188038", fontSize: 14 }}>
                  {closeResult}
                </p>
              )}
            </div>
          )}

          {selected.state === "EXITED" && closeResult && (
            <p style={{ color: "#188038", fontSize: 14 }}>{closeResult}</p>
          )}

          <div style={{ marginBottom: 12 }}>
            <button
              style={{ ...buttonStyle, marginRight: 8 }}
              disabled={acting}
              onClick={() => runAction(resetMonitoringSession)}
            >
              Reset to watching
            </button>
            <button
              style={buttonStyle}
              disabled={acting}
              onClick={() => runAction(stopMonitoringSession)}
            >
              Stop session
            </button>
            <button
              style={{ ...buttonStyle, marginLeft: 8 }}
              onClick={() => {
                loadSession(selected.id);
                void loadTakenEntry(selected.id);
              }}
            >
              Refresh
            </button>
          </div>

          <div
            style={{
              borderTop: "1px solid #ddd",
              paddingTop: 12,
              marginTop: 12,
            }}
          >
            <h4 style={{ marginTop: 0 }}>Server worker (runs tab-closed)</h4>
            <p style={{ fontSize: 14, margin: "4px 0" }}>
              {workerStatusLabel(selected.worker)}
              {" · transport: "}
              {liveTransport === "sse"
                ? "live events (SSE)"
                : liveTransport === "polling"
                  ? "polling fallback (SSE unavailable)"
                  : "connecting…"}
            </p>
            {selected.worker?.reason && (
              <p style={{ fontSize: 13, color: "#555", margin: "4px 0" }}>
                {selected.worker.reason}
              </p>
            )}
            {selected.worker?.last_data_first?.banner && (
              <p role="alert" style={{ fontSize: 13, margin: "4px 0", color: "#ffb020", fontWeight: 600 }}>
                {selected.worker.last_data_first.banner}
              </p>
            )}
            {(selected.worker?.last_data_first?.conflicts ?? 0) > 0 && (
              <p style={{ fontSize: 13, margin: "4px 0", color: "#ffb020" }}>
                Data-first conflict: AI reading disagreed with
                measured facts — verdict held at WAIT.
              </p>
            )}
            {sessionEvents.length > 0 && (
              <ul style={{ fontSize: 13, paddingLeft: 18, margin: "8px 0" }}>
                {[...sessionEvents].reverse().slice(0, 10).map((event) => (
                  <li key={event.seq}>
                    <strong>{eventTypeLabel(event.type)}</strong>{" "}
                    {event.instrument} {event.timeframe} — {event.reason}
                  </li>
                ))}
              </ul>
            )}
            <h4 style={{ marginTop: 16 }}>Live screen monitoring</h4>
            <p style={{ fontSize: 13, color: "#555" }}>
              Share your chart window and the AI reads it once a second
              — but it only calls the AI when the chart changed and at
              least 20s passed since the last call (8s while a trade is
              open or the status is GET READY). Pick the timeframe on
              the shared screen, capture snapshots of the other
              timeframes in the plan, and the next AI call reads them
              all top-down in one call. A failed call never stops the
              loop. Nothing here ever places a trade.
            </p>
            <div style={{ marginBottom: 12, fontSize: 14 }}>
              {handsFreeSupported ? (
                <>
                  <label>
                    <input
                      type="checkbox"
                      checked={handsFree}
                      onChange={(e) => toggleHandsFree(e.target.checked)}
                    />{" "}
                    Hands-free voice — speak every new instruction
                    while sharing (Chrome/Edge only)
                  </label>
                  <p style={{ fontSize: 13, color: "#555", margin: "4px 0 0" }}>
                    {handsFree
                      ? liveActive
                        ? voiceState === "listening"
                          ? "Listening… say “check now” for an immediate analysis."
                          : voiceState === "speaking"
                            ? "Speaking the latest instruction…"
                            : voiceState === "unsupported"
                              ? "Unsupported in this browser."
                              : "Idle."
                        : "On — it starts listening when you start sharing."
                      : "Off — the same switch lives on the Voice tab too."}{" "}
                    Entry, exit and get-ready instructions play an
                    alert tone first. Questions go on the Voice tab.
                  </p>
                  {handsFreeError && (
                    <p style={{ color: "#b3261e", fontSize: 14 }}>
                      {handsFreeError}
                    </p>
                  )}
                </>
              ) : (
                <p style={{ fontSize: 13, color: "#555", margin: 0 }}>
                  Hands-free voice needs Chrome or Edge — this browser
                  has no Web Speech API.
                </p>
              )}
            </div>
            {!liveActive && (
              <button
                type="button"
                className="btn-primary"
                onClick={() => void startLiveShare()}
              >
                Start screen share
              </button>
            )}
            {liveActive && (
              <button style={buttonStyle} onClick={stopLiveShare}>
                Stop sharing
              </button>
            )}
            {liveError && (
              <p style={{ color: "#b3261e" }}>{liveError}</p>
            )}
            {liveNote && <p style={{ fontSize: 14 }}>{liveNote}</p>}
            <div style={{ marginTop: 12 }}>
              <label style={{ ...labelStyle, marginBottom: 8 }}>
                Timeframe on the shared screen (live frame)
                <select
                  style={inputStyle}
                  value={liveTimeframe || selected.timeframe}
                  onChange={(e) => setLiveTimeframe(e.target.value)}
                >
                  {planTimeframes().map((tf) => (
                    <option key={tf} value={tf}>
                      {tf}
                    </option>
                  ))}
                </select>
              </label>
              {otherTimeframes(
                planTimeframes(),
                liveTimeframe || selected.timeframe
              ).length > 0 && (
                <div style={{ fontSize: 14, marginBottom: 4 }}>
                  <strong>Other timeframes — capture a snapshot:</strong>{" "}
                  <span style={{ color: "#555" }}>
                    switch your chart to that timeframe, then capture.
                    Each snapshot is labelled with its timeframe and
                    age, and all of them go to the AI in one call with
                    the live frame.
                  </span>
                  <div style={{ marginTop: 8 }}>
                    {otherTimeframes(
                      planTimeframes(),
                      liveTimeframe || selected.timeframe
                    ).map((tf) => {
                      const snap = snapshots.find(
                        (s) => s.timeframe === tf
                      );
                      return (
                        <span
                          key={tf}
                          style={{ display: "inline-block", marginRight: 8, marginBottom: 8 }}
                        >
                          <button
                            style={buttonStyle}
                            disabled={!liveActive}
                            onClick={() => void captureSnapshot(tf)}
                          >
                            {snap ? `Retake ${tf}` : `Capture ${tf}`}
                          </button>{" "}
                          {snap && (
                            <>
                              <span style={{ fontSize: 13 }}>
                                {tf} ·{" "}
                                {snapshotAgeSeconds(
                                  snap.capturedAtMs,
                                  Date.now()
                                )}
                                s ago
                              </span>{" "}
                              <button
                                style={{ ...buttonStyle, padding: "4px 8px" }}
                                onClick={() => clearSnapshot(tf)}
                              >
                                ×
                              </button>
                            </>
                          )}
                        </span>
                      );
                    })}
                  </div>
                  {snapshots.length > 0 && (
                    <p style={{ fontSize: 13, color: "#555", margin: "4px 0" }}>
                      {snapshots.length} snapshot
                      {snapshots.length > 1 ? "s" : ""} held — the next AI
                      call sends them with the live frame, highest
                      timeframe first.
                    </p>
                  )}
                </div>
              )}
            </div>
            <video
              ref={videoRef}
              autoPlay
              muted
              playsInline
              style={{
                width: "100%",
                maxHeight: 420,
                background: "#000",
                borderRadius: 6,
                marginTop: 12,
                display: liveActive ? "block" : "none",
              }}
            />
            <canvas ref={canvasRef} style={{ display: "none" }} />
            {liveActive && (
              <div style={{ marginTop: 12 }}>
                <StatusBanner
                  status={liveStatus ?? selected.state}
                  instruction={
                    liveSpoken ??
                    (latest
                      ? latest.instruction
                      : "Watching your shared chart…")
                  }
                  reasons={
                    liveStatus === "STOP_TRADING" ? liveReasons : null
                  }
                />
                <DataFirstPanel
                  dataFirst={liveDataFirst ?? undefined}
                  instrument={selected.instrument}
                />
                <p className="muted-note" style={{ margin: "10px 0 4px" }}>
                  Confidence: {liveConfidence ?? "—"}
                  {" · "}R:R 1:{liveRr ?? "—"}
                  {" · "}AI calls: {liveAiCalls}
                  {" · "}Next check:{" "}
                  {liveCountdownS === null
                    ? "— (waiting for a chart change)"
                    : liveCountdownS <= 0
                      ? "due now"
                      : `in ${liveCountdownS}s`}
                </p>
                {liveBias && liveBias.length > 0 && (
                  <p style={{ fontSize: 13, margin: "4px 0" }}>
                    <strong>Per-timeframe bias:</strong>{" "}
                    {liveBias
                      .map((b) => `${b.timeframe} ${b.bias}`)
                      .join(" · ")}
                  </p>
                )}
                {liveStatus && (
                  <p style={{ fontSize: 13, margin: "4px 0" }}>
                    Structure:{" "}
                    {liveStructure
                      ? `${liveStructure.source === "oanda" ? "OANDA candles" : "MT5 bridge candles"} · ${liveStructure.symbol} ${liveStructure.timeframe} · ${liveStructure.candle_count} bars · bias ${liveStructure.bias}`
                      : "screenshots only — set a bridge URL on the Broker tab to attach MT5 candles"}
                  </p>
                )}
                {handsFree && (
                  <p style={{ fontSize: 13, margin: "4px 0" }}>
                    Hands-free:{" "}
                    {voiceState === "listening"
                      ? "Listening…"
                      : voiceState === "speaking"
                        ? "Speaking…"
                        : voiceState === "unsupported"
                          ? "Unsupported in this browser."
                          : "Idle."}
                  </p>
                )}
              </div>
            )}
            <div
              style={{
                borderTop: "1px solid #ddd",
                paddingTop: 12,
                marginTop: 12,
              }}
            >
              <h4 style={{ marginTop: 0 }}>Session recording</h4>
              <p style={{ fontSize: 13, color: "#555" }}>
                Record the shared screen and your microphone to a .webm
                file, plus a text log of every AI instruction
                (timestamped) and the hands-free conversation. The
                recording does not capture the AI&apos;s synthetic voice
                — what it said is in the text log instead. Files are
                made in your browser and are never uploaded anywhere;
                download them before leaving this tab.
              </p>
              {!liveActive && (
                <p style={{ fontSize: 14 }}>
                  Start screen share above to record.
                </p>
              )}
              {liveActive && recordingState === "idle" && (
                <button
                  style={buttonStyle}
                  onClick={() => void startRecording()}
                >
                  ● Record
                </button>
              )}
              {recordingState === "recording" && (
                <div>
                  <p style={{ fontSize: 14, margin: "0 0 8px" }}>
                    ● RECORDING — {recordingElapsedS}s
                    {recordingMicDenied
                      ? " · microphone denied, video only"
                      : " · microphone on"}
                  </p>
                  <button style={buttonStyle} onClick={stopRecording}>
                    Stop recording
                  </button>
                </div>
              )}
              {recordingState === "stopped" && (
                <div>
                  <p style={{ fontSize: 14, margin: "0 0 8px" }}>
                    Recording stopped — {recordingElapsedS}s
                    {recordingMicDenied
                      ? " · microphone was denied, video only"
                      : " · with microphone"}
                    .
                  </p>
                  <button
                    style={{ ...buttonStyle, marginRight: 8 }}
                    onClick={downloadRecording}
                    disabled={!recordingBlob}
                  >
                    Download .webm
                  </button>
                  <button
                    style={buttonStyle}
                    disabled={!liveActive}
                    onClick={() => void startRecording()}
                  >
                    Record again
                  </button>
                </div>
              )}
              {recordingError && (
                <p style={{ color: "#b3261e" }}>{recordingError}</p>
              )}
              <div style={{ marginTop: 12 }}>
                <button
                  style={buttonStyle}
                  onClick={() => void downloadSessionLog()}
                >
                  Download session log (.txt)
                </button>{" "}
                <span style={{ fontSize: 13, color: "#555" }}>
                  {selected.instruction_log.length} instruction
                  {selected.instruction_log.length === 1 ? "" : "s"} ·{" "}
                  {conversationCount} conversation line
                  {conversationCount === 1 ? "" : "s"}
                </span>
              </div>
            </div>
          </div>

          {actionError && <p style={{ color: "#b3261e" }}>{actionError}</p>}

          {!selected.stopped && (
            <div
              style={{
                borderTop: "1px solid #ddd",
                paddingTop: 12,
                marginTop: 12,
              }}
            >
              <h4 style={{ marginTop: 0 }}>Send a tick</h4>
              <p style={{ fontSize: 13, color: "#555" }}>
                Leave the price blank to take it from the feed (the
                simulated feed steps forward one tick). Tick the entry
                conditions you can see on the chart right now; the loop
                re-evaluates from scratch on every tick.
              </p>
              <label style={labelStyle}>
                Price (blank = from feed)
                <input
                  style={inputStyle}
                  value={tickPrice}
                  onChange={(e) => setTickPrice(e.target.value)}
                  placeholder="1.08500"
                  inputMode="decimal"
                />
              </label>
              {entryConditions.length > 0 && (
                <div style={{ marginBottom: 12, fontSize: 14 }}>
                  Entry conditions observed:
                  {entryConditions.map((rule) => (
                    <label
                      key={rule}
                      style={{ display: "block", marginTop: 4 }}
                    >
                      <input
                        type="checkbox"
                        checked={!!tickConditions[rule]}
                        onChange={(e) =>
                          setTickConditions((prev) => ({
                            ...prev,
                            [rule]: e.target.checked,
                          }))
                        }
                      />{" "}
                      {rule}
                    </label>
                  ))}
                </div>
              )}
              <label style={labelStyle}>
                Direction this observation supports
                <select
                  style={inputStyle}
                  value={tickDirection}
                  onChange={(e) =>
                    setTickDirection(
                      e.target.value as "BUY" | "SELL" | "NONE" | ""
                    )
                  }
                >
                  <option value="">Not stated</option>
                  <option value="BUY">BUY</option>
                  <option value="SELL">SELL</option>
                  <option value="NONE">NONE — no setup</option>
                </select>
              </label>
              <div style={{ display: "flex", gap: 8 }}>
                <label style={{ ...labelStyle, flex: 1 }}>
                  Entry
                  <input
                    style={inputStyle}
                    value={tickEntry}
                    onChange={(e) => setTickEntry(e.target.value)}
                    inputMode="decimal"
                  />
                </label>
                <label style={{ ...labelStyle, flex: 1 }}>
                  Stop loss
                  <input
                    style={inputStyle}
                    value={tickStopLoss}
                    onChange={(e) => setTickStopLoss(e.target.value)}
                    inputMode="decimal"
                  />
                </label>
                <label style={{ ...labelStyle, flex: 1 }}>
                  Take profit
                  <input
                    style={inputStyle}
                    value={tickTakeProfit}
                    onChange={(e) => setTickTakeProfit(e.target.value)}
                    inputMode="decimal"
                  />
                </label>
              </div>
              <label style={labelStyle}>
                Higher-timeframe bias
                <select
                  style={inputStyle}
                  value={tickHtfBias}
                  onChange={(e) =>
                    setTickHtfBias(
                      e.target.value as
                        | "bullish"
                        | "bearish"
                        | "neutral"
                        | "conflicting"
                        | ""
                    )
                  }
                >
                  <option value="">Not stated</option>
                  <option value="bullish">Bullish</option>
                  <option value="bearish">Bearish</option>
                  <option value="neutral">Neutral</option>
                  <option value="conflicting">Conflicting</option>
                </select>
              </label>
              <label style={labelStyle}>
                Invalidation level (blank = stop loss)
                <input
                  style={inputStyle}
                  value={tickInvalidation}
                  onChange={(e) => setTickInvalidation(e.target.value)}
                  inputMode="decimal"
                />
              </label>
              <label style={labelStyle}>
                Or pull the observation from a screenshot analysis
                <select
                  style={inputStyle}
                  value={tickAnalysisId}
                  onChange={(e) => setTickAnalysisId(e.target.value)}
                >
                  <option value="">None — use the fields above</option>
                  {analyses.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.instrument} {a.timeframe} — {a.verdict} (
                      {a.created_at.slice(0, 16).replace("T", " ")})
                    </option>
                  ))}
                </select>
              </label>
              <button style={buttonStyle} onClick={sendTick} disabled={ticking}>
                {ticking ? "Ticking…" : "Send tick"}
              </button>
            </div>
          )}

          <details className="details-card">
            <summary>
              Instruction log ({selected.instruction_log.length})
            </summary>
            <div className="details-body">
            {selected.instruction_log.length === 0 && (
              <p style={{ fontSize: 14 }}>No instructions yet.</p>
            )}
            <ul style={{ fontSize: 13, paddingLeft: 18 }}>
              {[...selected.instruction_log].reverse().map((entry, i) => (
                <li key={`${entry.at}-${i}`} style={{ marginBottom: 6 }}>
                  <strong>{entry.state}</strong> — {entry.instruction}
                  <br />
                  <span style={{ color: "#555" }}>
                    Rule: {entry.rule}
                    {entry.reasons.length > 0 &&
                      ` · ${entry.reasons.join("; ")}`}
                  </span>
                </li>
              ))}
            </ul>
            </div>
          </details>
        </div>
      )}

      {loaded && sessions.length === 0 && !selected && (
        <p className="empty-state">No monitoring sessions yet. Start one above.</p>
      )}

      <NotificationsPanel />
    </div>
  );
}

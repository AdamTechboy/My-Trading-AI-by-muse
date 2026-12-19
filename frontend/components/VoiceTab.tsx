"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  audioBase64ToUrl,
  createVoiceSession,
  deleteVoiceSession,
  endVoiceSession,
  getVoiceSession,
  listMonitoringSessions,
  listVoiceSessions,
  sendVoiceCommand,
  sendVoiceTurn,
  speakText,
  type MonitoringSession,
  type VoiceSession,
} from "../lib/api";
import {
  browserVoiceDeps,
  isWebSpeechSupported,
  readHandsFreeEnabled,
  VoiceChatController,
  writeHandsFreeEnabled,
  type VoiceChatState,
} from "../lib/voice-chat";

const buttonStyle: React.CSSProperties = {
  padding: "8px 14px",
  fontSize: 14,
  cursor: "pointer",
};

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

const QUICK_COMMANDS = [
  "What are you seeing?",
  "Why no trade?",
  "What are you waiting for?",
  "Explain the setup",
];

const VOICE_NOT_CONFIGURED =
  "Voice is not configured on the backend yet — the backend needs " +
  "OPENAI_API_KEY (the same key as chart vision). No transcript was " +
  "fabricated; set the key on the backend and restart it.";

function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 503) return VOICE_NOT_CONFIGURED;
    return err.message;
  }
  return err instanceof Error ? err.message : "Voice request failed.";
}

export default function VoiceTab() {
  const [session, setSession] = useState<VoiceSession | null>(null);
  const [pastSessions, setPastSessions] = useState<VoiceSession[]>([]);
  const [monitoringSessions, setMonitoringSessions] = useState<
    MonitoringSession[]
  >([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Start-session form.
  const [monitoringSessionId, setMonitoringSessionId] = useState("");
  const [recordingEnabled, setRecordingEnabled] = useState(false);
  const [starting, setStarting] = useState(false);

  // Push-to-talk.
  const [recording, setRecording] = useState(false);
  const [sending, setSending] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);

  // Reply audio.
  const [replyUrl, setReplyUrl] = useState<string | null>(null);
  const [replyText, setReplyText] = useState<string | null>(null);
  const [speaking, setSpeaking] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  // Hands-free voice (Feature 9): browser speech recognition +
  // synthesis, alongside the hold-to-talk server voice above. One
  // mode for the whole app — the flag lives in localStorage so the
  // Monitoring tab speaks instructions too. While hands-free is on,
  // the hold-to-talk button and "Speak this instruction" are
  // disabled: the microphone would hear the app's own server audio.
  const [handsFree, setHandsFree] = useState(false);
  const [handsFreeSupported, setHandsFreeSupported] = useState(false);
  const [voiceState, setVoiceState] = useState<VoiceChatState>("idle");
  const [voiceInterim, setVoiceInterim] = useState("");
  const [handsFreeError, setHandsFreeError] = useState<string | null>(null);
  const voiceChatRef = useRef<VoiceChatController | null>(null);
  const sessionRef = useRef<VoiceSession | null>(null);

  // The controller's callbacks close over refs, never over stale
  // state: the session can change while hands-free is listening.
  useEffect(() => {
    sessionRef.current = session;
  }, [session]);

  useEffect(() => {
    setHandsFreeSupported(isWebSpeechSupported());
    setHandsFree(readHandsFreeEnabled());
  }, []);

  const sendHandsFreeCommand = useCallback(async (text: string) => {
    const current = sessionRef.current;
    const controller = voiceChatRef.current;
    if (!current || current.status !== "active") {
      controller?.speak(
        "Start a voice session first — then talk to me.",
      );
      return;
    }
    setSending(true);
    setError(null);
    try {
      // Same grounded command path as the quick commands: the
      // backend answers from live state, and risk-increasing
      // commands are refused there. The reply is spoken by the
      // browser (1-4 short sentences) instead of the server audio.
      const resp = await sendVoiceCommand(current.id, text);
      setSession(resp.session);
      setReplyText(resp.reply_text);
      setReplyUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return null;
      });
      voiceChatRef.current?.speak(resp.reply_text);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSending(false);
    }
  }, []);

  const handleCheckNow = useCallback(() => {
    const current = sessionRef.current;
    if (!current || current.status !== "active") {
      voiceChatRef.current?.speak(
        "Start a voice session first — then say check now and I'll " +
          "tell you what I'm seeing.",
      );
      return;
    }
    // This tab has no chart to analyse: "check now" here is an
    // immediate status check through the grounded command handler.
    // (On the Monitoring tab it forces a real AI analysis call.)
    void sendHandsFreeCommand("What are you seeing?");
  }, [sendHandsFreeCommand]);

  useEffect(() => {
    if (!handsFree || !handsFreeSupported) return;
    const controller = new VoiceChatController(
      browserVoiceDeps(),
      {
        onCommand: (text) => {
          void sendHandsFreeCommand(text);
        },
        onCheckNow: () => {
          handleCheckNow();
        },
        onStateChange: (state) => setVoiceState(state),
        onInterim: (text) => setVoiceInterim(text),
        onError: (message) => setHandsFreeError(message),
      },
    );
    voiceChatRef.current = controller;
    controller.start();
    return () => {
      controller.stop();
      voiceChatRef.current = null;
    };
  }, [handsFree, handsFreeSupported, sendHandsFreeCommand, handleCheckNow]);

  // Stop hands-free when the tab unmounts (tab switch / logout).
  useEffect(() => {
    return () => {
      voiceChatRef.current?.stop();
      voiceChatRef.current = null;
    };
  }, []);

  const toggleHandsFree = (enabled: boolean) => {
    writeHandsFreeEnabled(enabled);
    setHandsFree(enabled);
    setHandsFreeError(null);
    if (!enabled) setVoiceInterim("");
  };

  const refreshPast = useCallback(async () => {
    try {
      setPastSessions(await listVoiceSessions(10));
    } catch {
      // Past sessions are a nicety; the current session still works.
    }
  }, []);

  useEffect(() => {
    listMonitoringSessions().then(setMonitoringSessions).catch(() => {});
    refreshPast().finally(() => setLoaded(true));
  }, [refreshPast]);

  useEffect(() => {
    return () => {
      if (replyUrl) URL.revokeObjectURL(replyUrl);
      streamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, [replyUrl]);

  const startSession = async () => {
    setStarting(true);
    setError(null);
    try {
      const created = await createVoiceSession({
        monitoring_session_id: monitoringSessionId || null,
        recording_enabled: recordingEnabled,
        mode: "push_to_talk",
      });
      setSession(created);
      setReplyUrl(null);
      setReplyText(null);
      refreshPast();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setStarting(false);
    }
  };

  const endSession = async () => {
    if (!session) return;
    setError(null);
    try {
      const ended = await endVoiceSession(session.id);
      setSession(ended);
      refreshPast();
    } catch (err) {
      setError(describeError(err));
    }
  };

  const removeSession = async () => {
    if (!session) return;
    if (
      !window.confirm(
        "Delete this voice session? The transcript, the recordings and " +
          "the journal link are deleted. Journal entries themselves stay."
      )
    )
      return;
    setError(null);
    try {
      await deleteVoiceSession(session.id);
      setSession(null);
      setReplyUrl(null);
      setReplyText(null);
      refreshPast();
    } catch (err) {
      setError(describeError(err));
    }
  };

  const openSession = async (id: string) => {
    setError(null);
    try {
      setSession(await getVoiceSession(id));
      setReplyUrl(null);
      setReplyText(null);
    } catch (err) {
      setError(describeError(err));
    }
  };

  const playReply = useCallback((base64: string, contentType: string) => {
    const url = audioBase64ToUrl(base64, contentType);
    setReplyUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return url;
    });
    // Auto-play is best-effort: browsers may block it after the async
    // round-trip, so the player controls below always stay available.
    requestAnimationFrame(() => {
      audioRef.current?.play().catch(() => {});
    });
  }, []);

  const handleTurnResponse = useCallback(
    (resp: {
      reply_text: string;
      reply_audio_base64: string;
      audio_content_type: string;
      session: VoiceSession;
    }) => {
      setSession(resp.session);
      setReplyText(resp.reply_text);
      playReply(resp.reply_audio_base64, resp.audio_content_type);
    },
    [playReply]
  );

  const sendCommand = async (text: string) => {
    if (!session || session.status !== "active") return;
    setSending(true);
    setError(null);
    try {
      const resp = await sendVoiceCommand(session.id, text);
      handleTurnResponse(resp);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSending(false);
    }
  };

  const startRecording = async () => {
    if (!session || session.status !== "active" || recording) return;
    setError(null);
    if (
      typeof MediaRecorder === "undefined" ||
      !navigator.mediaDevices?.getUserMedia
    ) {
      setError(
        "This browser cannot record audio (MediaRecorder is unavailable). " +
          "Use the quick-command buttons below instead — they send the " +
          "same commands as text."
      );
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: true,
      });
      streamRef.current = stream;
      const mimeType = MediaRecorder.isTypeSupported(
        "audio/webm;codecs=opus"
      )
        ? "audio/webm;codecs=opus"
        : undefined;
      const recorder = new MediaRecorder(
        stream,
        mimeType ? { mimeType } : undefined
      );
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
        const blob = new Blob(chunksRef.current, {
          type: recorder.mimeType || "audio/webm",
        });
        if (blob.size === 0) {
          setError("Nothing was recorded — hold the button while you speak.");
          return;
        }
        setSending(true);
        try {
          const resp = await sendVoiceTurn(session.id, blob);
          handleTurnResponse(resp);
        } catch (err) {
          setError(describeError(err));
        } finally {
          setSending(false);
        }
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setRecording(true);
    } catch (err) {
      setError(
        err instanceof Error && err.name === "NotAllowedError"
          ? "Microphone access was denied. Allow the microphone in the " +
              "browser, or use the quick-command buttons below."
          : describeError(err)
      );
    }
  };

  const stopRecording = () => {
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    }
    setRecording(false);
  };

  const speakTurn = async (text: string) => {
    setSpeaking(text);
    setError(null);
    try {
      const resp = await speakText(text);
      setReplyText(text);
      playReply(resp.audio_base64, resp.audio_content_type);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSpeaking(null);
    }
  };

  const active = session !== null && session.status === "active";

  return (
    <div>
      <details className="details-card">
        <summary>How voice works</summary>
        <div className="details-body">
      <p>
        Talk to the loop while you watch the market: hold the button,
        ask what it is seeing, and it answers out loud. The answer
        comes from live state — the linked monitoring session, its
        plan and its trade plan — not from a free-form model. The
        transcript is always shown below: voice is never the only
        record of an instruction. Full live voice (WebRTC) is a later
        phase; this is push-to-talk recording plus provider
        speech-to-text / text-to-speech. Hands-free mode (below)
        listens continuously in Chrome or Edge and speaks every reply
        in the browser — say “check now” for an immediate status
        check.
      </p>
        </div>
      </details>

      {!loaded && <p className="loading-note">Loading voice…</p>}
      {error && <p className="alert alert-error" role="alert">{error}</p>}

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Hands-free voice</h3>
        {handsFreeSupported ? (
          <>
            <label style={{ display: "block", fontSize: 14 }}>
              <input
                type="checkbox"
                checked={handsFree}
                onChange={(e) => toggleHandsFree(e.target.checked)}
              />{" "}
              Hands-free voice — browser speech recognition + synthesis.
              Replies are spoken in 1–4 short sentences.
            </label>
            <p style={{ fontSize: 13, color: "#555", margin: "8px 0 0" }}>
              {handsFree
                ? voiceState === "listening"
                  ? `Listening…${voiceInterim ? ` — heard: “${voiceInterim}”` : ""}`
                  : voiceState === "speaking"
                    ? "Speaking…"
                    : voiceState === "unsupported"
                      ? "Unsupported in this browser."
                      : "Idle."
                : "Off — turn it on to talk without holding a button."}
            </p>
            {handsFree && (
              <p style={{ fontSize: 13, color: "#555", margin: "8px 0 0" }}>
                While hands-free is on, hold-to-talk and “Speak this
                instruction” are off — the microphone would hear the
                app’s own voice. Say what you need instead; “check
                now” asks for an immediate status check. The same
                switch also makes the Monitoring tab speak every new
                instruction while you share your chart.
              </p>
            )}
            {handsFreeError && (
              <p style={{ color: "#b3261e", fontSize: 14 }}>
                {handsFreeError}
              </p>
            )}
          </>
        ) : (
          <p style={{ fontSize: 14, margin: 0 }}>
            Hands-free voice needs Chrome or Edge — this browser has
            no Web Speech API. Hold-to-talk and the quick commands
            below still work.
          </p>
        )}
      </div>

      {!session && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <h3 style={{ marginTop: 0 }}>Start a voice session</h3>
          <label style={labelStyle}>
            Linked monitoring session (optional — voice commands are
            answered from its live state)
            <select
              style={inputStyle}
              value={monitoringSessionId}
              onChange={(e) => setMonitoringSessionId(e.target.value)}
            >
              <option value="">None — general commands only</option>
              {monitoringSessions.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.instrument} {s.timeframe} — {s.state}
                  {s.stopped ? " (stopped)" : ""}
                </option>
              ))}
            </select>
          </label>
          <label
            style={{
              display: "block",
              marginBottom: 12,
              fontSize: 14,
            }}
          >
            <input
              type="checkbox"
              checked={recordingEnabled}
              onChange={(e) => setRecordingEnabled(e.target.checked)}
            />{" "}
            Record audio (opt-in). Off by default: the transcript is
            always kept, audio files are stored only when this is on.
            Audio files are local files; the transcript lives in Postgres.
          </label>
          <button type="button" className="btn-primary" onClick={startSession} disabled={starting}>
            {starting ? "Starting…" : "Start voice session"}
          </button>
        </div>
      )}

      {session && (
        <div
          style={{
            border: "1px solid #ccc",
            borderRadius: 8,
            padding: 16,
            marginBottom: 20,
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 8,
              flexWrap: "wrap",
            }}
          >
            <h3 style={{ margin: 0 }}>
              Voice session {session.id.slice(0, 8)} — {session.status}
            </h3>
            {/* Recording indicator: always visible while a session is open. */}
            <span
              style={{
                padding: "4px 10px",
                borderRadius: 4,
                fontSize: 13,
                fontWeight: 700,
                background: session.recording_enabled
                  ? "#fce8e6"
                  : "#f1f3f4",
                color: session.recording_enabled ? "#b3261e" : "#5f6368",
                border: session.recording_enabled
                  ? "1px solid #d93025"
                  : "1px solid #5f6368",
              }}
            >
              {session.recording_enabled
                ? "● RECORDING ON"
                : "○ Recording off"}
            </span>
          </div>
          <p style={{ fontSize: 13, color: "#555" }}>
            {session.monitoring_session_id
              ? `Linked to monitoring session ${session.monitoring_session_id}`
              : "No monitoring session linked — link one when you start the next session."}
            {" · "}Mode: {session.mode}
          </p>

          {active && (
            <>
              <button
                className={recording ? "btn-danger btn-block" : "btn-primary btn-block"}
                style={{ minHeight: 72, fontSize: 18 }}
                onMouseDown={startRecording}
                onMouseUp={stopRecording}
                onMouseLeave={stopRecording}
                onTouchStart={startRecording}
                onTouchEnd={stopRecording}
                disabled={sending || handsFree}
                title={
                  handsFree
                    ? "Off while hands-free is on — say what you need instead"
                    : undefined
                }
              >
                {recording
                  ? "● Recording… release to send"
                  : sending
                    ? "Sending…"
                    : "Hold to talk"}
              </button>
              <p style={{ fontSize: 13, color: "#555" }}>
                {handsFree
                  ? "Hold to talk is off while hands-free is on — just speak, the app is listening."
                  : "Hold the button, speak, release to send. The transcript and the spoken reply appear below."}
              </p>

              <div style={{ marginBottom: 12 }}>
                <strong style={{ fontSize: 14 }}>Quick commands:</strong>
                <div
                  style={{
                    display: "flex",
                    gap: 8,
                    flexWrap: "wrap",
                    marginTop: 8,
                  }}
                >
                  {QUICK_COMMANDS.map((cmd) => (
                    <button
                      key={cmd}
                      style={buttonStyle}
                      onClick={() => sendCommand(cmd)}
                      disabled={sending}
                    >
                      {cmd}
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}

          {replyUrl && replyText && (
            <div
              style={{
                background: "#f8f9fa",
                border: "1px solid #ddd",
                borderRadius: 6,
                padding: 12,
                marginBottom: 12,
              }}
            >
              <strong>Latest reply:</strong> {replyText}
              <audio
                ref={audioRef}
                src={replyUrl}
                controls
                style={{ display: "block", marginTop: 8, width: "100%" }}
              />
            </div>
          )}

          <h4 style={{ marginTop: 0 }}>Transcript</h4>
          {session.turns.length === 0 && (
            <p style={{ fontSize: 14 }}>
              No turns yet — hold to talk, or send a quick command.
            </p>
          )}
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {session.turns.map((turn, i) => (
              <li
                key={`${turn.at}-${i}`}
                style={{
                  background:
                    turn.speaker === "trader" ? "#e8f0fe" : "#e6f4ea",
                  borderRadius: 6,
                  padding: 10,
                  marginBottom: 8,
                  fontSize: 14,
                }}
              >
                <strong>
                  {turn.speaker === "trader" ? "You" : "Assistant"}
                </strong>
                : {turn.text}
                {turn.speaker === "assistant" && (
                  <button
                    style={{
                      ...buttonStyle,
                      marginLeft: 8,
                      padding: "4px 8px",
                      fontSize: 12,
                    }}
                    onClick={() => speakTurn(turn.text)}
                    disabled={speaking !== null || handsFree}
                    title={
                      handsFree
                        ? "Off while hands-free is on — replies are already spoken"
                        : undefined
                    }
                  >
                    {speaking === turn.text
                      ? "Speaking…"
                      : "Speak this instruction"}
                  </button>
                )}
              </li>
            ))}
          </ul>

          <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
            {session.status === "active" && (
              <button style={buttonStyle} onClick={endSession}>
                End session
              </button>
            )}
            <button type="button" className="btn-danger" onClick={removeSession}>
              Delete session
            </button>
          </div>
        </div>
      )}

      {pastSessions.length > 0 && (
        <div>
          <details className="details-card">
            <summary>Past voice sessions</summary>
            <div className="details-body">
          {pastSessions
            .filter((s) => s.id !== session?.id)
            .map((s) => (
              <button
                key={s.id}
                style={{
                  ...buttonStyle,
                  marginRight: 8,
                  marginBottom: 8,
                }}
                onClick={() => openSession(s.id)}
              >
                {s.id.slice(0, 8)} — {s.status} ({s.turns.length / 2}{" "}
                turns)
              </button>
            ))}
            </div>
          </details>
        </div>
      )}
    </div>
  );
}

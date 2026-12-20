"use client";
// Phase R5 split: presentational panels extracted from
// MonitoringTab. State/handlers stay in MonitoringTab and arrive
// via ctx so the session state machine is never duplicated.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { formatPrice } from "../../lib/price-format";
import { StatusBadge, StatusBanner, StickyStatusBar } from "../StatusBanner";
import { DataFirstPanel } from "../DataFirstPanel";
import { eventTypeLabel, workerStatusLabel } from "../../lib/session-events";
import { declineMonitoringEntry, resetMonitoringSession, stopMonitoringSession } from "../../lib/api";
import { otherTimeframes, snapshotAgeSeconds } from "../../lib/multi-timeframe";

const inputStyle: React.CSSProperties = { width: "100%", padding: "8px", boxSizing: "border-box", fontSize: 15 };
const labelStyle: React.CSSProperties = { display: "block", marginBottom: 12, fontSize: 14 };
const buttonStyle: React.CSSProperties = { padding: "8px 14px", fontSize: 14, cursor: "pointer" };

export function CapturePanel({ ctx }: { ctx: any }) {
  const { buttonStyle, canvas, canvasRef, captureSnapshot, changed, clearSnapshot, handsFree, handsFreeError, handsFreeSupported, inputStyle, instrument, labelStyle, latest, liveActive, liveAiCalls, liveBias, liveConfidence, liveCountdownS, liveDataFirst, liveError, liveNote, liveReasons, liveRr, liveSpoken, liveStatus, liveStructure, liveTimeframe, liveTransport, now, open, plan, planTimeframes, selected, sessionEvents, setLiveTimeframe, snap, snapshots, startLiveShare, stopLiveShare, timeframe, toggleHandsFree, tone, video, videoRef, voiceState } = ctx;
  return (
    <>
      <div className="card" style={{ display: "grid", gap: 14 }}>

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
                  {planTimeframes().map((tf: any) => (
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
                    ).map((tf: any) => {
                      const snap = snapshots.find(
                        (s: any) => s.timeframe === tf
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
                      .map((b: any) => `${b.timeframe} ${b.bias}`)
                      .join(" · ")}
                  </p>
                )}
                {liveStatus && (
                  <p style={{ fontSize: 13, margin: "4px 0" }}>
                    Structure:{" "}
                    {liveStructure
                      ? `${liveStructure.source === "oanda" ? "OANDA candles" : "MT5 bridge candles"} · ${liveStructure.symbol} ${liveStructure.timeframe} · ${liveStructure.candle_count} bars · bias ${liveStructure.bias}`
                      : "screenshots only — set a bridge URL on the Settings to attach MT5 candles"}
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
          </div>
      </div>
    </>
  );
}

export function RecordTickPanel({ ctx }: { ctx: any }) {
  const { actionError, analyses, buttonStyle, conditions, conversation, conversationCount, downloadRecording, downloadSessionLog, entryConditions, file, id, inputStyle, instrument, labelStyle, liveActive, loaded, now, price, recordingBlob, recordingElapsedS, recordingError, recordingMicDenied, recordingState, selected, sendTick, session, sessions, setTickAnalysisId, setTickConditions, setTickDirection, setTickEntry, setTickHtfBias, setTickInvalidation, setTickPrice, setTickStopLoss, setTickTakeProfit, startRecording, stopRecording, text, tick, tickAnalysisId, tickConditions, tickDirection, tickEntry, tickHtfBias, tickInvalidation, tickPrice, tickStopLoss, tickTakeProfit, ticking, timeframe, video } = ctx;
  return (
    <>
      <div className="card" style={{ display: "grid", gap: 14 }}>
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
                  {entryConditions.map((rule: any) => (
                    <label
                      key={rule}
                      style={{ display: "block", marginTop: 4 }}
                    >
                      <input
                        type="checkbox"
                        checked={!!tickConditions[rule]}
                        onChange={(e) =>
                          setTickConditions((prev: any) => ({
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
                  {analyses.map((a: any) => (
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
      {loaded && sessions.length === 0 && !selected && (
        <p className="empty-state">No monitoring sessions yet. Start one above.</p>
      )}
    </>
  );
}

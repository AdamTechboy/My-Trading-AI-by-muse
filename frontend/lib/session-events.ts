// Phase R3 — server-side session worker: browser viewer logic.
//
// The server worker advances sessions tab-closed and pushes market
// events + live state over SSE (GET /monitoring/sessions/{id}/events
// through the first-party /api proxy; EventSource sends same-origin
// cookies). This module is the pure, testable half: event merging
// (dedupe by server seq), worker-status labels, the polling fallback
// decision when SSE fails, and frame idempotency keys. The component
// owns the EventSource itself.
//
// Capture no longer drives monitoring: the screen-share timer only
// decides when to submit a frame to the one idempotent
// POST /monitoring/sessions/{id}/frame. Session state itself comes
// from the server (SSE, or polling fallback), so reload resumes
// exactly where the worker left the session.

export interface SessionEvent {
  seq: number;
  session_id?: string;
  type: string;
  instrument: string;
  timeframe: string;
  at: string;
  price: number | null;
  reason: string;
  qualifying: boolean;
  details?: Record<string, unknown>;
}

import type { StructureFacts } from "./chart-overlays";

export interface WorkerStatus {
  status?: string;
  reason?: string;
  updated_at?: string;
  interval_seconds?: number;
  candle_source?: string;
  last_analysis_id?: string;
  last_analysis_status?: string;
  pending_events?: string[];
  // Phase R6: last measured structure (exact candles included),
  // persisted by the worker so the chart survives tab closure.
  structure?: StructureFacts | null;
  // Phase R4: last worker analysis reliability summary.
  last_data_first?: {
    mode?: string;
    banner?: string | null;
    conflicts?: number;
  };
}

/** Merge incoming events into the feed, deduped by seq, capped. */
export function mergeEvents(
  existing: SessionEvent[],
  incoming: SessionEvent[],
  cap = 50
): SessionEvent[] {
  const bySeq = new Map<number, SessionEvent>();
  for (const event of [...existing, ...incoming]) {
    if (typeof event?.seq === "number") bySeq.set(event.seq, event);
  }
  return [...bySeq.values()]
    .sort((a, b) => a.seq - b.seq)
    .slice(-cap);
}

/** Parse one SSE data payload; null when it is not our JSON shape. */
export function parseSseData(raw: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
    return null;
  } catch {
    return null;
  }
}

const WORKER_LABELS: Record<string, string> = {
  watching: "Worker watching (server-side)",
  analysed: "Worker analysed a market event",
  managing: "Worker managing open trade (server-side)",
  blocked: "Worker blocked — WAIT",
  throttled: "Worker throttled — burst pending",
  waiting_no_feed: "Worker waiting — no server candle feed",
  waiting_insufficient_candles: "Worker waiting — too few closed candles",
  wait_provider_backoff: "WAIT — analysis provider unavailable (backoff)",
  wait_cost_cap: "WAIT — daily AI cost cap reached",
  wait_no_provider: "WAIT — no analysis provider configured",
  plan_missing: "Worker error — plan missing",
};

/** Human label for the worker status block; never invents a state. */
export function workerStatusLabel(worker: WorkerStatus | null | undefined): string {
  if (!worker || !worker.status) {
    return "Worker status unknown yet — server has not reported";
  }
  return WORKER_LABELS[worker.status] ?? `Worker: ${worker.status}`;
}

export type LiveTransport = "sse" | "polling" | "connecting";

/**
 * Transport decision: SSE is primary. On SSE error the viewer falls
 * back to polling the session (state still server-driven); a later
 * successful SSE open returns to SSE. Polling never drives ticks —
 * it only reads server state.
 */
export function nextTransport(
  current: LiveTransport,
  event: "sse_open" | "sse_error" | "start"
): LiveTransport {
  if (event === "sse_open") return "sse";
  if (event === "sse_error") return "polling";
  return current === "sse" ? "sse" : "connecting";
}

export const POLLING_FALLBACK_MS = 5000;

/**
 * Idempotency key for one captured frame: client timestamp + a
 * per-capture counter + frame size. A retry of the SAME submission
 * reuses the key the caller kept; a new capture gets a new key.
 * The server also hashes the frame bytes.
 */
export function frameIdempotencyKey(
  clientTimestampMs: number,
  counter: number,
  frameBytes: number
): string {
  return `frame-${clientTimestampMs}-${counter}-${frameBytes}`;
}

export function eventTypeLabel(type: string): string {
  return type.replace(/_/g, " ");
}

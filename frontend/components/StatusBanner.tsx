"use client";

// Shared semantic status presentation (frontend redesign).
//
// One mapping from every backend status/state/verdict string to a
// labelled, colour-coded banner. Colour NEVER carries the meaning
// alone: the text label (BUY / SELL / WAIT / GET READY / STOP
// TRADING / HOLD / MOVE STOP / TAKE PARTIAL / EXIT) is always shown,
// large, with the spoken instruction directly under it.
//
// This file only presents strings the backend already produced. It
// computes no risk numbers and changes no behaviour.

export type StatusKind =
  | "buy"
  | "sell"
  | "wait"
  | "ready"
  | "stop"
  | "hold"
  | "move-sl"
  | "partial"
  | "exit";

const STATUS_KIND: Record<string, StatusKind> = {
  // Structured AI status (Feature 3)
  ENTER_BUY: "buy",
  ENTER_SELL: "sell",
  GET_READY: "ready",
  WAIT: "wait",
  NO_SETUP: "wait",
  STOP_TRADING: "stop",
  HOLD: "hold",
  MOVE_SL: "move-sl",
  TAKE_PARTIAL: "partial",
  EXIT: "exit",
  // Analyse verdicts
  BUY: "buy",
  SELL: "sell",
  "NO TRADE": "wait",
  // Monitoring session states
  CONFIRMATION: "ready",
  WAITING: "wait",
  WATCHING: "hold",
  IDLE: "hold",
  IN_TRADE: "hold",
  MANAGING: "move-sl",
  EXITED: "exit",
};

const STATUS_LABEL: Record<string, string> = {
  ENTER_BUY: "BUY",
  ENTER_SELL: "SELL",
  GET_READY: "GET READY",
  NO_SETUP: "WAIT — NO SETUP",
  STOP_TRADING: "STOP TRADING",
  MOVE_SL: "MOVE STOP",
  TAKE_PARTIAL: "TAKE PARTIAL",
  CONFIRMATION: "GET READY",
  WAITING: "WAIT",
  IN_TRADE: "IN TRADE — HOLD",
  MANAGING: "MANAGING",
};

export function statusKind(status: string | null | undefined): StatusKind {
  if (!status) return "hold";
  return STATUS_KIND[status] ?? "hold";
}

export function statusLabel(status: string | null | undefined): string {
  if (!status) return "—";
  return STATUS_LABEL[status] ?? status.replaceAll("_", " ");
}

/** Full-width instruction banner: label, instruction, guard reasons. */
export function StatusBanner({
  status,
  instruction,
  reasons,
}: {
  status: string;
  instruction?: string | null;
  reasons?: string[] | null;
}) {
  const kind = statusKind(status);
  return (
    <div className={`status-banner status-${kind}`} role="status">
      <span className="status-label">{statusLabel(status)}</span>
      {instruction && (
        <span className="status-instruction">{instruction}</span>
      )}
      {reasons && reasons.length > 0 && (
        <ul className="status-reasons">
          {reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Sticky compact bar that keeps the live instruction on screen. */
export function StickyStatusBar({
  status,
  text,
}: {
  status: string;
  text?: string | null;
}) {
  const kind = statusKind(status);
  return (
    <div className={`sticky-status is-${kind}`} role="status">
      <span className="sticky-status-label">{statusLabel(status)}</span>
      {text && <span className="sticky-status-text">{text}</span>}
    </div>
  );
}

/** Small labelled badge for lists and rows. */
export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`badge badge-${statusKind(status)}`}>
      {statusLabel(status)}
    </span>
  );
}

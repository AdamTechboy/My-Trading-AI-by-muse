"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type Notification,
} from "../lib/api";

const buttonStyle: React.CSSProperties = {
  padding: "6px 10px",
  fontSize: 13,
  cursor: "pointer",
};

const TYPE_STYLE: Record<string, React.CSSProperties> = {
  confirmation: { background: "#e6f4ea", border: "1px solid #188038" },
  management: { background: "#fef7e0", border: "1px solid #f9ab00" },
  exit: { background: "#fce8e6", border: "1px solid #d93025" },
  analysis: { background: "#e8f0fe", border: "1px solid #1a73e8" },
};

export default function NotificationsPanel() {
  const [items, setItems] = useState<Notification[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [acting, setActing] = useState(false);

  const load = useCallback(async () => {
    try {
      const listed = await listNotifications(unreadOnly);
      setItems(listed);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load notifications.");
    } finally {
      setLoaded(true);
    }
  }, [unreadOnly]);

  useEffect(() => {
    load();
  }, [load]);

  const markRead = async (id: string) => {
    setActing(true);
    try {
      const updated = await markNotificationRead(id);
      setItems((prev) => prev.map((n) => (n.id === id ? updated : n)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not mark as read.");
    } finally {
      setActing(false);
    }
  };

  const markAllRead = async () => {
    setActing(true);
    try {
      await markAllNotificationsRead();
      setItems((prev) => prev.map((n) => ({ ...n, read: true })));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not mark all as read.");
    } finally {
      setActing(false);
    }
  };

  const unreadCount = items.filter((n) => !n.read).length;

  return (
    <div
      style={{
        borderTop: "1px solid #ddd",
        marginTop: 16,
        paddingTop: 12,
      }}
    >
      <h4 style={{ marginTop: 0 }}>
        Notifications
        {unreadCount > 0 && ` (${unreadCount} unread)`}
      </h4>
      <p style={{ fontSize: 13, color: "#555" }}>
        Confirmations, management instructions, exits and analysis
        verdicts — newest first. A plain “hold” tick is not a
        notification.
      </p>

      <div style={{ marginBottom: 12, display: "flex", gap: 8 }}>
        <button
          style={buttonStyle}
          onClick={() => setUnreadOnly((v) => !v)}
        >
          {unreadOnly ? "Show all" : "Unread only"}
        </button>
        <button style={buttonStyle} onClick={load} disabled={acting}>
          Refresh
        </button>
        <button
          style={buttonStyle}
          onClick={markAllRead}
          disabled={acting || unreadCount === 0}
        >
          Mark all read
        </button>
      </div>

      {!loaded && <p style={{ fontSize: 14 }}>Loading notifications…</p>}
      {error && <p style={{ color: "#b3261e" }}>{error}</p>}
      {loaded && items.length === 0 && (
        <p style={{ fontSize: 14 }}>No notifications yet.</p>
      )}

      <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {items.map((n) => (
          <li
            key={n.id}
            style={{
              ...TYPE_STYLE[n.type],
              borderRadius: 6,
              padding: 12,
              marginBottom: 8,
              opacity: n.read ? 0.75 : 1,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
              <strong style={{ fontSize: 14 }}>{n.title}</strong>
              <span style={{ fontSize: 12, color: "#555", whiteSpace: "nowrap" }}>
                {n.type}
                {n.read ? " · read" : " · unread"}
              </span>
            </div>
            <p style={{ fontSize: 13, margin: "6px 0" }}>{n.body}</p>
            <p style={{ fontSize: 12, color: "#555", margin: "0 0 8px" }}>
              {n.created_at.slice(0, 16).replace("T", " ")}
              {n.monitoring_session_id &&
                ` · Session: ${n.monitoring_session_id}`}
              {n.trade_plan_id && ` · Plan: ${n.trade_plan_id}`}
              {n.analysis_id && ` · Analysis: ${n.analysis_id}`}
            </p>
            {!n.read && (
              <button
                style={buttonStyle}
                onClick={() => markRead(n.id)}
                disabled={acting}
              >
                Mark read
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

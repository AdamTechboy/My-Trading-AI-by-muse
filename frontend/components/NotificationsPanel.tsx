"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type Notification,
} from "../lib/api";

const TYPE_LABEL: Record<string, string> = {
  confirmation: "Confirmation",
  management: "Management",
  exit: "Exit",
  analysis: "Analysis",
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
    <section className="card notifications-surface" aria-label="Notifications">
      <div>
        <h3 style={{ marginTop: 0 }}>
          Notifications
          {unreadCount > 0 && (
            <>
              {" "}
              <span className="badge badge-ready">
                {unreadCount} unread
              </span>
            </>
          )}
        </h3>
        <p className="muted-note">
          Confirmations, management instructions, exits and analysis
          verdicts — newest first. A plain “hold” tick is not a
          notification.
        </p>
      </div>

      <div className="btn-row">
        <button
          type="button"
          aria-pressed={unreadOnly}
          onClick={() => setUnreadOnly((v) => !v)}
        >
          {unreadOnly ? "Show all" : "Unread only"}
        </button>
        <button type="button" onClick={load} disabled={acting}>
          Refresh
        </button>
        <button
          type="button"
          onClick={markAllRead}
          disabled={acting || unreadCount === 0}
        >
          Mark all read
        </button>
      </div>

      {!loaded && <p className="loading-note">Loading notifications…</p>}
      {error && (
        <p className="alert alert-error" role="alert">
          {error}
        </p>
      )}
      {loaded && items.length === 0 && (
        <p className="empty-state">No notifications yet.</p>
      )}

      <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 10 }}>
        {items.map((n) => (
          <li
            key={n.id}
            className={`notif-item notif-${n.type} ${n.read ? "is-read" : "is-unread"}`}
          >
            <div className="notif-head">
              <strong className="notif-title">{n.title}</strong>
              <span className="badge">
                {TYPE_LABEL[n.type] ?? n.type}
                {n.read ? " · read" : " · unread"}
              </span>
            </div>
            <p className="notif-body">{n.body}</p>
            <p className="notif-meta">
              {n.created_at.slice(0, 16).replace("T", " ")}
              {n.monitoring_session_id &&
                ` · Session: ${n.monitoring_session_id}`}
              {n.trade_plan_id && ` · Plan: ${n.trade_plan_id}`}
              {n.analysis_id && ` · Analysis: ${n.analysis_id}`}
            </p>
            {!n.read && (
              <button
                type="button"
                onClick={() => markRead(n.id)}
                disabled={acting}
              >
                Mark read
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

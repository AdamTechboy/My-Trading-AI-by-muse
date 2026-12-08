"""Notifications (Phase 5).

In-app notifications for the events that matter while the trader is
not looking at the screen: a monitoring loop issuing a CONFIRMATION,
a management instruction, an EXITED outcome, and a chart analysis
verdict. Notifications are in-app by default. An optional webhook
(``NOTIFY_WEBHOOK_URL``) can forward them elsewhere — a failed
webhook delivery is logged and never breaks the request that
produced the notification.
"""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger("trading_ai.notifications")

DEFAULT_WEBHOOK_TIMEOUT_SECONDS = 5.0


def deliver_webhook(url: str, notification: dict) -> bool:
    """POST one notification to the configured webhook URL.

    Returns True when the webhook accepted it (any 2xx). Returns
    False — and logs, never raises — on any failure: network error,
    non-2xx status, bad response. A failed webhook must never break
    the request that produced the notification.
    """
    try:
        # trust_env=False: the webhook must not pick up proxy
        # settings from the process environment (a malformed proxy
        # variable must never break the request that produced the
        # notification).
        with httpx.Client(
            timeout=DEFAULT_WEBHOOK_TIMEOUT_SECONDS, trust_env=False
        ) as client:
            resp = client.post(url, json=notification)
    except Exception as exc:  # noqa: BLE001 — best-effort delivery
        logger.warning("notification webhook failed: %s", exc)
        return False
    if 200 <= resp.status_code < 300:
        return True
    logger.warning(
        "notification webhook returned HTTP %s", resp.status_code
    )
    return False


def emit_notification(
    store, payload: dict, webhook_url: str | None = None
) -> dict:
    """Store one notification and, when configured, forward it.

    ``store`` is a ``NotificationStore``. ``payload`` holds the
    notification fields (type, title, body, linked ids); the store
    adds id, created_at and ``read: False``. The webhook delivery is
    best-effort — its failure never raises here.
    """
    stored = store.create(payload)
    if webhook_url:
        deliver_webhook(webhook_url, stored)
    return stored

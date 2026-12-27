"""Optional fee alerts by Telegram or webhook, off until configured through the environment."""

from __future__ import annotations

import http.client
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from btc_fee_light.fees import USER_AGENT, FeeSnapshot, _hang_up_at, env_float

LOGGER = logging.getLogger("btc_fee_light")
ALERT_TIMEOUT_SEC = 5.0
# What a failed delivery can raise. Their messages may quote the URL, which holds a token.
_DELIVERY_ERRORS = (OSError, ValueError, http.client.HTTPException)


class DeliveryStatusError(OSError):
    """The other end answered, but not with a 2xx. The message is safe to log."""


def _post_json(
    conn: http.client.HTTPConnection, path: str, payload: dict[str, Any]
) -> None:
    """POST once: redirects are not followed, the reply body is not read, time is bounded."""
    deadline = time.monotonic() + ALERT_TIMEOUT_SEC
    alarm: threading.Timer | None = None
    try:
        conn.connect()
        # The socket timeout bounds each read only; this bounds the whole exchange.
        alarm = _hang_up_at(deadline, conn.sock)
        conn.request(
            "POST",
            path,
            body=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        status = conn.getresponse().status
        if not 200 <= status < 300:
            raise DeliveryStatusError(f"HTTP {status}")
    finally:
        if alarm is not None:
            alarm.cancel()
        conn.close()


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    """Deliver a concise message via Telegram Bot API over HTTPS."""
    conn = http.client.HTTPSConnection("api.telegram.org", 443, timeout=ALERT_TIMEOUT_SEC)
    _post_json(
        conn,
        f"/bot{token}/sendMessage",
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
    )


def send_webhook(url: str, payload: dict[str, Any]) -> None:
    """POST the alert as JSON to the operator's own http(s) URL."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("BTC_ALERT_WEBHOOK_URL must be an http(s) URL")
    conn_cls = (
        http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    )
    conn = conn_cls(parts.hostname, parts.port, timeout=ALERT_TIMEOUT_SEC)
    path = parts.path or "/"
    _post_json(conn, f"{path}?{parts.query}" if parts.query else path, payload)


def alert_threshold() -> float:
    """BTC_ALERT_THRESHOLD_SAT_VB; 0 (unset or invalid) means no threshold."""
    return env_float("BTC_ALERT_THRESHOLD_SAT_VB", 0.0)


def _deliver(channel: str, send: Callable[[], None]) -> bool:
    try:
        send()
    except _DELIVERY_ERRORS as exc:
        reason = str(exc) if isinstance(exc, DeliveryStatusError) else type(exc).__name__
        LOGGER.warning("Fee alert not delivered by %s: %s", channel, reason)
        return False
    return True


def _message(snapshot: FeeSnapshot, threshold: float) -> str:
    title = (
        f"Taxa abaixo de {threshold:g} sat/vB"
        if threshold
        else "Bitcoin Fee Light: VERDE (Barato!)"
    )
    return (
        f"\U0001f7e2 {title}\n"
        f"- Transfer\u00eancia normal (~30 min): {snapshot.medium.eur:.2f} EUR "
        f"({snapshot.medium.sat_per_vb} sat/vB)\n"
        f"- R\u00e1pida (~10 min): {snapshot.fast.eur:.2f} EUR "
        f"({snapshot.fast.sat_per_vb} sat/vB)\n"
        "\u00d3tima altura para transferir ou consolidar UTXOs."
    )


class GreenFeeNotifier:
    """Notify once per cooldown window while fees are low.

    With BTC_ALERT_THRESHOLD_SAT_VB, "low" means a normal (~30 min) rate below it, sent by
    webhook and/or Telegram. Without it, a green light, sent by Telegram only.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_notified: float = 0.0

    def _channels(self, snapshot: FeeSnapshot) -> list[tuple[str, Callable[[], None]]]:
        threshold = alert_threshold()
        if threshold:
            if snapshot.medium.sat_per_vb >= threshold:
                return []
        elif snapshot.light != "green":
            return []

        text = _message(snapshot, threshold)
        channels: list[tuple[str, Callable[[], None]]] = []
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if token and chat_id:
            channels.append(("Telegram", lambda: send_telegram_message(token, chat_id, text)))
        url = os.getenv("BTC_ALERT_WEBHOOK_URL", "").strip()
        if threshold and url:
            payload = {
                "event": "fee_below_threshold",
                "threshold_sat_vb": threshold,
                "fast_sat_vb": snapshot.fast.sat_per_vb,
                "medium_sat_vb": snapshot.medium.sat_per_vb,
                "economy_sat_vb": snapshot.economy.sat_per_vb,
                "updated_at": snapshot.updated_at,
                "text": text,
            }
            channels.append(("webhook", lambda: send_webhook(url, payload)))
        return channels

    def maybe_notify(self, snapshot: FeeSnapshot) -> bool:
        """Send the alert if live data is low, a channel is set, and outside the cooldown."""
        # Never alert on placeholder data (fallback/demo) or stale data from a failing upstream.
        if snapshot.mode != "live":
            return False
        channels = self._channels(snapshot)
        if not channels:
            return False

        cooldown = env_float("ALERT_COOLDOWN_SECONDS", 14400.0)
        now = time.monotonic()
        with self._lock:
            if self._last_notified and (now - self._last_notified) < cooldown:
                return False
            # Reserve the slot so concurrent callers do not double-send; released on failure.
            previous = self._last_notified
            self._last_notified = now

        # A list, not any() over a generator: every channel is tried.
        delivered = [_deliver(name, send) for name, send in channels]
        if any(delivered):
            return True
        # A failed delivery must not consume the cooldown window: retry next cycle.
        with self._lock:
            if self._last_notified == now:
                self._last_notified = previous
        return False

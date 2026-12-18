"""Optional Telegram alert notifier when Bitcoin fees drop to green."""

from __future__ import annotations

import http.client
import json
import os
import threading
import time

from btc_fee_light.fees import FeeSnapshot, env_float


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    """Deliver a concise message via Telegram Bot API over HTTPS."""
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    conn = http.client.HTTPSConnection("api.telegram.org", 443, timeout=10)
    try:
        conn.request(
            "POST",
            f"/bot{token}/sendMessage",
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        resp.read()
        if resp.status >= 300:
            raise OSError(f"Telegram HTTP {resp.status}")
    finally:
        conn.close()


class GreenFeeNotifier:
    """Notify once per cooldown window whenever network fees are green."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_notified: float = 0.0

    def maybe_notify(self, snapshot: FeeSnapshot) -> bool:
        """Send Telegram alert if live data is green, configured, and outside cooldown."""
        # Never alert on placeholder data (fallback/demo) or stale data from a failing upstream.
        if snapshot.mode != "live" or snapshot.light != "green":
            return False

        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if not token or not chat_id:
            return False

        cooldown = env_float("ALERT_COOLDOWN_SECONDS", 14400.0)
        now = time.monotonic()
        with self._lock:
            if self._last_notified and (now - self._last_notified) < cooldown:
                return False
            # Reserve the slot so concurrent callers do not double-send; released on failure.
            previous = self._last_notified
            self._last_notified = now

        msg = (
            "\U0001f7e2 Bitcoin Fee Light: VERDE (Barato!)\n"
            f"- Transfer\u00eancia normal (~30 min): {snapshot.medium.eur:.2f} EUR "
            f"({snapshot.medium.sat_per_vb} sat/vB)\n"
            f"- R\u00e1pida (~10 min): {snapshot.fast.eur:.2f} EUR "
            f"({snapshot.fast.sat_per_vb} sat/vB)\n"
            "\u00d3tima altura para transferir ou consolidar UTXOs."
        )
        try:
            send_telegram_message(token, chat_id, msg)
            return True
        except (OSError, http.client.HTTPException):
            # A failed delivery must not consume the cooldown window: retry next cycle.
            with self._lock:
                if self._last_notified == now:
                    self._last_notified = previous
            return False

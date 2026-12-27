"""The opt-in threshold alert (webhook / Telegram)."""

from __future__ import annotations

import http.client
import http.server
import json
import logging
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest

from btc_fee_light import notifier as notifier_module
from btc_fee_light.fees import FeeSnapshot, FeeStore
from btc_fee_light.notifier import GreenFeeNotifier

# The autouse fixture of conftest.py refuses every connection; the local server needs one.
_REAL_CONNECT = http.client.HTTPConnection.connect


def _live(monkeypatch: pytest.MonkeyPatch, medium: int = 4) -> FeeSnapshot:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    snap = FeeStore().get_snapshot()
    return replace(snap, mode="live", light="red", medium=replace(snap.medium, sat_per_vb=medium))


@pytest.fixture
def channels(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "BTC_ALERT_THRESHOLD_SAT_VB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BTC_ALERT_WEBHOOK_URL", "https://hooks.example/in/s3cret-path?k=v")


@pytest.mark.parametrize("threshold", ["", "0", "-5", "nan", "inf", "five"])
def test_without_a_valid_threshold_no_webhook_is_called(
    monkeypatch: pytest.MonkeyPatch, channels: None, threshold: str
) -> None:
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", threshold)
    snap = replace(_live(monkeypatch), light="green")

    with patch.object(notifier_module, "send_webhook") as send:
        assert GreenFeeNotifier().maybe_notify(snap) is False

    send.assert_not_called()


@pytest.mark.parametrize(("medium", "expected"), [(4, True), (5, False), (6, False)])
def test_the_alert_fires_only_below_the_threshold(
    monkeypatch: pytest.MonkeyPatch, channels: None, medium: int, expected: bool
) -> None:
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "5")

    with patch.object(notifier_module, "send_webhook") as send:
        assert GreenFeeNotifier().maybe_notify(_live(monkeypatch, medium)) is expected

    assert send.called is expected


def test_the_threshold_replaces_the_green_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "5")
    green_but_above = replace(_live(monkeypatch, medium=9), light="green")

    with patch.object(notifier_module, "send_telegram_message") as send:
        assert GreenFeeNotifier().maybe_notify(green_but_above) is False

    send.assert_not_called()


@pytest.mark.parametrize("mode", ["stale", "fallback", "demo"])
def test_only_live_data_alerts(
    monkeypatch: pytest.MonkeyPatch, channels: None, mode: str
) -> None:
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "50")

    with patch.object(notifier_module, "send_webhook") as send:
        assert GreenFeeNotifier().maybe_notify(replace(_live(monkeypatch), mode=mode)) is False

    send.assert_not_called()


def test_one_channel_failing_still_delivers_and_starts_the_cooldown(
    monkeypatch: pytest.MonkeyPatch, channels: None
) -> None:
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "5")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")
    notifier = GreenFeeNotifier()

    with (
        patch.object(notifier_module, "send_telegram_message", side_effect=OSError),
        patch.object(notifier_module, "send_webhook") as send,
    ):
        assert notifier.maybe_notify(_live(monkeypatch)) is True
        assert notifier.maybe_notify(_live(monkeypatch)) is False

    send.assert_called_once()
    assert send.call_args.args[1]["threshold_sat_vb"] == 5


@pytest.mark.parametrize(
    "url",
    [
        "ftp://hooks.example/s3cret-path",
        "https://hooks.example:port/s3cret-path",
        "https://hooks.example/s3cret path",
        "https://hooks.example/s3cret-\u2019path",
        "https://[s3cret-path",
    ],
)
def test_a_bad_url_is_logged_without_its_secret(
    monkeypatch: pytest.MonkeyPatch,
    channels: None,
    caplog: pytest.LogCaptureFixture,
    url: str,
) -> None:
    monkeypatch.setattr(http.client.HTTPConnection, "connect", lambda _self: None)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", lambda _self: None)
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "5")
    monkeypatch.setenv("BTC_ALERT_WEBHOOK_URL", url)

    with caplog.at_level(logging.DEBUG):
        assert GreenFeeNotifier().maybe_notify(_live(monkeypatch)) is False

    assert "not delivered by webhook" in caplog.text
    assert "s3cret" not in caplog.text


class _Hook(http.server.BaseHTTPRequestHandler):
    status = 200
    seen: list[tuple[str, dict[str, Any]]] = []

    def do_POST(self) -> None:  # noqa: N802 - name fixed by http.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        _Hook.seen.append((self.path, json.loads(body)))
        self.send_response(_Hook.status)
        self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(http.client.HTTPConnection, "connect", _REAL_CONNECT)
    _Hook.status, _Hook.seen = 200, []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Hook)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/in/s3cret-path?k=v"
    server.shutdown()
    server.server_close()


def test_the_webhook_gets_json_at_the_configured_path(
    monkeypatch: pytest.MonkeyPatch, channels: None, hook: str
) -> None:
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "5")
    monkeypatch.setenv("BTC_ALERT_WEBHOOK_URL", hook)

    assert GreenFeeNotifier().maybe_notify(_live(monkeypatch)) is True

    [(path, body)] = _Hook.seen
    assert path == "/in/s3cret-path?k=v"
    assert body["event"] == "fee_below_threshold"
    assert body["medium_sat_vb"] == 4
    assert "abaixo de 5 sat/vB" in body["text"]


def test_a_redirect_is_not_followed_and_does_not_start_the_cooldown(
    monkeypatch: pytest.MonkeyPatch,
    channels: None,
    hook: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("BTC_ALERT_THRESHOLD_SAT_VB", "5")
    monkeypatch.setenv("BTC_ALERT_WEBHOOK_URL", hook)
    _Hook.status = 307
    notifier = GreenFeeNotifier()

    assert notifier.maybe_notify(_live(monkeypatch)) is False
    assert len(_Hook.seen) == 1
    assert "HTTP 307" in caplog.text and "s3cret" not in caplog.text

    _Hook.status = 204
    assert notifier.maybe_notify(_live(monkeypatch)) is True


def test_a_server_that_never_answers_is_abandoned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http.client.HTTPConnection, "connect", _REAL_CONNECT)
    monkeypatch.setattr(notifier_module, "ALERT_TIMEOUT_SEC", 0.3)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        url = f"http://127.0.0.1:{silent.getsockname()[1]}/"
        start = time.monotonic()

        with pytest.raises((OSError, http.client.HTTPException)):
            notifier_module.send_webhook(url, {})

    assert time.monotonic() - start < 3

"""Regression tests for the findings listed in SECURITY_AUDIT.md."""

from __future__ import annotations

import asyncio
import http.client
import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest

from btc_fee_light import app as app_module
from btc_fee_light import fees

REAL_CONNECT = http.client.HTTPConnection.connect
TIMEOUT = 0.2  # so the whole request may take 0.4 s


class DripServer:
    """Sends the opening bytes at once, then one byte every 20 ms for three seconds."""

    def __init__(self, opening: bytes, drip: bytes) -> None:
        self._opening, self._drip = opening, drip
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            client, _ = self._listener.accept()
        except OSError:
            return
        with client:
            try:
                client.recv(65_536)
                client.sendall(self._opening)
                for index in range(150):
                    if self._stop.wait(0.02):
                        return
                    client.sendall(self._drip[index % len(self._drip) :][:1])
            except OSError:
                return

    def close(self) -> None:
        self._stop.set()
        self._listener.close()
        self._thread.join(5)


@pytest.fixture
def loopback(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Allow real connections, which conftest.py refuses, for a server of our own."""
    monkeypatch.setattr(http.client.HTTPConnection, "connect", REAL_CONNECT)
    yield


CHUNKED = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"


@pytest.mark.parametrize(
    ("scheme", "opening", "drip"),
    [
        ("http", b"", b"x"),
        ("http", b"HTTP/1.1 200 OK\r\nX-Slow: ", b"x"),
        ("http", b"HTTP/1.1 200 OK\r\n", b"A: b\r\n"),
        ("http", CHUNKED + b"1;", b"x"),
        ("http", CHUNKED + b"0\r\n", b"A: b\r\n"),
        ("http", b"HTTP/1.1 200 OK\r\nContent-Length: 900\r\n\r\n", b" "),
        ("http", b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n", b" "),
        ("https", b"\x16\x03\x03\x40\x00", b"\x02"),
    ],
    ids=[
        "status-line",
        "header",
        "many-headers",
        "chunk-extension",
        "trailers",
        "body",
        "body-until-close",
        "tls-handshake",
    ],
)
def test_a_dripping_upstream_cannot_hold_a_request(
    loopback: None, scheme: str, opening: bytes, drip: bytes
) -> None:
    server = DripServer(opening, drip)
    started = time.perf_counter()
    try:
        with pytest.raises(fees.UPSTREAM_ERRORS):
            fees._http_get_json_any(f"{scheme}://127.0.0.1:{server.port}/", timeout=TIMEOUT)
        assert time.perf_counter() - started < 1.2
    finally:
        server.close()


def test_a_normal_reply_leaves_nothing_behind(loopback: None) -> None:
    before = threading.active_count()
    reply = b'HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{"EUR": 90}'
    server = DripServer(reply, b" ")
    try:
        url = f"http://127.0.0.1:{server.port}/"
        assert fees._http_get_json_any(url, timeout=5.0) == {"EUR": 90}
    finally:
        server.close()
    assert threading.active_count() <= before


def test_health_answers_while_requests_wait_for_the_first_fees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slow(_url: str, timeout: float = 5.0) -> dict:
        time.sleep(0.3)
        raise OSError("down")

    monkeypatch.setattr(fees, "_http_get_json", slow)
    monkeypatch.setattr(app_module, "STORE", fees.FeeStore())
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")

    async def scenario() -> float:
        transport = httpx.ASGITransport(app=app_module.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://light") as client:
            waiting = [asyncio.create_task(client.get("/api/fees")) for _ in range(60)]
            await asyncio.sleep(0.1)
            started = time.perf_counter()
            assert (await client.get("/api/health")).json()["mode"] == "starting"
            elapsed = time.perf_counter() - started
            assert {r.status_code for r in await asyncio.gather(*waiting)} == {200}
            return elapsed

    assert asyncio.run(scenario()) < 0.1

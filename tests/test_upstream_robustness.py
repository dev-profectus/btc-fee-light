"""Hostile upstream replies fall back cleanly instead of failing every endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_mod
from btc_fee_light import fees
from btc_fee_light.app import app

FEES = b'{"fastestFee": 10, "halfHourFee": 5, "hourFee": 2}'
PRICES = b'{"EUR": 85000, "USD": 92000}'
DEEP = b'{"a": ' + b"[" * 5000 + b"]" * 5000 + b"}"
ENDPOINTS = (
    "/api/fees",
    "/api/metrics",
    "/api/v1/badge.svg",
    "/api/v1/estimate",
    "/api/consolidate",
)


def _serve(monkeypatch: pytest.MonkeyPatch, replies: dict[str, bytes]) -> list[int]:
    """Fake mempool.space over http.client; records the read sizes requested."""
    reads: list[int] = []

    class FakeResponse:
        status = 200

        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self, size: int = -1) -> bytes:
            reads.append(size)
            return self._body if size < 0 else self._body[:size]

        def getheader(self, _name: str) -> None:
            return None

    class FakeConnection:
        def __init__(self, *_a: object, **_k: object) -> None:
            self._path = ""

        def request(self, _method: str, path: str, **_k: object) -> None:
            self._path = path

        def getresponse(self) -> FakeResponse:
            key = next((k for k in replies if self._path.endswith(k)), None)
            return FakeResponse(replies.get(key, b"[]"))

        def close(self) -> None: ...

    monkeypatch.setattr(fees.http.client, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr(fees.http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    monkeypatch.setenv("MEMPOOL_API_BASE", "https://upstream.invalid")
    monkeypatch.setattr(app_mod, "STORE", fees.FeeStore())
    return reads


@pytest.mark.parametrize(
    "replies",
    [
        {"recommended": DEEP, "prices": PRICES},
        {"recommended": FEES, "prices": DEEP},
        {"recommended": b"x" * (fees.MAX_UPSTREAM_BYTES + 1), "prices": PRICES},
    ],
    ids=["deep-fees", "deep-prices", "oversized"],
)
def test_unusable_replies_fall_back(monkeypatch: pytest.MonkeyPatch, replies: dict) -> None:
    _serve(monkeypatch, replies)
    client = TestClient(app)
    for url in ENDPOINTS:
        assert client.get(url).status_code == 200, url
    assert client.get("/api/fees").json()["mode"] == "fallback"
    assert "btc_fee_upstream_up 0" in client.get("/api/metrics").text


def test_deep_blocks_list_only_skips_the_history_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(
        monkeypatch, {"recommended": FEES, "prices": PRICES, "blocks": b"[" * 5000 + b"]" * 5000}
    )
    client = TestClient(app)
    assert client.get("/api/fees").json()["mode"] == "live"
    assert client.get("/api/v1/history").status_code == 200


def test_replies_are_read_in_bounded_size(monkeypatch: pytest.MonkeyPatch) -> None:
    reads = _serve(monkeypatch, {"recommended": FEES, "prices": PRICES})
    assert TestClient(app).get("/api/fees").json()["mode"] == "live"
    assert reads and all(0 < size <= fees.MAX_UPSTREAM_BYTES + 1 for size in reads)

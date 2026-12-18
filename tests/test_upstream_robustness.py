"""Hostile upstream replies fall back cleanly instead of failing every endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_mod
from btc_fee_light import fees
from btc_fee_light.app import app

FEES = b'{"fastestFee": 10, "halfHourFee": 5, "hourFee": 2}'
PRICES = b'{"EUR": 85000, "USD": 92000}'
# Deep enough to exhaust the C recursion limit on every platform (Linux allows far more
# nesting than Windows), and still only ~200 KB, under MAX_UPSTREAM_BYTES.
DEPTH = 100_000
DEEP = b'{"a": ' + b"[" * DEPTH + b"]" * DEPTH + b"}"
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
        monkeypatch, {"recommended": FEES, "prices": PRICES, "blocks": b"[" * DEPTH + b"]" * DEPTH}
    )
    client = TestClient(app)
    assert client.get("/api/fees").json()["mode"] == "live"
    assert client.get("/api/v1/history").status_code == 200


def test_replies_are_read_in_bounded_size(monkeypatch: pytest.MonkeyPatch) -> None:
    reads = _serve(monkeypatch, {"recommended": FEES, "prices": PRICES})
    assert TestClient(app).get("/api/fees").json()["mode"] == "live"
    assert reads and all(0 < size <= fees.MAX_UPSTREAM_BYTES + 1 for size in reads)


@pytest.mark.parametrize(
    ("fee_body", "price_body"),
    [
        (b'{"fastestFee": 1e308, "halfHourFee": 5, "hourFee": 2}', PRICES),
        (b'{"fastestFee": 10, "halfHourFee": 100001, "hourFee": 2}', PRICES),
        (FEES, b'{"EUR": 1e308, "USD": 92000}'),
        (FEES, b'{"EUR": 85000, "USD": 100000001}'),
    ],
    ids=["fee-1e308", "fee-over-ceiling", "eur-1e308", "usd-over-ceiling"],
)
def test_absurd_magnitudes_are_not_served_as_live(
    monkeypatch: pytest.MonkeyPatch, fee_body: bytes, price_body: bytes
) -> None:
    _serve(monkeypatch, {"recommended": fee_body, "prices": price_body})
    client = TestClient(app)
    assert client.get("/api/fees").json()["mode"] == "fallback"
    badge = client.get("/api/v1/badge.svg").text
    width = int(badge.split('width="', 1)[1].split('"', 1)[0])
    assert width < 400


def test_values_at_the_ceilings_are_still_live(monkeypatch: pytest.MonkeyPatch) -> None:
    ceiling = fees.MAX_FEE_RATE_SAT_VB
    body = f'{{"fastestFee": {ceiling}, "halfHourFee": 5, "hourFee": 2}}'.encode()
    _serve(monkeypatch, {"recommended": body, "prices": b'{"EUR": 1e8, "USD": 1e8}'})
    assert TestClient(app).get("/api/fees").json()["mode"] == "live"


def test_absurd_block_median_fees_are_skipped_in_the_seed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blocks = b'[{"timestamp": 1700000000, "extras": {"medianFee": 1e300}}]'
    _serve(monkeypatch, {"recommended": FEES, "prices": PRICES, "blocks": blocks})
    client = TestClient(app)
    assert client.get("/api/fees").json()["mode"] == "live"
    points = client.get("/api/v1/history").json()["points"]
    assert all(p["fastest_sat_vb"] <= fees.MAX_FEE_RATE_SAT_VB for p in points)


def test_dripping_upstream_is_abandoned_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """One byte per read, each read 'taking' 1 s: the body read stops at 2x the timeout."""
    clock = [0.0]
    monkeypatch.setattr(fees.time, "monotonic", lambda: clock[0])

    class Drip:
        def __init__(self) -> None:
            self.reads = 0

        def read1(self, _size: int) -> bytes:
            self.reads += 1
            clock[0] += 1.0
            return b" "

    drip = Drip()
    with pytest.raises(TimeoutError):
        fees._read_body(drip, deadline=10.0)
    assert drip.reads <= 11


def test_dripping_upstream_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, {"recommended": FEES, "prices": PRICES})

    def too_slow(_resp: object, *, deadline: float) -> bytes:
        raise TimeoutError("Upstream reply too slow")

    monkeypatch.setattr(fees, "_read_body", too_slow)
    client = TestClient(app)
    assert client.get("/api/fees").json()["mode"] == "fallback"
    assert client.get("/api/v1/badge.svg").status_code == 200


def test_body_read_stops_after_the_size_cap() -> None:
    class Endless:
        def read(self, size: int) -> bytes:
            return b"x" * size

    body = fees._read_body(Endless(), deadline=float("inf"))
    assert len(body) == fees.MAX_UPSTREAM_BYTES + 1

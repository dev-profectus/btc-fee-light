"""GET /api/history with no samples, flat or extreme rates, damaged seeds and parallel use."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_module
from btc_fee_light.fees import FeeStore

client = TestClient(app_module.app)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FeeStore:
    fresh = FeeStore()
    monkeypatch.setattr(app_module, "STORE", fresh)
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    return fresh


def _refresh(store: FeeStore, rate: object, blocks: object = ()) -> None:
    def upstream(url: str, timeout: float = 5.0) -> object:
        if url.endswith("/fees/recommended"):
            return {"fastestFee": rate, "halfHourFee": rate, "hourFee": 1}
        if url.endswith("/prices"):
            return {"EUR": 100_000, "USD": 110_000}
        return list(blocks)

    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=upstream):
        store.get_snapshot(force_refresh=True)


def _history() -> dict:
    response = client.get("/api/history?limit=144")
    assert response.status_code == 200
    json.dumps(response.json(), allow_nan=False)  # no NaN or Infinity reaches a client
    return response.json()


def test_no_upstream_at_all_gives_no_samples_and_no_trend(store: FeeStore) -> None:
    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=OSError("down")):
        store.get_snapshot(force_refresh=True)
    body = _history()
    assert (body["mode"], body["samples"], body["trend"]) == ("fallback", [], None)


@pytest.mark.parametrize("rate", [1, 7, 100_000])
def test_identical_samples_are_stable(store: FeeStore, rate: int) -> None:
    for _ in range(4):
        _refresh(store, rate)
    assert _history()["trend"] == "stable"


@pytest.mark.parametrize(
    ("rates", "trend"), [((1, 100_000), "rising"), ((100_000, 1), "falling")]
)
def test_the_widest_possible_jump(store: FeeStore, rates: tuple, trend: str) -> None:
    for rate in rates:
        _refresh(store, rate)
    assert _history()["trend"] == trend


@pytest.mark.parametrize("rate", [float("nan"), float("inf"), -5, 0, 1e300, "9", True, None])
def test_an_impossible_rate_is_never_sampled(store: FeeStore, rate: object) -> None:
    _refresh(store, 5)
    _refresh(store, rate)
    body = _history()
    assert [s["fastest_sat_vb"] for s in body["samples"]] == [5]
    assert body["mode"] == "stale"


@pytest.mark.parametrize("timestamp", [1e20, -1, 0, float("inf"), float("nan"), "now", None])
def test_a_damaged_block_does_not_break_the_seed(store: FeeStore, timestamp: object) -> None:
    good = {"timestamp": 1_800_000_000, "extras": {"medianFee": 3}}
    bad = {"timestamp": timestamp, "extras": {"medianFee": 3}}
    _refresh(store, 5, blocks=[bad, good, "junk", {"extras": None}])
    assert [s["fastest_sat_vb"] for s in _history()["samples"]] == [3, 5]


def test_readers_during_refreshes_always_see_a_whole_buffer(store: FeeStore) -> None:
    _refresh(store, 5)

    def read(_: int) -> int:
        samples = _history()["samples"]
        assert all(s["fastest_sat_vb"] == 5 for s in samples)
        assert [s["timestamp"] for s in samples] == sorted(s["timestamp"] for s in samples)
        return len(samples)

    with ThreadPoolExecutor(max_workers=8) as pool:
        with mock.patch(
            "btc_fee_light.fees._http_get_json_any",
            side_effect=lambda url, timeout=5.0: {"fastestFee": 5, "halfHourFee": 5, "hourFee": 1}
            if url.endswith("/fees/recommended")
            else {"EUR": 100_000, "USD": 110_000} if url.endswith("/prices") else [],
        ):
            writers = [
                pool.submit(lambda: [store.get_snapshot(force_refresh=True) for _ in range(100)])
                for _ in range(3)
            ]
            sizes = list(pool.map(read, range(60)))
            for writer in writers:
                writer.result()
    assert max(sizes) <= 144
    assert len(_history()["samples"]) <= 144

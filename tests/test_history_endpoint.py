"""GET /api/history: trend, recent samples, limits and headers."""

from __future__ import annotations

from datetime import UTC, datetime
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


def _refresh(store: FeeStore, *fastest: int) -> None:
    start = int(datetime(2026, 12, 13, tzinfo=UTC).timestamp())
    for rate in fastest:

        def upstream(url: str, timeout: float = 5.0, rate: int = rate) -> object:
            if url.endswith("/fees/recommended"):
                return {"fastestFee": rate, "halfHourFee": rate, "hourFee": 1}
            if url.endswith("/prices"):
                return {"EUR": 100_000, "USD": 110_000}
            return [{"timestamp": start - i * 600, "extras": {"medianFee": 2}} for i in range(3)]

        with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=upstream):
            store.get_snapshot(force_refresh=True)


def test_before_any_data_it_is_empty_and_calls_nothing(store: FeeStore) -> None:
    assert client.get("/api/history").json() == {
        "mode": "starting",
        "updated_at": None,
        "trend": None,
        "samples": [],
    }


def test_trend_and_samples_newest_last(store: FeeStore) -> None:
    _refresh(store, 5, 20)
    body = client.get("/api/history").json()
    assert (body["mode"], body["trend"]) == ("live", "rising")
    assert [s["fastest_sat_vb"] for s in body["samples"]] == [2, 2, 2, 5, 20]


def test_limit_trims_the_samples_but_not_the_trend(store: FeeStore) -> None:
    _refresh(store, 20, 5)
    body = client.get("/api/history?limit=1").json()
    assert [s["fastest_sat_vb"] for s in body["samples"]] == [5]
    assert body["trend"] == "falling"


@pytest.mark.parametrize("limit", ["0", "145", "-1", "x"])
def test_limit_out_of_range_is_refused_with_the_security_headers(
    store: FeeStore, limit: str
) -> None:
    resp = client.get(f"/api/history?limit={limit}")
    assert resp.status_code == 422
    assert resp.headers["Cache-Control"] == "no-store"


def test_placeholder_data_has_no_trend(store: FeeStore) -> None:
    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=OSError("down")):
        store.get_snapshot()
    body = client.get("/api/history").json()
    assert (body["mode"], body["trend"], body["samples"]) == ("fallback", None, [])


def test_security_headers(store: FeeStore) -> None:
    headers = client.get("/api/history").headers
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"

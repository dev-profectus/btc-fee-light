"""v1.3.0: GET /api/v1/history statistics, edge cases and the script-free CSP."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_module
from btc_fee_light.fees import FeeStore, HistorySample, summarize_history

client = TestClient(app_module.app)

BTC_EUR = 100_000.0
BTC_USD = 110_000.0


def _samples(*rates: int) -> list[HistorySample]:
    return [
        HistorySample(f"2026-12-13T{hour:02d}:00:00+00:00", rate, 0.1)
        for hour, rate in enumerate(rates)
    ]


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FeeStore:
    """A fresh store wired into the app, so history never leaks between tests."""
    fresh = FeeStore()
    monkeypatch.setattr(app_module, "STORE", fresh)
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    return fresh


def _upstream(url: str, timeout: float = 5.0) -> object:
    if url.endswith("/fees/recommended"):
        return {"fastestFee": 8, "halfHourFee": 6, "hourFee": 4}
    if url.endswith("/prices"):
        return {"EUR": BTC_EUR, "USD": BTC_USD}
    return [
        {"timestamp": int(datetime(2026, 12, 13, tzinfo=UTC).timestamp()) - i * 600,
         "extras": {"medianFee": fee}}
        for i, fee in enumerate((4, 2))
    ]


def test_summary_of_empty_history() -> None:
    assert summarize_history([], BTC_EUR, BTC_USD) == {
        "count": 0,
        "min_sat_vb": None,
        "avg_sat_vb": None,
        "max_sat_vb": None,
        "current_vs_avg_pct": None,
        "fiat": None,
    }


def test_summary_of_a_single_sample() -> None:
    stats = summarize_history(_samples(10), BTC_EUR, BTC_USD)
    assert stats["count"] == 1
    assert stats["min_sat_vb"] == stats["max_sat_vb"] == stats["avg_sat_vb"] == 10
    assert stats["current_vs_avg_pct"] == 0.0
    # 10 sat/vB x 141 vB = 1410 sats
    assert stats["fiat"]["avg"] == {"eur": 1.41, "usd": 1.55}


def test_summary_of_several_samples() -> None:
    stats = summarize_history(_samples(2, 10, 3), BTC_EUR, BTC_USD)
    assert (stats["count"], stats["min_sat_vb"], stats["max_sat_vb"]) == (3, 2, 10)
    assert stats["avg_sat_vb"] == 5.0
    assert stats["current_vs_avg_pct"] == -40.0
    assert stats["fiat"]["min"]["eur"] == 0.28
    assert stats["fiat"]["max"]["eur"] == 1.41


def test_history_before_any_snapshot_is_empty_and_offline(store: FeeStore) -> None:
    with mock.patch("btc_fee_light.fees._http_get_json_any") as upstream:
        body = client.get("/api/v1/history").json()
    upstream.assert_not_called()
    assert body["mode"] == "starting"
    assert body["updated_at"] is None
    assert body["points"] == []
    assert body["stats"]["count"] == 0


def test_history_serves_the_cache_without_extra_upstream_calls(store: FeeStore) -> None:
    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=_upstream) as upstream:
        store.get_snapshot()
        calls = upstream.call_count
        response = client.get("/api/v1/history")
        client.get("/api/v1/history")
    assert upstream.call_count == calls
    body = json.loads(response.text)  # strict JSON: no NaN or Infinity
    assert body["mode"] == "live"
    assert body["standard_vbytes"] == 141
    assert [p["fastest_sat_vb"] for p in body["points"]] == [2, 4, 8]
    assert set(body["points"][0]) == {"timestamp", "fastest_sat_vb", "standard_eur"}
    assert body["stats"]["count"] == 3
    assert body["stats"]["avg_sat_vb"] == 4.67


def test_placeholder_rates_stay_out_of_history(store: FeeStore) -> None:
    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=OSError("down")):
        assert store.get_snapshot().mode == "fallback"
    body = client.get("/api/v1/history").json()
    assert body["mode"] == "fallback"
    assert body["points"] == []

    # Recovery still seeds from recent blocks.
    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=_upstream):
        store.get_snapshot(force_refresh=True)
    assert client.get("/api/v1/history").json()["stats"]["count"] == 3


def test_page_script_is_external_and_csp_forbids_inline_scripts() -> None:
    page = client.get("/")
    assert '<script src="/static/app.js"></script>' in page.text
    assert page.text.count("<script") == 1
    directives = dict(
        part.strip().split(" ", 1) for part in page.headers["content-security-policy"].split(";")
    )
    assert directives["script-src"] == "'self'"

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert "/api/v1/history" in script.text

"""Unit and API tests for btc-fee-light."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from btc_fee_light.app import STORE, app
from btc_fee_light.fees import (
    FeeStore,
    _seed_history_from_blocks,
    classify_traffic_light,
    compute_speed_estimate,
    estimate_consolidation_vbytes,
)
from btc_fee_light.notifier import GreenFeeNotifier

client = TestClient(app)


def test_traffic_light_thresholds() -> None:
    assert classify_traffic_light(0.20) == "green"
    assert classify_traffic_light(0.50) == "green"
    assert classify_traffic_light(1.25) == "yellow"
    assert classify_traffic_light(4.50) == "red"


def test_consolidation_vbytes_and_cost_math() -> None:
    assert estimate_consolidation_vbytes(10) == 722
    est = compute_speed_estimate(sat_per_vb=2, vbytes=141, btc_eur=100_000.0, btc_usd=110_000.0)
    assert est.sats == 282
    assert est.eur == 0.28
    assert est.usd == 0.31


def test_api_demo_endpoints_and_security_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    STORE.get_snapshot(force_refresh=True)

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "Bitcoin Fee Light" in r_html.text
    assert r_html.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in r_html.headers

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["mode"] == "demo"

    r_fees = client.get("/api/fees")
    assert r_fees.status_code == 200
    body = r_fees.json()
    assert body["light"] == "green"
    assert len(body["history"]) >= 2

    r_cons = client.get("/api/consolidate?inputs=12")
    assert r_cons.status_code == 200
    assert r_cons.json()["inputs"] == 12
    assert r_cons.json()["vbytes"] == estimate_consolidation_vbytes(12)

    assert client.get("/api/consolidate?inputs=999").status_code == 422

    r_prom = client.get("/api/metrics")
    assert r_prom.status_code == 200
    assert "btc_fee_light_status 0" in r_prom.text


def test_live_fetch_with_mocked_mempool_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    store = FeeStore(cache_ttl_sec=60.0)

    def fake_get(url: str, timeout: float = 5.0) -> dict[str, object]:
        if url.endswith("/fees/recommended"):
            return {"fastestFee": 40, "halfHourFee": 30, "hourFee": 20}
        return {"EUR": 90_000.0, "USD": 98_000.0}

    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        snap = store.get_snapshot(force_refresh=True)

    assert snap.mode == "live"
    assert snap.light == "red"
    assert snap.fast.sat_per_vb == 40


def test_telegram_notifier_respects_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "3600")

    def fake_get(url: str, timeout: float = 5.0) -> dict[str, object]:
        if url.endswith("/fees/recommended"):
            return {"fastestFee": 3, "halfHourFee": 2, "hourFee": 1}
        return {"EUR": 85_000.0, "USD": 92_000.0}

    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        snap = FeeStore().get_snapshot(force_refresh=True)
    assert snap.mode == "live" and snap.light == "green"
    notifier = GreenFeeNotifier()
    with patch("btc_fee_light.notifier.send_telegram_message") as mock_send:
        assert notifier.maybe_notify(snap) is True
        assert notifier.maybe_notify(snap) is False
        assert mock_send.call_count == 1


def test_seed_history_from_recent_blocks() -> None:
    fake_blocks = [
        {"timestamp": 1796340963, "extras": {"medianFee": 9.2}},
        {"timestamp": 1796340584, "extras": {"medianFee": 12.1}},
    ]
    with patch("btc_fee_light.fees._http_get_json_any", return_value=fake_blocks):
        samples = _seed_history_from_blocks("https://mempool.space", btc_eur=50_000.0)
    assert len(samples) == 2
    # Fractional medianFee is rounded UP (never underestimate fees).
    assert samples[0].fastest_sat_vb == 13
    assert samples[1].fastest_sat_vb == 10

"""Regression tests for v1.1.0 (audit P1-1..P1-5 and P2 #7)."""

from __future__ import annotations

import http.client
import math
import threading
import time
import tomllib
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import btc_fee_light.app as app_module
from btc_fee_light import __version__
from btc_fee_light.fees import (
    USER_AGENT,
    FeeStore,
    UpstreamDataError,
    UpstreamHTTPError,
    _http_get_json_any,
    _seed_history_from_blocks,
    _validate_payload,
    compute_speed_estimate,
)
from btc_fee_light.notifier import GreenFeeNotifier

REPO_ROOT = Path(__file__).resolve().parents[1]
GOOD_FEES = {"fastestFee": 3, "halfHourFee": 2, "hourFee": 1}
GOOD_PRICES = {"EUR": 85_000.0, "USD": 92_000.0}


def _upstream(fees: Any = None, prices: Any = None, *, error: BaseException | None = None):
    """Build a fake `_http_get_json` with a call counter."""
    calls = {"n": 0}

    def fake_get(url: str, timeout: float = 5.0) -> Any:
        calls["n"] += 1
        if error is not None:
            raise error
        return (GOOD_FEES if fees is None else fees) if "recommended" in url else (
            GOOD_PRICES if prices is None else prices
        )

    return fake_get, calls


@pytest.fixture
def live_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "3600")
    return monkeypatch


def _snapshot(store: FeeStore, fake_get, *, force: bool = True):
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        return store.get_snapshot(force_refresh=force)


# --- P1-1 dependencies & version ----------------------------------------------------------


def test_version_and_dependency_bounds() -> None:
    meta = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = " ".join(meta["project"]["dependencies"])
    assert meta["project"]["version"] == __version__ == "1.6.0"
    assert "fastapi>=0.115.0,<0.166" in deps
    assert "opentelemetry-api<1.46" in deps
    assert "uvicorn>=0.32.0,<1.0" in deps
    assert USER_AGENT == "btc-fee-light/1.6.0"
    compose = (REPO_ROOT / "docker-compose.example.yml").read_text(encoding="utf-8")
    assert "ghcr.io/dev-profectus/btc-fee-light:1.6.0" in compose


def test_user_agent_header_is_versioned(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class FakeResp:
        status = 200

        def read(self, _size: int = -1) -> bytes:
            return b'{"ok": 1}'

        def getheader(self, name: str) -> None:
            return None

    class FakeConn:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            seen["host"] = host

        def request(self, method: str, path: str, headers: dict[str, str]) -> None:
            seen["headers"] = headers

        def getresponse(self) -> FakeResp:
            return FakeResp()

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", FakeConn)
    assert _http_get_json_any("https://mempool.example/api/v1/prices") == {"ok": 1}
    assert seen["headers"]["User-Agent"] == f"btc-fee-light/{__version__}"


def test_http_error_carries_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResp:
        status = 429

        def read(self) -> bytes:
            return b"rate limited"

        def getheader(self, name: str) -> str | None:
            return "120" if name == "Retry-After" else None

    class FakeConn:
        def __init__(self, *a: Any, **k: Any) -> None:
            pass

        def request(self, *a: Any, **k: Any) -> None:
            pass

        def getresponse(self) -> FakeResp:
            return FakeResp()

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", FakeConn)
    with pytest.raises(UpstreamHTTPError) as exc:
        _http_get_json_any("https://mempool.example/api/v1/fees/recommended")
    assert exc.value.status == 429
    assert exc.value.retry_after == 120.0


# --- P1-2 no false alerts + metrics -----------------------------------------------------


@pytest.mark.parametrize("error", [OSError("HTTP 429"), TimeoutError("timed out")])
def test_upstream_outage_never_sends_green_alert(live_env, error: BaseException) -> None:
    store = FeeStore()
    fake_get, _ = _upstream(error=error)
    snap = _snapshot(store, fake_get)
    assert snap.mode == "fallback"
    assert snap.light == "green"  # placeholder values look cheap...
    with patch("btc_fee_light.notifier.send_telegram_message") as send:
        assert GreenFeeNotifier().maybe_notify(snap) is False  # ...but must not alert
    send.assert_not_called()


def test_stale_and_demo_snapshots_never_alert(live_env) -> None:
    store = FeeStore()
    live = _snapshot(store, _upstream()[0])
    assert live.mode == "live"
    stale = _snapshot(store, _upstream(error=OSError("down"))[0])
    assert stale.mode == "stale"
    assert stale.updated_at == live.updated_at
    live_env.setenv("FEE_LIGHT_MODE", "demo")
    demo = FeeStore().get_snapshot(force_refresh=True)
    with patch("btc_fee_light.notifier.send_telegram_message") as send:
        notifier = GreenFeeNotifier()
        assert notifier.maybe_notify(stale) is False
        assert notifier.maybe_notify(demo) is False
        assert notifier.maybe_notify(live) is True
    assert send.call_count == 1


def test_metrics_expose_upstream_up_and_age(live_env) -> None:
    store = FeeStore()
    live_env.setattr(app_module, "STORE", store)
    client = TestClient(app_module.app)

    _snapshot(store, _upstream()[0])
    text = client.get("/api/metrics").text
    assert "btc_fee_upstream_up 1" in text
    age_line = next(
        line for line in text.splitlines() if line.startswith("btc_fee_snapshot_age_seconds ")
    )
    age = float(age_line.split()[1])
    assert 0.0 <= age < 60.0

    fallback_store = FeeStore()
    live_env.setattr(app_module, "STORE", fallback_store)
    _snapshot(fallback_store, _upstream(error=OSError("down"))[0])
    assert "btc_fee_upstream_up 0" in client.get("/api/metrics").text


# --- P1-3 payload validation (+ P2 #7 ceil) -------------------------------------------------


@pytest.mark.parametrize(
    ("fees", "prices"),
    [
        ({"fastestFee": None, "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({"fastestFee": [5], "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({"fastestFee": float("inf"), "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({"fastestFee": float("nan"), "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({"fastestFee": "40", "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({"fastestFee": True, "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({"fastestFee": 0.5, "halfHourFee": 1, "hourFee": 1}, GOOD_PRICES),
        ({}, GOOD_PRICES),
        (GOOD_FEES, {"EUR": None, "USD": 1.0}),
        (GOOD_FEES, {"EUR": float("nan"), "USD": 1.0}),
        (GOOD_FEES, {"EUR": float("inf"), "USD": 1.0}),
        (GOOD_FEES, {"EUR": -1, "USD": -1}),
        (GOOD_FEES, {"EUR": 0, "USD": 1.0}),
        (GOOD_FEES, {"time": 1}),
        ([1, 2], GOOD_PRICES),
    ],
)
def test_invalid_payloads_rejected_and_degrade_cleanly(live_env, fees: Any, prices: Any) -> None:
    with pytest.raises(UpstreamDataError):
        _validate_payload(fees, prices)

    store = FeeStore()
    live_env.setattr(app_module, "STORE", store)
    fake_get, _ = _upstream(fees, prices)
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        response = TestClient(app_module.app).get("/api/fees")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "fallback"
    assert all(isinstance(body[t]["eur"], float) for t in ("fast", "medium", "economy"))


def test_validate_payload_ceils_fractional_fees() -> None:
    data = _validate_payload(
        {"fastestFee": 2.9, "halfHourFee": 1.9, "hourFee": 1.2}, {"EUR": 9e4, "USD": 1e5}
    )
    assert (data.fastest, data.half_hour, data.hour) == (3, 2, 2)
    assert compute_speed_estimate(1.9, 141, 1.0, 1.0).sat_per_vb == 2
    with pytest.raises(UpstreamDataError):
        compute_speed_estimate(math.inf, 141, 1.0, 1.0)


def test_live_snapshot_uses_ceiled_rates(live_env) -> None:
    fees = {"fastestFee": 2.9, "halfHourFee": 1.9, "hourFee": 1.2}
    snap = _snapshot(FeeStore(), _upstream(fees)[0])
    assert snap.mode == "live"
    assert (snap.fast.sat_per_vb, snap.medium.sat_per_vb, snap.economy.sat_per_vb) == (3, 2, 2)


def test_seed_history_skips_invalid_blocks() -> None:
    blocks = [
        {"timestamp": 1796340963, "extras": {"medianFee": float("inf")}},
        {"timestamp": float("nan"), "extras": {"medianFee": 3}},
        {"timestamp": 10**20, "extras": {"medianFee": 3}},
        {"timestamp": 1796340584, "extras": {"medianFee": None}},
        {"timestamp": 1796340000, "extras": {"medianFee": 4.1}},
    ]
    with patch("btc_fee_light.fees._http_get_json_any", return_value=blocks):
        samples = _seed_history_from_blocks("https://mempool.example", btc_eur=50_000.0)
    assert [s.fastest_sat_vb for s in samples] == [5]


# --- P1-4 lock, negative cache, health --------------------------------------------------------


def test_failure_is_negatively_cached_within_ttl(live_env) -> None:
    store = FeeStore(cache_ttl_sec=60.0)
    fake_get, calls = _upstream(error=OSError("HTTP 503"))
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        for _ in range(5):
            assert store.get_snapshot().mode == "fallback"
    assert calls["n"] == 1


def test_retry_after_extends_backoff(live_env) -> None:
    store = FeeStore(cache_ttl_sec=1.0)
    fake_get, calls = _upstream(error=UpstreamHTTPError(429, retry_after=120))
    _snapshot(store, fake_get)
    assert store._next_fetch_at - time.monotonic() > 100
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        store.get_snapshot()
    assert calls["n"] == 1


def test_recovers_after_backoff_expires(live_env) -> None:
    store = FeeStore(cache_ttl_sec=60.0)
    _snapshot(store, _upstream(error=OSError("down"))[0])
    store._next_fetch_at = 0.0  # simulate backoff expiry
    snap = _snapshot(store, _upstream()[0], force=False)
    assert snap.mode == "live"


def test_upstream_io_runs_outside_lock_and_health_never_fetches(live_env) -> None:
    store = FeeStore(cache_ttl_sec=60.0)
    live_env.setattr(app_module, "STORE", store)
    _snapshot(store, _upstream()[0])
    store._next_fetch_at = 0.0  # cache expired -> next call refreshes

    started, release = threading.Event(), threading.Event()
    calls = {"n": 0}

    def slow_get(url: str, timeout: float = 5.0) -> Any:
        calls["n"] += 1
        started.set()
        release.wait(5)
        return GOOD_FEES if "recommended" in url else GOOD_PRICES

    client = TestClient(app_module.app)
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=slow_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        refresher = threading.Thread(target=store.get_snapshot)
        refresher.start()
        assert started.wait(2)

        t0 = time.monotonic()
        assert client.get("/api/health").json()["mode"] == "live"
        assert store.get_snapshot().mode == "live"  # served from cache, not queued
        assert client.get("/api/fees").status_code == 200
        assert time.monotonic() - t0 < 1.0
        assert calls["n"] == 1  # single-flight: only the refresher hit upstream

        release.set()
        refresher.join(5)


def test_health_does_not_call_upstream_on_cold_start(live_env) -> None:
    store = FeeStore()
    live_env.setattr(app_module, "STORE", store)
    fake_get, calls = _upstream()
    with patch("btc_fee_light.fees._http_get_json", side_effect=fake_get):
        body = TestClient(app_module.app).get("/api/health").json()
    assert body == {"status": "ok", "version": __version__, "mode": "starting"}
    assert calls["n"] == 0


# --- P1-5 autonomous background alerts -------------------------------------------------------


def test_fees_endpoint_no_longer_sends_alerts(live_env) -> None:
    store = FeeStore()
    live_env.setattr(app_module, "STORE", store)
    live_env.setattr(app_module, "NOTIFIER", GreenFeeNotifier())
    _snapshot(store, _upstream()[0])
    with patch("btc_fee_light.notifier.send_telegram_message") as send:
        assert TestClient(app_module.app).get("/api/fees").status_code == 200
    send.assert_not_called()


def test_alert_cycle_notifies_without_any_http_request(live_env) -> None:
    store = FeeStore()
    live_env.setattr(app_module, "STORE", store)
    live_env.setattr(app_module, "NOTIFIER", GreenFeeNotifier())
    fake_get, _ = _upstream()
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake_get),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
        patch("btc_fee_light.notifier.send_telegram_message") as send,
    ):
        assert app_module.run_alert_cycle() is True
        assert app_module.run_alert_cycle() is False  # cooldown
    assert send.call_count == 1


def test_failed_telegram_delivery_does_not_consume_cooldown(live_env) -> None:
    snap = _snapshot(FeeStore(), _upstream()[0])
    notifier = GreenFeeNotifier()
    with patch(
        "btc_fee_light.notifier.send_telegram_message",
        side_effect=[OSError("Telegram HTTP 502"), None, None],
    ) as send:
        assert notifier.maybe_notify(snap) is False  # delivery failed
        assert notifier.maybe_notify(snap) is True  # retried, not blocked by cooldown
        assert notifier.maybe_notify(snap) is False  # now inside the cooldown window
    assert send.call_count == 2


def test_lifespan_runs_background_alert_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERT_CHECK_INTERVAL_SECONDS", "0.05")
    runs = {"n": 0}

    def fake_cycle() -> bool:
        runs["n"] += 1
        if runs["n"] == 1:
            raise RuntimeError("transient failure must not kill the loop")
        return False

    monkeypatch.setattr(app_module, "run_alert_cycle", fake_cycle)
    with TestClient(app_module.app):
        deadline = time.monotonic() + 3
        while runs["n"] < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
    assert runs["n"] >= 3
    stopped_at = runs["n"]
    time.sleep(0.15)
    assert runs["n"] == stopped_at  # task cancelled on shutdown

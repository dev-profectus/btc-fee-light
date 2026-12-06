"""Cache state transitions: live -> stale on outage, fallback without data, demo isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from btc_fee_light.fees import FeeStore

GOOD_FEES = {"fastestFee": 4, "halfHourFee": 3, "hourFee": 2}
GOOD_PRICES = {"EUR": 90_000.0, "USD": 97_000.0}


def _ok(url: str, timeout: float = 5.0):
    return GOOD_FEES if "recommended" in url else GOOD_PRICES


def _down(url: str, timeout: float = 5.0):
    raise OSError("upstream down")


def _fetch(store: FeeStore, fake, *, force: bool = True):
    with (
        patch("btc_fee_light.fees._http_get_json", side_effect=fake),
        patch("btc_fee_light.fees._http_get_json_any", return_value=[]),
    ):
        return store.get_snapshot(force_refresh=force)


@pytest.fixture(autouse=True)
def _live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")


def test_outage_after_live_data_serves_stale_copy_of_last_prices() -> None:
    store = FeeStore(cache_ttl_sec=60)
    live = _fetch(store, _ok)
    stale = _fetch(store, _down)
    assert (live.mode, stale.mode) == ("live", "stale")
    assert stale.btc_eur == live.btc_eur
    assert stale.fast == live.fast
    assert stale.updated_at == live.updated_at  # age keeps growing, never refreshed


def test_repeated_outages_keep_stale_mode_without_rewrapping() -> None:
    store = FeeStore(cache_ttl_sec=60)
    _fetch(store, _ok)
    first = _fetch(store, _down)
    second = _fetch(store, _down)
    assert first is second


def test_cold_start_outage_returns_fallback_then_recovers_to_live() -> None:
    store = FeeStore(cache_ttl_sec=60)
    assert _fetch(store, _down).mode == "fallback"
    assert _fetch(store, _down).mode == "fallback"  # never promoted to "stale"
    assert _fetch(store, _ok).mode == "live"


def test_demo_snapshot_is_not_served_as_live_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    store = FeeStore(cache_ttl_sec=600)
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    assert store.get_snapshot().mode == "demo"
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    assert _fetch(store, _ok, force=False).mode == "live"


def test_peek_never_triggers_upstream() -> None:
    store = FeeStore()
    with patch("btc_fee_light.fees._http_get_json", side_effect=AssertionError("no I/O")):
        assert store.peek() is None


def test_age_seconds_is_never_negative() -> None:
    snap = _fetch(FeeStore(), _ok)
    updated = datetime.fromisoformat(snap.updated_at)
    assert snap.age_seconds(now=updated + timedelta(seconds=90)) == pytest.approx(90.0)
    assert snap.age_seconds(now=updated - timedelta(hours=1)) == 0.0
    assert snap.age_seconds(now=datetime.now(UTC)) >= 0.0

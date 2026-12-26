"""Fee trend and the bounded sample buffer behind it."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from unittest import mock

import pytest

from btc_fee_light.fees import TREND_WINDOW, FeeStore, HistorySample, fee_trend


def samples(*rates: int, prefix: str = "live") -> list[HistorySample]:
    return [HistorySample(f"{prefix}-{n:04d}", rate, 0.1) for n, rate in enumerate(rates)]


@pytest.mark.parametrize(
    ("rates", "trend"),
    [
        ((), None),
        ((5,), None),
        ((5, 5), "stable"),
        ((5, 6), "rising"),
        ((6, 5), "falling"),
        ((100, 105, 104, 106), "stable"),
        ((100, 100, 110, 110), "rising"),
        ((20, 20, 2, 2), "falling"),
        ((2, 2, 2, 3), "stable"),
    ],
)
def test_trend(rates: tuple[int, ...], trend: str | None) -> None:
    assert fee_trend(samples(*rates), frozenset()) == trend


def test_only_the_recent_window_counts() -> None:
    old_spike = samples(*([500] * 100 + [3] * TREND_WINDOW))
    assert fee_trend(old_spike, frozenset()) == "stable"


def test_seeded_median_rates_are_not_compared_with_live_fastest_rates() -> None:
    seed = samples(2, 2, 2, 2, prefix="seed")
    seeded = frozenset(s.timestamp for s in seed)
    assert fee_trend(seed + samples(9), seeded) == "stable"
    assert fee_trend(seed + samples(9, 9), seeded) == "stable"
    assert fee_trend(seed + samples(9, 12), seeded) == "rising"


def _upstream(url: str, timeout: float = 5.0) -> object:
    if url.endswith("/fees/recommended"):
        return {"fastestFee": 9, "halfHourFee": 6, "hourFee": 4}
    if url.endswith("/prices"):
        return {"EUR": 100_000, "USD": 110_000}
    start = int(datetime(2026, 12, 13, tzinfo=UTC).timestamp())
    return [{"timestamp": start - i * 600, "extras": {"medianFee": 2}} for i in range(15)]


def test_the_store_remembers_which_samples_were_seeded(monkeypatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    store = FeeStore()
    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=_upstream):
        store.get_snapshot()
    _, history, seeded = store.history_view()
    assert (len(history), len(seeded)) == (16, 15)
    assert fee_trend(history, seeded) == "stable"


def test_buffer_stays_bounded_with_concurrent_readers_and_writers(monkeypatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    store = FeeStore()

    def refresh_and_read(_: int) -> int:
        store.get_snapshot(force_refresh=True)
        _, history, seeded = store.history_view()
        fee_trend(history, seeded)
        return len(history)

    with mock.patch("btc_fee_light.fees._http_get_json_any", side_effect=_upstream):
        with ThreadPoolExecutor(max_workers=8) as pool:
            sizes = list(pool.map(refresh_and_read, range(600)))
    assert max(sizes) <= 144
    # Single flight means fewer refreshes than calls, so fill the buffer itself to check the cap.
    store._history.extend(samples(*[1] * 500))
    assert len(store._history) == 144

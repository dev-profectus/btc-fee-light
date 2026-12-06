"""Edge cases for the SegWit consolidation calculator and traffic-light thresholds."""

from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from btc_fee_light.app import STORE, app
from btc_fee_light.fees import (
    UpstreamDataError,
    classify_traffic_light,
    compute_speed_estimate,
    estimate_consolidation_vbytes,
)

client = TestClient(app)


@pytest.mark.parametrize(("inputs", "vbytes"), [(1, 110), (2, 178), (200, 13642)])
def test_vbytes_formula_rounds_up_overhead(inputs: int, vbytes: int) -> None:
    # 10.5 vB overhead + 68 vB per P2WPKH input + 31 vB output, rounded up.
    assert estimate_consolidation_vbytes(inputs) == vbytes


def test_each_extra_input_costs_exactly_68_vbytes() -> None:
    sizes = [estimate_consolidation_vbytes(n) for n in range(2, 50)]
    assert all(b - a == 68 for a, b in zip(sizes, sizes[1:], strict=False))


@pytest.mark.parametrize(("rate", "expected"), [(0.0, 1), (0.2, 1), (1.0, 1), (1.01, 2), (7.5, 8)])
def test_fee_rate_never_underestimates(rate: float, expected: int) -> None:
    est = compute_speed_estimate(rate, 100, 100_000.0, 110_000.0)
    assert est.sat_per_vb == expected
    assert est.sats == expected * 100


@pytest.mark.parametrize("rate", [math.nan, math.inf, -math.inf])
def test_non_finite_fee_rate_is_rejected(rate: float) -> None:
    with pytest.raises(UpstreamDataError):
        compute_speed_estimate(rate, 100, 100_000.0, 110_000.0)


@pytest.mark.parametrize(
    ("eur", "light"),
    [(0.0, "green"), (0.50, "green"), (0.5001, "yellow"), (2.00, "yellow"), (2.0001, "red")],
)
def test_threshold_boundaries_are_inclusive(eur: float, light: str) -> None:
    assert classify_traffic_light(eur) == light


def test_custom_thresholds_are_respected() -> None:
    assert classify_traffic_light(0.30, green_max_eur=0.25, yellow_max_eur=0.40) == "yellow"
    assert classify_traffic_light(0.41, green_max_eur=0.25, yellow_max_eur=0.40) == "red"


@pytest.mark.parametrize(
    ("query", "status"),
    [("inputs=1", 422), ("inputs=2", 200), ("inputs=200", 200), ("inputs=201", 422),
     ("inputs=abc", 422), ("inputs=-5", 422), ("", 200)],
)
def test_consolidate_endpoint_input_bounds(
    monkeypatch: pytest.MonkeyPatch, query: str, status: int
) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    STORE.get_snapshot(force_refresh=True)
    resp = client.get(f"/api/consolidate?{query}")
    assert resp.status_code == status
    if status == 200:
        body = resp.json()
        assert body["vbytes"] == estimate_consolidation_vbytes(body["inputs"])
        assert body["fast"]["sats"] >= body["medium"]["sats"] >= body["economy"]["sats"]

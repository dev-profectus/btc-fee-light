"""Edge cases for strict mempool.space payload validation and Retry-After parsing."""

from __future__ import annotations

import math
from typing import Any

import pytest

from btc_fee_light.fees import UpstreamDataError, _parse_retry_after, _validate_payload

GOOD_FEES = {"fastestFee": 3, "halfHourFee": 2, "hourFee": 1}
GOOD_PRICES = {"EUR": 85_000.0, "USD": 92_000.0}


@pytest.mark.parametrize(
    "fees",
    [
        {**GOOD_FEES, "fastestFee": True},  # bool is an int subclass: must be refused
        {**GOOD_FEES, "fastestFee": "3"},
        {**GOOD_FEES, "halfHourFee": None},
        {**GOOD_FEES, "hourFee": math.nan},
        {**GOOD_FEES, "hourFee": math.inf},
        {**GOOD_FEES, "hourFee": 0.5},  # below 1 sat/vB
        {**GOOD_FEES, "hourFee": -1},
        {k: v for k, v in GOOD_FEES.items() if k != "hourFee"},
    ],
)
def test_invalid_fee_fields_are_rejected(fees: dict[str, Any]) -> None:
    with pytest.raises(UpstreamDataError):
        _validate_payload(fees, GOOD_PRICES)


@pytest.mark.parametrize(
    "prices",
    [
        {**GOOD_PRICES, "EUR": 0},  # strictly positive price required
        {**GOOD_PRICES, "USD": -1.0},
        {**GOOD_PRICES, "EUR": "85000"},
        {"EUR": 85_000.0},
        {},
    ],
)
def test_invalid_price_fields_are_rejected(prices: dict[str, Any]) -> None:
    with pytest.raises(UpstreamDataError):
        _validate_payload(GOOD_FEES, prices)


@pytest.mark.parametrize(("fees", "prices"), [([], GOOD_PRICES), (GOOD_FEES, None), ("x", "y")])
def test_non_object_payloads_are_rejected(fees: Any, prices: Any) -> None:
    with pytest.raises(UpstreamDataError):
        _validate_payload(fees, prices)


def test_extra_keys_are_ignored_and_minimum_fee_is_accepted() -> None:
    fees = {**GOOD_FEES, "economyFee": 1, "minimumFee": 1}
    data = _validate_payload(fees, {**GOOD_PRICES, "GBP": 1})
    assert (data.fastest, data.half_hour, data.hour) == (3, 2, 1)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("", None),
        ("120", 120.0),
        (" 1.5 ", 1.5),
        ("0", 0.0),
        ("-5", None),
        ("nan", None),
        ("inf", None),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),  # HTTP-date form falls back to default
    ],
)
def test_retry_after_parsing(header: str | None, expected: float | None) -> None:
    assert _parse_retry_after(header) == expected

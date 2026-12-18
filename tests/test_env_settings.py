"""Numeric settings with typos fall back to their defaults instead of breaking requests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_mod
from btc_fee_light import fees
from btc_fee_light.app import _alert_interval, app
from btc_fee_light.fees import env_float

BAD = ["abc", "nan", "inf", "-inf", "-1", "", "  ", "1e400", "0x10"]


@pytest.mark.parametrize("raw", BAD)
def test_env_float_falls_back_on_bad_values(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("SOME_SETTING", raw)
    assert env_float("SOME_SETTING", 2.5) == 2.5


@pytest.mark.parametrize(("raw", "expected"), [("0.75", 0.75), (" 3 ", 3.0), ("0", 0.0)])
def test_env_float_reads_good_values(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: float
) -> None:
    monkeypatch.setenv("SOME_SETTING", raw)
    assert env_float("SOME_SETTING", 2.5) == expected


@pytest.mark.parametrize("raw", BAD)
@pytest.mark.parametrize("name", ["GREEN_MAX_EUR", "YELLOW_MAX_EUR"])
def test_bad_thresholds_keep_the_api_up(
    monkeypatch: pytest.MonkeyPatch, name: str, raw: str
) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setenv(name, raw)
    monkeypatch.setattr(app_mod, "STORE", fees.FeeStore())
    response = TestClient(app).get("/api/fees")
    assert response.status_code == 200
    assert response.json()["thresholds_eur"] == {"green_max": 0.5, "yellow_max": 2.0}


@pytest.mark.parametrize("raw", ["inf", "nan", "0", "-5", "abc"])
def test_alert_interval_never_parks_or_spins(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("ALERT_CHECK_INTERVAL_SECONDS", raw)
    assert _alert_interval() == app_mod.STORE.ttl

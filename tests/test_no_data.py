"""Before the first good upstream reply there are no fees to show, only placeholders."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as web
from btc_fee_light import fees


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    def outage(url: str, timeout: float = 5.0) -> dict:
        raise OSError("upstream down")

    monkeypatch.setenv("FEE_LIGHT_MODE", "live")
    monkeypatch.setattr(fees, "_http_get_json", outage)
    monkeypatch.setattr(web, "STORE", fees.FeeStore())
    return TestClient(web.app)


@pytest.mark.parametrize(
    "query, label", [("", "unavailable"), ("?lang=pt&currency=usd", "indisponível")]
)
def test_the_badge_says_there_is_no_data(client: TestClient, query: str, label: str) -> None:
    assert client.get("/api/fees").json()["mode"] == "fallback"

    svg = client.get(f"/api/v1/badge.svg{query}").text

    assert label in svg
    assert "sat/vB" not in svg
    assert web.LIGHT_BADGE_COLORS["green"] not in svg

"""Security headers on every response, without breaking the badge's ETag revalidation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_mod
from btc_fee_light import fees
from btc_fee_light.app import API_HEADERS, SECURITY_HEADERS, app


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_mod, "STORE", fees.FeeStore())
    return TestClient(app)


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("GET", "/api/health"),
        ("HEAD", "/api/health"),
        ("GET", "/api/fees"),
        ("GET", "/api/v1/history"),
        ("GET", "/api/v1/estimate?inputs=2"),
        ("GET", "/api/v1/estimate?inputs=0"),
        ("GET", "/api/consolidate"),
        ("GET", "/api/metrics"),
        ("GET", "/api/nope"),
        ("POST", "/api/fees"),
    ],
)
def test_api_responses_carry_security_headers(client: TestClient, method: str, url: str) -> None:
    response = client.request(method, url)
    for name, value in {**SECURITY_HEADERS, **API_HEADERS}.items():
        assert response.headers.get(name) == value, (url, response.status_code, name)


def test_badge_keeps_no_cache_for_etag_revalidation(client: TestClient) -> None:
    first = client.get("/api/v1/badge.svg")
    assert first.headers["cache-control"] == "no-cache"
    again = client.get("/api/v1/badge.svg", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    for response in (first, again):
        for name, value in SECURITY_HEADERS.items():
            assert response.headers.get(name) == value


@pytest.mark.parametrize("url", ["/", "/static/app.js"])
def test_ui_is_not_framed_and_keeps_its_csp(client: TestClient, url: str) -> None:
    response = client.get(url)
    assert response.status_code == 200
    for name, value in SECURITY_HEADERS.items():
        assert response.headers.get(name) == value
    if url == "/":
        assert "default-src 'self'" in response.headers["content-security-policy"]

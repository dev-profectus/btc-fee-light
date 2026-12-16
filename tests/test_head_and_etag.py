"""HEAD support and conditional requests for the badge and health endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_module
from btc_fee_light.fees import FeeStore

client = TestClient(app_module.app)
BADGE = "/api/v1/badge.svg"


@pytest.fixture(autouse=True)
def _demo_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_module, "STORE", FeeStore())


@pytest.mark.parametrize(
    ("path", "content_type"),
    [(BADGE, "image/svg+xml"), ("/api/health", "application/json")],
)
def test_head_returns_the_get_headers(path: str, content_type: str) -> None:
    got = client.get(path)
    head = client.head(path)
    assert head.status_code == 200
    assert head.headers["content-type"].startswith(content_type)
    assert head.headers["content-length"] == got.headers["content-length"]


def test_head_badge_keeps_the_security_headers() -> None:
    head = client.head(BADGE)
    assert head.headers["cache-control"] == "no-cache"
    assert head.headers["x-content-type-options"] == "nosniff"


def test_etag_is_deterministic_and_follows_the_content() -> None:
    first = client.get(BADGE)
    etag = first.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert client.get(BADGE).headers["etag"] == etag
    assert client.head(BADGE).headers["etag"] == etag
    assert client.get(f"{BADGE}?currency=usd").headers["etag"] != etag


@pytest.mark.parametrize("header", ["{etag}", "W/{etag}", '"other", {etag}', "*"])
def test_matching_if_none_match_returns_304(header: str) -> None:
    etag = client.get(BADGE).headers["etag"]
    for request in (client.get, client.head):
        resp = request(BADGE, headers={"If-None-Match": header.format(etag=etag)})
        assert resp.status_code == 304
        assert resp.content == b""
        assert resp.headers["etag"] == etag
        assert resp.headers["cache-control"] == "no-cache"


def test_stale_if_none_match_returns_the_badge() -> None:
    resp = client.get(BADGE, headers={"If-None-Match": '"0123456789abcdef"'})
    assert resp.status_code == 200
    assert resp.content.startswith(b"<svg")

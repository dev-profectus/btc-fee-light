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

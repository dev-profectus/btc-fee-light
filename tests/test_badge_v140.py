"""v1.4.0: GET /api/v1/badge.svg Shields-style SVG traffic-light badge."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_module
from btc_fee_light.fees import FeeStore

client = TestClient(app_module.app)


def test_badge_svg_defaults_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_module, "STORE", FeeStore())

    resp = client.get("/api/v1/badge.svg")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/svg+xml")
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "BTC Fees" in resp.text
    assert "€" in resp.text
    assert "sat/vB" in resp.text
    root = ET.fromstring(resp.text)
    assert root.tag.endswith("svg")


def test_badge_svg_usd_and_pt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_module, "STORE", FeeStore())

    resp = client.get("/api/v1/badge.svg?currency=usd&lang=pt")
    assert resp.status_code == 200
    assert "Taxas BTC" in resp.text
    assert "$" in resp.text
    assert "sat/vB" in resp.text
    ET.fromstring(resp.text)


def test_badge_svg_rejects_invalid_params(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_module, "STORE", FeeStore())

    assert client.get("/api/v1/badge.svg?currency=gbp").status_code == 422
    assert client.get("/api/v1/badge.svg?lang=es").status_code == 422

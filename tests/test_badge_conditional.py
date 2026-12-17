"""Edge cases for HEAD and If-None-Match on /api/v1/badge.svg."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_module
from btc_fee_light.app import etag_matches
from btc_fee_light.fees import FeeStore

client = TestClient(app_module.app)
BADGE = "/api/v1/badge.svg"
TAG = '"0123456789abcdef"'


@pytest.fixture(autouse=True)
def _demo_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_module, "STORE", FeeStore())


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, False),
        ("", False),
        (TAG, True),
        (f"  {TAG}  ", True),
        (f'"a", W/{TAG}', True),
        ("*", True),
        ('"a", *', True),
        ("0123456789abcdef", False),  # unquoted
        (f"w/{TAG}", False),  # the weak prefix is case-sensitive
        ('"0123456789abcde"', False),  # prefix of the tag
        ('"0123456789abcdef0"', False),
        (",,", False),
    ],
)
def test_etag_matches(header: str | None, expected: bool) -> None:
    assert etag_matches(header, TAG) is expected


def test_etag_is_a_quoted_16_hex_digest() -> None:
    etag = client.get(BADGE).headers["etag"]
    assert re.fullmatch(r'"[0-9a-f]{16}"', etag)


def test_each_badge_variant_has_its_own_etag() -> None:
    tags = {
        client.get(BADGE, params={"currency": currency, "lang": lang}).headers["etag"]
        for currency in ("eur", "usd")
        for lang in ("en", "pt")
    }
    assert len(tags) == 4


def test_etag_of_another_variant_does_not_revalidate() -> None:
    usd = client.get(BADGE, params={"currency": "usd"}).headers["etag"]
    resp = client.get(BADGE, headers={"If-None-Match": usd})
    assert resp.status_code == 200
    assert resp.content.startswith(b"<svg")


def test_head_with_stale_tag_returns_headers_without_body() -> None:
    get = client.get(BADGE)
    head = client.head(BADGE, headers={"If-None-Match": TAG})
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["etag"] == get.headers["etag"]
    assert head.headers["content-length"] == str(len(get.content))


def test_not_modified_keeps_nosniff_and_sends_no_svg() -> None:
    etag = client.get(BADGE).headers["etag"]
    resp = client.get(BADGE, headers={"If-None-Match": etag})
    assert resp.status_code == 304
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert not resp.headers.get("content-type", "").startswith("image/svg+xml")
    assert resp.headers.get("content-length", "0") == "0"


def test_invalid_query_wins_over_if_none_match() -> None:
    resp = client.get(BADGE, params={"currency": "gbp"}, headers={"If-None-Match": "*"})
    assert resp.status_code == 422
    assert "etag" not in resp.headers

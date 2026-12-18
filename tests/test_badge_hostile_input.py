"""The badge survives hostile If-None-Match headers and query strings."""

from __future__ import annotations

import xml.etree.ElementTree as ET  # nosec B405 - parses our own SVG output only

import pytest
from fastapi.testclient import TestClient

from btc_fee_light import app as app_mod
from btc_fee_light import fees
from btc_fee_light.app import app

URL = "/api/v1/badge.svg"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    monkeypatch.setattr(app_mod, "STORE", fees.FeeStore())
    return TestClient(app)


@pytest.mark.parametrize(
    "header",
    [
        "caf\xe9".encode("latin-1"),
        "\u20ac".encode(),
        b"\xff\xfe\x00",
        b"W/",
        b",,,,",
        b'"' * 4096,
        b"W/" * 2000,
    ],
    ids=["latin-1", "utf-8", "binary", "bare-weak", "empty-items", "quotes", "weak-prefixes"],
)
def test_garbage_if_none_match_serves_the_badge(client: TestClient, header: bytes) -> None:
    response = client.get(URL, headers={"If-None-Match": header})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")


def test_long_tag_list_still_revalidates(client: TestClient) -> None:
    etag = client.get(URL).headers["etag"]
    header = ", ".join(['"0000000000000000"'] * 5000 + [f"W/{etag}"])
    assert client.get(URL, headers={"If-None-Match": header}).status_code == 304


def test_unquoted_tag_is_not_a_match(client: TestClient) -> None:
    etag = client.get(URL).headers["etag"]
    response = client.get(URL, headers={"If-None-Match": etag.strip('"')})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "query",
    [
        "currency=%3Cscript%3E",
        "lang=%22%3E%3Csvg%20onload%3Dalert(1)%3E",
        "currency=eur&lang=en%00",
        "currency=" + "e" * 10_000,
    ],
)
def test_injected_query_values_are_rejected(client: TestClient, query: str) -> None:
    response = client.get(f"{URL}?{query}")
    assert response.status_code == 422
    # The validation error may echo the input, but only as JSON the browser will not sniff.
    assert response.headers["content-type"] == "application/json"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("query", ["", "currency=usd", "lang=pt", "currency=usd&lang=pt"])
def test_badge_is_well_formed_svg_without_active_content(client: TestClient, query: str) -> None:
    root = ET.fromstring(client.get(f"{URL}?{query}").text)  # nosec B314 - own output
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    for element in root.iter():
        assert not element.tag.endswith(("script", "foreignObject"))
        assert not any(name.lower().startswith("on") for name in element.attrib)

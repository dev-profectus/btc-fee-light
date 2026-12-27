"""GET /api/estimate."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from btc_fee_light.app import app
from btc_fee_light.fees import estimate_typed_vbytes


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("tx_type", "inputs", "outputs", "vbytes"),
    [
        ("segwit", 1, 2, 141),
        ("taproot", 1, 2, 154),
        ("legacy", 1, 2, 226),
        ("legacy", 2, 1, 340),
        ("legacy", 253, 1, 4 + 3 + 1 + 4 + 253 * 148 + 34),
    ],
)
def test_vbytes_by_type(tx_type: str, inputs: int, outputs: int, vbytes: int) -> None:
    assert estimate_typed_vbytes(tx_type, inputs, outputs) == vbytes


@pytest.mark.parametrize(("tx_type", "inputs", "outputs"), [("p2sh", 1, 1), ("legacy", 0, 1)])
def test_vbytes_rejects_what_it_cannot_size(tx_type: str, inputs: int, outputs: int) -> None:
    with pytest.raises(ValueError):
        estimate_typed_vbytes(tx_type, inputs, outputs)


def test_estimate_endpoint_prices_each_cached_rate(client: TestClient) -> None:
    body = client.get("/api/estimate?type=legacy&inputs=2&outputs=2").json()

    assert body["vbytes"] == 374
    assert body["mode"] == "demo"
    assert body["fast"]["sats"] == 3 * 374
    assert body["medium"]["sats"] == 2 * 374
    assert body["economy"]["sats"] == 374


def test_estimate_defaults_to_a_normal_segwit_transfer(client: TestClient) -> None:
    body = client.get("/api/estimate").json()

    assert (body["type"], body["inputs"], body["outputs"], body["vbytes"]) == ("segwit", 1, 2, 141)


@pytest.mark.parametrize(
    "query",
    [
        "type=p2sh",
        "type=SegWit",
        "inputs=0",
        "inputs=501",
        "inputs=1.5",
        "inputs=" + "9" * 400,
        "outputs=0",
        "outputs=51",
    ],
)
def test_estimate_rejects_values_outside_the_limits(client: TestClient, query: str) -> None:
    assert client.get(f"/api/estimate?{query}").status_code == 422

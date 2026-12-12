"""v1.2.0: exact P2WPKH/P2TR/P2SH-P2WPKH vByte math and GET /api/v1/estimate validation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from btc_fee_light.app import STORE, app
from btc_fee_light.fees import (
    INPUT_WEIGHT,
    OUTPUT_BYTES,
    SCRIPT_TYPES,
    STANDARD_SEGWIT_VBYTES,
    classify_traffic_light,
    compute_speed_estimate,
    estimate_consolidation_vbytes,
    estimate_tx_vbytes,
)

client = TestClient(app)


@pytest.fixture
def demo_store(monkeypatch: pytest.MonkeyPatch):
    """Deterministic cached snapshot (demo mode: 3/2/1 sat/vB, BTC = 85 000 EUR / 92 000 USD)."""
    monkeypatch.setenv("FEE_LIGHT_MODE", "demo")
    return STORE.get_snapshot(force_refresh=True)


# --- vByte math --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("script_type", "inputs", "vbytes"),
    [
        ("p2wpkh", 1, 110),
        ("p2wpkh", 2, 178),
        ("p2wpkh", 10, 722),
        ("p2wpkh", 200, 13642),
        ("p2wpkh", 252, 17178),
        ("p2wpkh", 253, 17248),
        ("p2tr", 1, 111),
        ("p2tr", 2, 169),
        ("p2tr", 10, 629),
        ("p2tr", 200, 11554),
        ("p2tr", 252, 14544),
        ("p2tr", 253, 14603),
        ("p2sh", 1, 134),
        ("p2sh", 2, 225),
        ("p2sh", 10, 953),
        ("p2sh", 200, 18243),
        ("p2sh", 252, 22975),
        ("p2sh", 253, 23068),
    ],
)
def test_consolidation_vbytes_are_exact(script_type: str, inputs: int, vbytes: int) -> None:
    assert estimate_consolidation_vbytes(inputs, script_type) == vbytes
    assert estimate_tx_vbytes(inputs, 1, script_type) == vbytes


def test_weight_components_match_bip141_sizes() -> None:
    # 4 x non-witness bytes + witness bytes per input
    assert INPUT_WEIGHT == {
        "p2wpkh": 4 * 41 + (1 + 1 + 72 + 1 + 33),
        "p2tr": 4 * 41 + (1 + 1 + 64),
        "p2sh": 4 * (36 + 1 + 23 + 4) + (1 + 1 + 72 + 1 + 33),
    }
    assert OUTPUT_BYTES == {"p2wpkh": 8 + 1 + 22, "p2tr": 8 + 1 + 34, "p2sh": 8 + 1 + 23}
    assert set(SCRIPT_TYPES) == {"p2wpkh", "p2tr", "p2sh"}


@pytest.mark.parametrize(
    ("script_type", "per_input_vb"),
    [("p2wpkh", 68.0), ("p2tr", 57.5), ("p2sh", 91.0)],
)
def test_marginal_cost_per_input(script_type: str, per_input_vb: float) -> None:
    sizes = [estimate_tx_vbytes(n, 1, script_type) for n in range(1, 252)]
    deltas = {b - a for a, b in zip(sizes, sizes[1:], strict=False)}
    # whole vBytes after rounding: P2TR alternates between 57 and 58 (57.5 vB per input)
    assert deltas == {int(per_input_vb)} | ({int(per_input_vb) + 1} if per_input_vb % 1 else set())
    # exact average over an even span, independent of rounding
    assert (sizes[200] - sizes[0]) / 200 == per_input_vb


@pytest.mark.parametrize("script_type", ["p2wpkh", "p2tr", "p2sh"])
def test_compact_size_varint_grows_at_253_inputs(script_type: str) -> None:
    per_input = INPUT_WEIGHT[script_type] / 4
    jump = estimate_tx_vbytes(253, 1, script_type) - estimate_tx_vbytes(252, 1, script_type)
    # one more input plus 2 extra non-witness bytes for the 3-byte CompactSize count
    assert jump in (int(per_input + 2), int(per_input + 2) + 1)
    assert (estimate_tx_vbytes(254, 1, script_type) - estimate_tx_vbytes(252, 1, script_type)) == (
        2 * per_input + 2
    )


@pytest.mark.parametrize(("script_type", "out_vb"), [("p2wpkh", 31), ("p2tr", 43), ("p2sh", 32)])
def test_each_output_adds_its_script_size(script_type: str, out_vb: int) -> None:
    sizes = [estimate_tx_vbytes(5, n, script_type) for n in range(1, 51)]
    assert all(b - a == out_vb for a, b in zip(sizes, sizes[1:], strict=False))


def test_standard_transfer_constant_is_one_input_two_outputs() -> None:
    assert estimate_tx_vbytes(1, 2, "p2wpkh") == STANDARD_SEGWIT_VBYTES == 141
    assert estimate_tx_vbytes(1, 2, "p2tr") == 154
    assert estimate_tx_vbytes(1, 2, "p2sh") == 166


def test_vbytes_default_to_native_segwit() -> None:
    assert estimate_consolidation_vbytes(10) == estimate_tx_vbytes(10) == 722


@pytest.mark.parametrize(
    ("inputs", "outputs", "script_type"),
    [(0, 1, "p2wpkh"), (1, 0, "p2wpkh"), (-3, 1, "p2tr"), (1, 1, "p2pkh"), (1, 1, "P2TR")],
)
def test_invalid_transaction_shapes_raise(inputs: int, outputs: int, script_type: str) -> None:
    with pytest.raises(ValueError):
        estimate_tx_vbytes(inputs, outputs, script_type)


# --- /api/consolidate script_type ----------------------------------------------------------


@pytest.mark.parametrize("script_type", ["p2wpkh", "p2tr", "p2sh"])
def test_consolidate_accepts_script_type(demo_store, script_type: str) -> None:
    resp = client.get(f"/api/consolidate?inputs=12&script_type={script_type}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["script_type"] == script_type
    assert body["vbytes"] == estimate_consolidation_vbytes(12, script_type)
    assert body["medium"]["sats"] == 2 * body["vbytes"]


def test_consolidate_defaults_to_p2wpkh(demo_store) -> None:
    body = client.get("/api/consolidate?inputs=10").json()
    assert body["script_type"] == "p2wpkh"
    assert body["vbytes"] == 722


@pytest.mark.parametrize("script_type", ["p2pkh", "P2WPKH", "taproot", ""])
def test_consolidate_rejects_unknown_script_type(demo_store, script_type: str) -> None:
    assert client.get(f"/api/consolidate?inputs=10&script_type={script_type}").status_code == 422


# --- GET /api/v1/estimate ------------------------------------------------------------------


def test_estimate_response_shape_and_math(demo_store) -> None:
    resp = client.get("/api/v1/estimate?inputs=10&outputs=2&script_type=p2tr")
    assert resp.status_code == 200
    body = resp.json()

    vbytes = estimate_tx_vbytes(10, 2, "p2tr")
    assert vbytes == 672
    medium = compute_speed_estimate(demo_store.medium.sat_per_vb, vbytes, 85_000.0, 92_000.0)
    assert body == {
        "inputs": 10,
        "outputs": 2,
        "script_type": "p2tr",
        "vbytes": 672,
        "sat_per_vb": 2,
        "sats": 1344,
        "eur": medium.eur,
        "usd": medium.usd,
        "light": classify_traffic_light(medium.eur),
        "network_light": demo_store.light,
        "mode": "demo",
        "speeds": {
            "fast": {"sat_per_vb": 3, "sats": 2016, "eur": 1.71, "usd": 1.85},
            "medium": {"sat_per_vb": 2, "sats": 1344, "eur": 1.14, "usd": 1.24},
            "economy": {"sat_per_vb": 1, "sats": 672, "eur": 0.57, "usd": 0.62},
        },
    }
    assert body["light"] == "yellow"  # 1.14 EUR for this transaction
    assert body["network_light"] == "green"  # standard transfer is still cheap


def test_estimate_defaults(demo_store) -> None:
    body = client.get("/api/v1/estimate").json()
    assert (body["inputs"], body["outputs"], body["script_type"]) == (1, 1, "p2wpkh")
    assert body["vbytes"] == 110


def test_estimate_light_uses_configured_thresholds(
    demo_store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GREEN_MAX_EUR", "5.00")
    monkeypatch.setenv("YELLOW_MAX_EUR", "50.00")
    STORE.get_snapshot(force_refresh=True)
    body = client.get("/api/v1/estimate?inputs=500&outputs=50&script_type=p2sh").json()
    assert body["eur"] > 50.0
    assert body["light"] == "red"
    small = client.get("/api/v1/estimate?inputs=10&script_type=p2tr").json()
    assert small["light"] == "green"


def test_estimate_uses_the_cached_snapshot(demo_store, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []
    original = STORE.get_snapshot

    def spy(*, force_refresh: bool = False):
        calls.append(force_refresh)
        return original(force_refresh=force_refresh)

    monkeypatch.setattr(STORE, "get_snapshot", spy)
    client.get("/api/v1/estimate?inputs=3")
    client.get("/api/v1/estimate?inputs=4")
    assert calls == [False, False]


@pytest.mark.parametrize(
    ("query", "vbytes"),
    [
        # weight = 4 x (version 4 + CompactSize in/out + locktime 4) + 2 + inputs + 4 x outputs
        ("inputs=1&outputs=1", 110),  # 42 + 272 + 124 = 438 WU
        ("inputs=500&outputs=1", 34044),  # 48 + 2 + 136000 + 124 = 136174 WU
        ("inputs=1&outputs=50", 1629),  # 42 + 272 + 6200 = 6514 WU
        ("inputs=500&outputs=50&script_type=p2wpkh", 35563),  # 142250 WU
        ("inputs=500&outputs=50&script_type=p2tr", 30913),  # 50 + 115000 + 8600 WU
        ("inputs=500&outputs=50&script_type=p2sh", 47113),  # 50 + 182000 + 6400 WU
    ],
)
def test_estimate_accepts_bounds(demo_store, query: str, vbytes: int) -> None:
    resp = client.get(f"/api/v1/estimate?{query}")
    assert resp.status_code == 200
    assert resp.json()["vbytes"] == vbytes


@pytest.mark.parametrize(
    "query",
    [
        "inputs=0",
        "inputs=-1",
        "inputs=501",
        "inputs=abc",
        "inputs=1.5",
        "inputs=",
        "inputs=1e3",
        "outputs=0",
        "outputs=51",
        "outputs=two",
        "script_type=p2pkh",
        "script_type=P2TR",
        "script_type=p2sh-p2wpkh",
        "script_type=",
    ],
)
def test_estimate_rejects_out_of_bounds_and_invalid_values(demo_store, query: str) -> None:
    resp = client.get(f"/api/v1/estimate?{query}")
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail and detail[0]["loc"][0] == "query"
    assert "Traceback" not in resp.text

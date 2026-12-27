"""What the page shows without data and when a refresh fails (runs app.js under Node)."""

from __future__ import annotations

import json
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

from btc_fee_light.app import STATIC_APP_JS

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node.js")

TIER = {"eur": 0.24, "usd": 0.26, "sats": 282, "sat_per_vb": 2}
LIVE = {
    "mode": "live",
    "light": "green",
    "btc_eur": 85000.0,
    "btc_usd": 92000.0,
    "standard_vbytes": 141,
    "fast": TIER,
    "medium": TIER,
    "economy": TIER,
    "history": [],
}


def _show(*answers: dict | None) -> list[dict[str, str]]:
    harness = Path(__file__).with_name("page_harness.js")
    run = subprocess.run(  # nosec B603
        [str(NODE), str(harness), str(STATIC_APP_JS), json.dumps(answers)],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    return json.loads(run.stdout)


def test_placeholder_fees_are_not_shown_as_a_green_light() -> None:
    [page] = _show({**LIVE, "mode": "fallback"})

    assert page["lamp"] == "lamp off"
    assert "Sem dados" in page["headline"]
    assert page["speedsGrid"] == page["estGrid"] == page["consGrid"] == ""


def test_live_fees_replace_the_no_data_state() -> None:
    _, page = _show({**LIVE, "mode": "fallback"}, LIVE)

    assert page["lamp"] == "lamp green"
    assert page["speedsGrid"] and page["estGrid"] and page["consGrid"]


def test_a_failed_refresh_is_said_until_one_works() -> None:
    _, failed, back = _show(LIVE, None, LIVE)

    assert failed["lamp"] == "lamp green"  # the last reply stays on screen
    assert "sem ligação" in failed["meta"]
    assert "sem ligação" not in back["meta"]


def test_a_first_load_that_fails_is_not_left_blank() -> None:
    [page] = _show(None)

    assert "sem ligação" in page["meta"]

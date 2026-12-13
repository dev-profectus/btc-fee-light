"""FastAPI application for btc-fee-light."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse

from btc_fee_light import __version__
from btc_fee_light.fees import (
    STANDARD_SEGWIT_VBYTES,
    FeeStore,
    classify_traffic_light,
    compute_speed_estimate,
    estimate_consolidation_vbytes,
    estimate_tx_vbytes,
    summarize_history,
)
from btc_fee_light.notifier import GreenFeeNotifier

STATIC_INDEX = Path(__file__).parent / "static" / "index.html"
STATIC_APP_JS = STATIC_INDEX.with_name("app.js")
LIGHT_CODE = {"green": 0, "yellow": 1, "red": 2}
CSP_HEADER = (
    "default-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'"
)

STORE = FeeStore()
NOTIFIER = GreenFeeNotifier()
LOGGER = logging.getLogger("btc_fee_light")


def run_alert_cycle() -> bool:
    """Refresh fees and evaluate the Telegram alert once (blocking; run in a thread)."""
    return NOTIFIER.maybe_notify(STORE.get_snapshot())


def _alert_interval() -> float:
    raw = os.getenv("ALERT_CHECK_INTERVAL_SECONDS", "").strip()
    try:
        value = float(raw) if raw else STORE.ttl
    except ValueError:
        value = STORE.ttl
    return value if value > 0 else STORE.ttl


async def _alert_loop(interval: float) -> None:
    """Evaluate fees every interval, independent of any HTTP client polling /api/fees."""
    while True:
        try:
            await asyncio.to_thread(run_alert_cycle)
        except Exception:  # keep the loop alive on any unexpected error
            LOGGER.exception("Background fee/alert cycle failed")
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_alert_loop(_alert_interval()))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="btc-fee-light",
    version=__version__,
    description="Zero-jargon Bitcoin network fee traffic light in EUR/USD/sats.",
    lifespan=lifespan,
)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index() -> HTMLResponse:
    """Serve the bilingual PT-PT/EN traffic-light UI with strict security headers."""
    html = STATIC_INDEX.read_text(encoding="utf-8")
    return HTMLResponse(
        content=html,
        headers={
            "Content-Security-Policy": CSP_HEADER,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/static/app.js", include_in_schema=False)
def app_js() -> FileResponse:
    """The UI script, served from a file so the CSP needs no 'unsafe-inline' scripts."""
    return FileResponse(
        STATIC_APP_JS,
        media_type="text/javascript; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    """Liveness check for container healthchecks and Uptime Kuma (never calls upstream)."""
    snap = STORE.peek()
    return {"status": "ok", "version": __version__, "mode": snap.mode if snap else "starting"}


@app.get("/api/fees")
def get_fees() -> dict[str, Any]:
    """Return current Bitcoin fee traffic light, EUR/USD/sats costs, and 24h history."""
    # Telegram alerts are evaluated by the background task, not on the request path.
    return STORE.get_snapshot().to_dict()


@app.get("/api/v1/history")
def history() -> dict[str, Any]:
    """Cached sparkline samples with min/avg/max statistics (never calls upstream).

    Empty until the first snapshot exists, and while only placeholder data is available.
    """
    snap = STORE.peek()
    points = snap.history if snap else []
    return {
        "mode": snap.mode if snap else "starting",
        "updated_at": snap.updated_at if snap else None,
        "standard_vbytes": STANDARD_SEGWIT_VBYTES,
        "points": [asdict(point) for point in points],
        "stats": summarize_history(
            points, snap.btc_eur if snap else 0.0, snap.btc_usd if snap else 0.0
        ),
    }


@app.get("/api/consolidate")
def consolidate_estimate(
    inputs: int = Query(default=10, ge=2, le=200),
    script_type: Literal["p2wpkh", "p2tr", "p2sh"] = Query(default="p2wpkh"),
) -> dict[str, Any]:
    """Estimate cost to consolidate N inputs (P2WPKH, P2TR or P2SH-P2WPKH) into 1 UTXO."""
    snap = STORE.get_snapshot()
    vbytes = estimate_consolidation_vbytes(inputs, script_type)
    return {
        "inputs": inputs,
        "outputs": 1,
        "script_type": script_type,
        "vbytes": vbytes,
        "light": snap.light,
        "fast": compute_speed_estimate(
            snap.fast.sat_per_vb, vbytes, snap.btc_eur, snap.btc_usd
        ).__dict__,
        "medium": compute_speed_estimate(
            snap.medium.sat_per_vb, vbytes, snap.btc_eur, snap.btc_usd
        ).__dict__,
        "economy": compute_speed_estimate(
            snap.economy.sat_per_vb, vbytes, snap.btc_eur, snap.btc_usd
        ).__dict__,
    }


@app.get("/api/v1/estimate")
def estimate(
    inputs: int = Query(default=1, ge=1, le=500, description="Number of inputs (UTXOs)."),
    outputs: int = Query(default=1, ge=1, le=50, description="Number of outputs."),
    script_type: Literal["p2wpkh", "p2tr", "p2sh"] = Query(
        default="p2wpkh",
        description="p2wpkh (Native SegWit), p2tr (Taproot) or p2sh (Nested SegWit P2SH-P2WPKH).",
    ),
) -> dict[str, Any]:
    """Estimate vBytes and fee (sats/EUR/USD) for a custom single-key transaction.

    Uses the cached fee snapshot (never an extra upstream call). Top-level cost fields use
    the normal (~30 min) rate; ``light`` classifies that cost against the configured
    thresholds, while ``network_light`` is the overall network traffic light.
    """
    snap = STORE.get_snapshot()
    vbytes = estimate_tx_vbytes(inputs, outputs, script_type)
    speeds = {
        name: compute_speed_estimate(tier.sat_per_vb, vbytes, snap.btc_eur, snap.btc_usd)
        for name, tier in (("fast", snap.fast), ("medium", snap.medium), ("economy", snap.economy))
    }
    medium = speeds["medium"]
    return {
        "inputs": inputs,
        "outputs": outputs,
        "script_type": script_type,
        "vbytes": vbytes,
        "sat_per_vb": medium.sat_per_vb,
        "sats": medium.sats,
        "eur": medium.eur,
        "usd": medium.usd,
        "light": classify_traffic_light(
            medium.eur,
            green_max_eur=snap.thresholds_eur["green_max"],
            yellow_max_eur=snap.thresholds_eur["yellow_max"],
        ),
        "network_light": snap.light,
        "mode": snap.mode,
        "speeds": {name: est.__dict__ for name, est in speeds.items()},
    }


@app.get("/api/metrics", response_class=PlainTextResponse)
def prometheus_metrics() -> PlainTextResponse:
    """Expose Bitcoin fee gauges in Prometheus plaintext exposition format."""
    snap = STORE.get_snapshot()
    lines = [
        "# HELP btc_fee_fastest_sat_vb Recommended fast fee rate (~10 min) in sat/vB.",
        "# TYPE btc_fee_fastest_sat_vb gauge",
        f"btc_fee_fastest_sat_vb {snap.fast.sat_per_vb}",
        "# HELP btc_fee_medium_sat_vb Recommended normal fee rate (~30 min) in sat/vB.",
        "# TYPE btc_fee_medium_sat_vb gauge",
        f"btc_fee_medium_sat_vb {snap.medium.sat_per_vb}",
        "# HELP btc_fee_economy_sat_vb Recommended economy fee rate (~1h) in sat/vB.",
        "# TYPE btc_fee_economy_sat_vb gauge",
        f"btc_fee_economy_sat_vb {snap.economy.sat_per_vb}",
        "# HELP btc_fee_standard_tx_eur Estimated EUR cost for a standard SegWit transfer.",
        "# TYPE btc_fee_standard_tx_eur gauge",
        f"btc_fee_standard_tx_eur {snap.medium.eur}",
        "# HELP btc_fee_light_status Traffic light state (0=green, 1=yellow, 2=red).",
        "# TYPE btc_fee_light_status gauge",
        f"btc_fee_light_status {LIGHT_CODE.get(snap.light, 1)}",
        "# HELP btc_fee_upstream_up 1 if the snapshot holds fresh live mempool.space data.",
        "# TYPE btc_fee_upstream_up gauge",
        f"btc_fee_upstream_up {1 if snap.mode == 'live' else 0}",
        "# HELP btc_fee_snapshot_age_seconds Seconds since the served snapshot was built.",
        "# TYPE btc_fee_snapshot_age_seconds gauge",
        f"btc_fee_snapshot_age_seconds {snap.age_seconds():.1f}",
        "",
    ]
    return PlainTextResponse(
        "\n".join(lines),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )

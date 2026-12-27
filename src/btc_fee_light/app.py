"""FastAPI application for btc-fee-light."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response

from btc_fee_light import __version__
from btc_fee_light.fees import (
    STANDARD_SEGWIT_VBYTES,
    FeeStore,
    HistorySample,
    classify_traffic_light,
    compute_speed_estimate,
    env_float,
    estimate_consolidation_vbytes,
    estimate_tx_vbytes,
    estimate_typed_vbytes,
    fee_trend,
    summarize_history,
)
from btc_fee_light.notifier import GreenFeeNotifier

STATIC_INDEX = Path(__file__).parent / "static" / "index.html"
STATIC_APP_JS = STATIC_INDEX.with_name("app.js")
LIGHT_CODE = {"green": 0, "yellow": 1, "red": 2}
LIGHT_BADGE_COLORS = {
    "green": "#16a34a",
    "yellow": "#ca8a04",
    "red": "#dc2626",
}
BADGE_LABELS = {
    "en": "BTC Fees",
    "pt": "Taxas BTC",
}
# "fallback" holds fixed placeholder rates, which would read as a green light.
NO_DATA_VALUES = {"en": "unavailable", "pt": "indisponível"}
NO_DATA_COLOR = "#64748b"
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


def etag_matches(header: str | None, etag: str) -> bool:
    """True when an If-None-Match header names this ETag (weak comparison, RFC 9110 13.1.2)."""
    if not header:
        return False
    tags = [tag.strip() for tag in header.split(",")]
    return "*" in tags or etag in (tag.removeprefix("W/") for tag in tags)


def run_alert_cycle() -> bool:
    """Refresh fees and evaluate the Telegram alert once (blocking; run in a thread)."""
    return NOTIFIER.maybe_notify(STORE.get_snapshot())


def _alert_interval() -> float:
    # Infinity would park the alert loop after its first cycle; 0 would spin it.
    value = env_float("ALERT_CHECK_INTERVAL_SECONDS", STORE.ttl)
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


# Every response (errors included). Routes that set their own value keep it.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
# JSON and metrics are rebuilt from the cached snapshot on each call; the badge keeps its
# own "no-cache" so dashboards can revalidate it with its ETag.
API_HEADERS = {"Cache-Control": "no-store"}


@app.middleware("http")
async def _security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    extra = API_HEADERS if request.url.path.startswith("/api/") else {}
    for name, value in {**SECURITY_HEADERS, **extra}.items():
        response.headers.setdefault(name, value)
    return response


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
@app.head("/api/health", include_in_schema=False)
async def health() -> dict[str, str]:
    """Liveness check for container healthchecks and Uptime Kuma (never calls upstream).

    A coroutine, so that it needs none of the threads that requests for fees may be holding.
    """
    snap = STORE.peek()
    return {"status": "ok", "version": __version__, "mode": snap.mode if snap else "starting"}


@app.get("/api/fees")
def get_fees() -> dict[str, Any]:
    """Return current Bitcoin fee traffic light, EUR/USD/sats costs, and recent history."""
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


@app.get("/api/history")
def recent_history(limit: int = Query(default=30, ge=1, le=144)) -> dict[str, Any]:
    """Fee trend and the newest samples (never calls upstream).

    ``trend`` compares the newer and older half of the recent samples, whatever ``limit`` is;
    it is None until there are two, and while only placeholder data is available.
    """
    snap, samples, seeded = STORE.history_view()
    if snap is None or snap.mode == "fallback":
        samples = []
    recent: list[HistorySample] = samples[-limit:]
    return {
        "mode": snap.mode if snap else "starting",
        "updated_at": snap.updated_at if snap else None,
        "trend": fee_trend(samples, seeded),
        "samples": [asdict(sample) for sample in recent],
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


@app.get("/api/estimate")
def estimate_by_type(
    tx_type: Literal["segwit", "taproot", "legacy"] = Query(
        default="segwit",
        alias="type",
        description="segwit (P2WPKH), taproot (P2TR) or legacy (P2PKH).",
    ),
    inputs: int = Query(default=1, ge=1, le=500, description="Number of inputs (UTXOs)."),
    outputs: int = Query(default=2, ge=1, le=50, description="Number of outputs."),
) -> dict[str, Any]:
    """vBytes and fee in sats/EUR/USD of a typical transaction, at each cached fee rate."""
    snap = STORE.get_snapshot()
    vbytes = estimate_typed_vbytes(tx_type, inputs, outputs)
    return {
        "type": tx_type,
        "inputs": inputs,
        "outputs": outputs,
        "vbytes": vbytes,
        "mode": snap.mode,
        "updated_at": snap.updated_at,
        **{
            name: asdict(
                compute_speed_estimate(tier.sat_per_vb, vbytes, snap.btc_eur, snap.btc_usd)
            )
            for name, tier in (
                ("fast", snap.fast),
                ("medium", snap.medium),
                ("economy", snap.economy),
            )
        },
    }


@app.get("/api/v1/badge.svg")
@app.head("/api/v1/badge.svg", include_in_schema=False)
def fee_badge_svg(
    currency: Literal["eur", "usd"] = Query(default="eur"),
    lang: Literal["en", "pt"] = Query(default="en"),
    if_none_match: str | None = Header(default=None),
) -> Response:
    """Return a compact Shields-style SVG traffic-light badge from the cached snapshot."""
    snap = STORE.get_snapshot()
    label = BADGE_LABELS[lang]
    if currency == "usd":
        price_str = f"${snap.medium.usd:.2f}"
    else:
        price_str = f"{snap.medium.eur:.2f} €"
    value = f"{price_str} · {snap.medium.sat_per_vb} sat/vB"
    color = LIGHT_BADGE_COLORS.get(snap.light, NO_DATA_COLOR)
    if snap.mode == "fallback":
        value, color = NO_DATA_VALUES[lang], NO_DATA_COLOR

    safe_label = html.escape(label)
    safe_value = html.escape(value)
    label_width = max(68, len(label) * 7 + 16)
    value_width = max(112, len(value) * 7 + 18)
    total_width = label_width + value_width
    label_x = label_width / 2
    value_x = label_width + (value_width / 2)

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_width}" height="20" '
        f'role="img" aria-label="{safe_label}: {safe_value}">'
        f"<title>{safe_label}: {safe_value}</title>"
        '<linearGradient id="s" x2="0" y2="100%">'
        '<stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        '<stop offset="1" stop-opacity=".1"/>'
        "</linearGradient>"
        f'<clipPath id="r"><rect width="{total_width}" height="20" rx="3" fill="#fff"/></clipPath>'
        '<g clip-path="url(#r)">'
        f'<rect width="{label_width}" height="20" fill="#1e293b"/>'
        f'<rect x="{label_width}" width="{value_width}" height="20" fill="{color}"/>'
        f'<rect width="{total_width}" height="20" fill="url(#s)"/>'
        "</g>"
        '<g fill="#fff" text-anchor="middle" '
        'font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        'text-rendering="geometricPrecision" font-size="11">'
        f'<text x="{label_x:.1f}" y="14">{safe_label}</text>'
        f'<text x="{value_x:.1f}" y="14" font-weight="bold">{safe_value}</text>'
        "</g></svg>"
    )
    # The tag depends only on the rendered badge, so it changes exactly when the badge does.
    etag = f'"{hashlib.sha256(svg.encode("utf-8")).hexdigest()[:16]}"'
    headers = {
        "Cache-Control": "no-cache",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
    }
    if etag_matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=svg, media_type="image/svg+xml; charset=utf-8", headers=headers)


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

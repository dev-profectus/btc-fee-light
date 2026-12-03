"""Bitcoin fee estimator, SegWit vByte calculator, and mempool.space client."""

from __future__ import annotations

import http.client
import json
import math
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

STANDARD_SEGWIT_VBYTES = 141  # 1 P2WPKH input + 2 P2WPKH outputs
SATOSHIS_PER_BTC = 100_000_000


@dataclass(frozen=True)
class SpeedEstimate:
    """Fee cost for one confirmation speed tier."""

    sat_per_vb: int
    sats: int
    eur: float
    usd: float


@dataclass(frozen=True)
class HistorySample:
    """Compact historical point for the 24h fee sparkline."""

    timestamp: str
    fastest_sat_vb: int
    standard_eur: float


@dataclass(frozen=True)
class FeeSnapshot:
    """Aggregated traffic-light fee snapshot returned by GET /api/fees."""

    mode: str
    light: str  # "green" | "yellow" | "red"
    updated_at: str
    btc_eur: float
    btc_usd: float
    standard_vbytes: int
    thresholds_eur: dict[str, float]
    fast: SpeedEstimate
    medium: SpeedEstimate
    economy: SpeedEstimate
    history: list[HistorySample]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def estimate_consolidation_vbytes(inputs: int) -> int:
    """Calculate Native SegWit (P2WPKH) vBytes for N inputs -> 1 output."""
    return math.ceil(10.5 + (inputs * 68) + 31)


def compute_speed_estimate(
    sat_per_vb: int,
    vbytes: int,
    btc_eur: float,
    btc_usd: float,
) -> SpeedEstimate:
    """Convert sat/vB and transaction vBytes into sats, EUR, and USD."""
    rate = max(1, int(sat_per_vb))
    sats = rate * vbytes
    btc = sats / SATOSHIS_PER_BTC
    return SpeedEstimate(
        sat_per_vb=rate,
        sats=sats,
        eur=round(btc * btc_eur, 2),
        usd=round(btc * btc_usd, 2),
    )


def classify_traffic_light(
    standard_eur: float,
    *,
    green_max_eur: float = 0.50,
    yellow_max_eur: float = 2.00,
) -> str:
    """Classify current standard transfer cost into green/yellow/red."""
    if standard_eur <= green_max_eur:
        return "green"
    if standard_eur <= yellow_max_eur:
        return "yellow"
    return "red"


def _http_get_json_any(url: str, timeout: float = 5.0) -> Any:
    """Fetch JSON (object or list) via stdlib http.client (avoids urllib B310)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid API URL: {url}")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    conn_cls = (
        http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    )
    conn = conn_cls(parsed.hostname, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"User-Agent": "btc-fee-light/1.0.0"})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 300:
            raise OSError(f"Upstream HTTP {resp.status}")
        return json.loads(body)
    finally:
        conn.close()


def _http_get_json(url: str, timeout: float = 5.0) -> dict[str, Any]:
    """Fetch a JSON object over HTTP/HTTPS."""
    data = _http_get_json_any(url, timeout=timeout)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object from upstream")
    return data


def _seed_history_from_blocks(base: str, btc_eur: float) -> list[HistorySample]:
    """Seed initial sparkline samples from the 15 most recently mined Bitcoin blocks."""
    try:
        raw = _http_get_json_any(f"{base}/api/v1/blocks", timeout=5.0)
    except (OSError, ValueError, http.client.HTTPException):
        return []
    if not isinstance(raw, list):
        return []

    samples: list[HistorySample] = []
    for block in reversed(raw[:15]):
        if not isinstance(block, dict):
            continue
        ts_val = block.get("timestamp")
        extras = block.get("extras")
        if not isinstance(ts_val, (int, float)) or not isinstance(extras, dict):
            continue
        med_fee = extras.get("medianFee")
        if not isinstance(med_fee, (int, float)):
            continue
        sat_vb = max(1, round(float(med_fee)))
        eur = round((sat_vb * STANDARD_SEGWIT_VBYTES / SATOSHIS_PER_BTC) * btc_eur, 2)
        samples.append(
            HistorySample(
                timestamp=datetime.fromtimestamp(int(ts_val), tz=UTC).isoformat(),
                fastest_sat_vb=sat_vb,
                standard_eur=eur,
            )
        )
    return samples


class FeeStore:
    """Thread-safe 60s cached fee fetcher with 24h ring buffer and demo mode."""

    def __init__(self, cache_ttl_sec: float = 60.0) -> None:
        self._ttl = cache_ttl_sec
        self._lock = threading.Lock()
        self._cached_at: float = 0.0
        self._cached: FeeSnapshot | None = None
        self._history: deque[HistorySample] = deque(maxlen=144)

    def _build_snapshot(
        self,
        *,
        mode: str,
        fastest: int,
        half_hour: int,
        hour: int,
        btc_eur: float,
        btc_usd: float,
        green_max: float,
        yellow_max: float,
    ) -> FeeSnapshot:
        now_iso = datetime.now(UTC).isoformat()
        fast = compute_speed_estimate(fastest, STANDARD_SEGWIT_VBYTES, btc_eur, btc_usd)
        medium = compute_speed_estimate(half_hour, STANDARD_SEGWIT_VBYTES, btc_eur, btc_usd)
        economy = compute_speed_estimate(hour, STANDARD_SEGWIT_VBYTES, btc_eur, btc_usd)
        light = classify_traffic_light(
            medium.eur,
            green_max_eur=green_max,
            yellow_max_eur=yellow_max,
        )
        sample = HistorySample(
            timestamp=now_iso,
            fastest_sat_vb=fast.sat_per_vb,
            standard_eur=medium.eur,
        )
        if not self._history or self._history[-1].timestamp != sample.timestamp:
            self._history.append(sample)

        return FeeSnapshot(
            mode=mode,
            light=light,
            updated_at=now_iso,
            btc_eur=round(btc_eur, 2),
            btc_usd=round(btc_usd, 2),
            standard_vbytes=STANDARD_SEGWIT_VBYTES,
            thresholds_eur={"green_max": green_max, "yellow_max": yellow_max},
            fast=fast,
            medium=medium,
            economy=economy,
            history=list(self._history),
        )

    def get_snapshot(self, *, force_refresh: bool = False) -> FeeSnapshot:
        mode = os.getenv("FEE_LIGHT_MODE", "live").strip().lower()
        green_max = float(os.getenv("GREEN_MAX_EUR", "0.50"))
        yellow_max = float(os.getenv("YELLOW_MAX_EUR", "2.00"))

        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached is not None
                and self._cached.mode == mode
                and now - self._cached_at < self._ttl
            ):
                return self._cached

            if mode == "demo":
                if not self._history:
                    for idx, (sat, eur) in enumerate(
                        [(6, 0.72), (5, 0.60), (4, 0.48), (3, 0.36), (2, 0.24)]
                    ):
                        self._history.append(
                            HistorySample(
                                timestamp=f"2026-12-03T1{idx}:00:00+00:00",
                                fastest_sat_vb=sat,
                                standard_eur=eur,
                            )
                        )
                snap = self._build_snapshot(
                    mode="demo",
                    fastest=3,
                    half_hour=2,
                    hour=1,
                    btc_eur=85_000.0,
                    btc_usd=92_000.0,
                    green_max=green_max,
                    yellow_max=yellow_max,
                )
                self._cached = snap
                self._cached_at = now
                return snap

            base = os.getenv("MEMPOOL_API_BASE", "https://mempool.space").rstrip("/")
            try:
                fees = _http_get_json(f"{base}/api/v1/fees/recommended", timeout=5.0)
                prices = _http_get_json(f"{base}/api/v1/prices", timeout=5.0)
                btc_eur_val = float(prices.get("EUR", 85_000.0))
                if not self._history:
                    for item in _seed_history_from_blocks(base, btc_eur_val):
                        self._history.append(item)
                snap = self._build_snapshot(
                    mode="live",
                    fastest=int(fees.get("fastestFee", 2)),
                    half_hour=int(fees.get("halfHourFee", 2)),
                    hour=int(fees.get("hourFee", 1)),
                    btc_eur=float(prices.get("EUR", 85_000.0)),
                    btc_usd=float(prices.get("USD", 92_000.0)),
                    green_max=green_max,
                    yellow_max=yellow_max,
                )
            except (OSError, ValueError, http.client.HTTPException):
                if self._cached is not None:
                    return self._cached
                snap = self._build_snapshot(
                    mode="fallback",
                    fastest=3,
                    half_hour=2,
                    hour=1,
                    btc_eur=85_000.0,
                    btc_usd=92_000.0,
                    green_max=green_max,
                    yellow_max=yellow_max,
                )

            self._cached = snap
            self._cached_at = now
            return snap

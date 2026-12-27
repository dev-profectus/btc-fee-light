"""Bitcoin fee estimator, SegWit/Taproot vByte calculator, and mempool.space client."""

from __future__ import annotations

import contextlib
import http.client
import json
import math
import os
import socket
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, get_args
from urllib.parse import urlparse

from btc_fee_light import __version__

STANDARD_SEGWIT_VBYTES = 141  # 1 P2WPKH input + 2 P2WPKH outputs
SATOSHIS_PER_BTC = 100_000_000
USER_AGENT = f"btc-fee-light/{__version__}"
MAX_BACKOFF_SEC = 3600.0

# Errors that mean "upstream unavailable or returned unusable data" -> clean fallback.
UPSTREAM_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    TypeError,
    OverflowError,
    RecursionError,  # deeply nested JSON ("[[[[...") fits in a small reply
    http.client.HTTPException,
)
# mempool.space replies are a few KiB (the blocks list ~30 KiB); never read more than this.
MAX_UPSTREAM_BYTES = 1024 * 1024


def env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    """Read a numeric setting; empty, non-numeric, non-finite or too small means the default.

    A typo in the environment must not turn every request into a 500 (or a NaN threshold
    into a light that is never green).
    """
    raw = os.getenv(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        value = default
    return value if math.isfinite(value) and value >= minimum else default


class UpstreamHTTPError(OSError):
    """Non-2xx upstream response, carrying an optional Retry-After hint (seconds)."""

    def __init__(self, status: int, retry_after: float | None = None) -> None:
        super().__init__(f"Upstream HTTP {status}")
        self.status = status
        self.retry_after = retry_after


class UpstreamDataError(ValueError):
    """Upstream JSON is missing keys or contains non-finite / out-of-range values."""


@dataclass(frozen=True)
class SpeedEstimate:
    """Fee cost for one confirmation speed tier."""

    sat_per_vb: int
    sats: int
    eur: float
    usd: float


@dataclass(frozen=True)
class HistorySample:
    """Compact historical point for the fee sparkline."""

    timestamp: str
    fastest_sat_vb: int
    standard_eur: float


@dataclass(frozen=True)
class FeeSnapshot:
    """Aggregated traffic-light fee snapshot returned by GET /api/fees.

    mode: "live" (fresh upstream data), "stale" (last live data, upstream failing),
    "fallback" (no live data yet, static placeholder values) or "demo".
    """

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

    def age_seconds(self, now: datetime | None = None) -> float:
        """Seconds elapsed since the underlying data was fetched/built."""
        current = now or datetime.now(UTC)
        return max(0.0, (current - datetime.fromisoformat(self.updated_at)).total_seconds())


@dataclass(frozen=True)
class ValidatedFees:
    """Upstream fees/prices after strict validation."""

    fastest: int
    half_hour: int
    hour: int
    btc_eur: float
    btc_usd: float


ScriptType = Literal["p2wpkh", "p2tr", "p2sh"]
SCRIPT_TYPES: tuple[str, ...] = get_args(ScriptType)

# Weight units (WU) per single-key input: 4 x non-witness bytes + witness bytes.
#   non-witness: outpoint 36 + scriptSig length 1 + scriptSig + nSequence 4
#   p2wpkh: 41 B (empty scriptSig) + witness 108 (count 1, ECDSA sig 1+72, pubkey 1+33) = 272
#   p2tr:   41 B (empty scriptSig) + witness 66 (count 1, key-path Schnorr sig 1+64,
#           SIGHASH_DEFAULT) = 230
#   p2sh:   P2SH-P2WPKH, 64 B (scriptSig pushes the 22-byte redeem script) + witness 108 = 364
# ECDSA signatures use the 72-byte worst case (low-S) so fees are never underestimated.
INPUT_WEIGHT: dict[str, int] = {"p2wpkh": 272, "p2tr": 230, "p2sh": 364}
# Output bytes: value 8 + scriptPubKey length 1 + scriptPubKey (22 / 34 / 23 bytes).
OUTPUT_BYTES: dict[str, int] = {"p2wpkh": 31, "p2tr": 43, "p2sh": 32}
SEGWIT_MARKER_FLAG_WEIGHT = 2


def _compact_size_len(count: int) -> int:
    """Byte length of a Bitcoin CompactSize integer (input/output counts)."""
    if count < 0xFD:
        return 1
    return 3 if count <= 0xFFFF else 5


def estimate_tx_vbytes(inputs: int, outputs: int = 1, script_type: str = "p2wpkh") -> int:
    """Exact virtual size (vBytes) of a single-key transaction where every input and output
    uses ``script_type``: ceil(weight / 4), BIP141.
    """
    if script_type not in INPUT_WEIGHT:
        raise ValueError(f"Unsupported script type: {script_type!r}")
    if inputs < 1 or outputs < 1:
        raise ValueError("A transaction needs at least one input and one output")
    # nVersion 4 + input count + output count + nLockTime 4
    base_bytes = 4 + _compact_size_len(inputs) + _compact_size_len(outputs) + 4
    weight = (
        4 * base_bytes
        + SEGWIT_MARKER_FLAG_WEIGHT
        + inputs * INPUT_WEIGHT[script_type]
        + 4 * outputs * OUTPUT_BYTES[script_type]
    )
    return (weight + 3) // 4


def estimate_consolidation_vbytes(inputs: int, script_type: str = "p2wpkh") -> int:
    """vBytes to consolidate N inputs into 1 output of the same script type."""
    return estimate_tx_vbytes(inputs, 1, script_type)


# Transaction types of GET /api/estimate. 'legacy' (P2PKH) carries no witness, so it is sized
# apart from the script types above: input = outpoint 36 + length 1 + scriptSig 107 (sig push
# 1+72, pubkey push 1+33) + nSequence 4; output = value 8 + length 1 + scriptPubKey 25.
_WITNESS_TX_SCRIPTS: dict[str, str] = {"segwit": "p2wpkh", "taproot": "p2tr"}
LEGACY_INPUT_BYTES = 148
LEGACY_OUTPUT_BYTES = 34


def estimate_typed_vbytes(tx_type: str, inputs: int, outputs: int) -> int:
    """vBytes of a single-key P2WPKH ('segwit'), P2TR ('taproot') or P2PKH ('legacy') spend."""
    if tx_type in _WITNESS_TX_SCRIPTS:
        return estimate_tx_vbytes(inputs, outputs, _WITNESS_TX_SCRIPTS[tx_type])
    if tx_type != "legacy":
        raise ValueError(f"Unsupported transaction type: {tx_type!r}")
    if inputs < 1 or outputs < 1:
        raise ValueError("A transaction needs at least one input and one output")
    base = 4 + _compact_size_len(inputs) + _compact_size_len(outputs) + 4
    return base + inputs * LEGACY_INPUT_BYTES + outputs * LEGACY_OUTPUT_BYTES


def _fee_rate(sat_per_vb: float) -> int:
    """Round a fee rate UP to whole sat/vB (never underestimate), minimum 1."""
    value = float(sat_per_vb)
    if not math.isfinite(value):
        raise UpstreamDataError(f"Non-finite fee rate: {sat_per_vb!r}")
    return max(1, math.ceil(value))


def compute_speed_estimate(
    sat_per_vb: float,
    vbytes: int,
    btc_eur: float,
    btc_usd: float,
) -> SpeedEstimate:
    """Convert sat/vB and transaction vBytes into sats, EUR, and USD."""
    rate = _fee_rate(sat_per_vb)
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


# Sanity ceilings: far above anything Bitcoin has seen, far below values that would render
# 300-digit costs and kilometre-wide badges. Beyond them the reply is treated as broken.
MAX_FEE_RATE_SAT_VB = 100_000.0
MAX_BTC_PRICE = 100_000_000.0


def _require_number(
    data: dict[str, Any],
    key: str,
    *,
    minimum: float,
    strict: bool,
    maximum: float = math.inf,
) -> float:
    if key not in data:
        raise UpstreamDataError(f"Missing upstream key: {key}")
    raw = data[key]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise UpstreamDataError(f"Non-numeric upstream value for {key}: {raw!r}")
    value = float(raw)
    if not math.isfinite(value):
        raise UpstreamDataError(f"Non-finite upstream value for {key}: {raw!r}")
    if value < minimum or (strict and value == minimum) or value > maximum:
        raise UpstreamDataError(f"Out-of-range upstream value for {key}: {raw!r}")
    return value


def _fee_field(data: dict[str, Any], key: str, *, minimum: float) -> float:
    return _require_number(data, key, minimum=minimum, strict=False, maximum=MAX_FEE_RATE_SAT_VB)


def _validate_payload(fees: Any, prices: Any) -> ValidatedFees:
    """Validate mempool.space fees/prices; raise UpstreamDataError on any anomaly."""
    if not isinstance(fees, dict) or not isinstance(prices, dict):
        raise UpstreamDataError("Expected JSON objects for fees and prices")
    return ValidatedFees(
        fastest=math.ceil(_fee_field(fees, "fastestFee", minimum=1.0)),
        half_hour=math.ceil(_fee_field(fees, "halfHourFee", minimum=1.0)),
        hour=math.ceil(_fee_field(fees, "hourFee", minimum=1.0)),
        btc_eur=_require_number(prices, "EUR", minimum=0.0, strict=True, maximum=MAX_BTC_PRICE),
        btc_usd=_require_number(prices, "USD", minimum=0.0, strict=True, maximum=MAX_BTC_PRICE),
    )


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None  # HTTP-date form is not worth parsing here; default backoff applies
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _read_body(resp: Any, *, deadline: float) -> bytes:
    """Read at most MAX_UPSTREAM_BYTES + 1 bytes before ``deadline`` (monotonic).

    The socket timeout only bounds each read, so a server dripping one byte every few
    seconds could otherwise hold the refresh (and every request waiting on it) for hours.
    """
    read = getattr(resp, "read1", None)
    if read is None:  # not an http.client response: one bounded read
        return bytes(resp.read(MAX_UPSTREAM_BYTES + 1))
    chunks: list[bytes] = []
    size = 0
    while size <= MAX_UPSTREAM_BYTES:
        if time.monotonic() > deadline:
            raise TimeoutError("Upstream reply too slow")
        chunk = read(min(65536, MAX_UPSTREAM_BYTES + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def _hang_up_at(deadline: float, sock: socket.socket | None) -> threading.Timer | None:
    """End the connection at ``deadline`` (monotonic), whatever is being read by then.

    http.client reads the status line, the headers and the chunk sizes in calls of its own,
    where only the timeout of each read applies. Once the socket is shut down they see the end
    of the stream and fail like any other broken reply.
    """
    if sock is None:
        return None

    def hang_up() -> None:
        with contextlib.suppress(OSError):  # already closed
            # Not SSLSocket.shutdown(), which drops the TLS state the reader is using.
            socket.socket.shutdown(sock, socket.SHUT_RDWR)

    alarm = threading.Timer(max(0.0, deadline - time.monotonic()), hang_up)
    alarm.daemon = True
    alarm.start()
    return alarm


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
    deadline = time.monotonic() + timeout * 2
    alarm: threading.Timer | None = None
    try:
        conn.request("GET", path, headers={"User-Agent": USER_AGENT})
        alarm = _hang_up_at(deadline, getattr(conn, "sock", None))
        resp = conn.getresponse()
        if resp.status >= 300:
            raise UpstreamHTTPError(resp.status, _parse_retry_after(resp.getheader("Retry-After")))
        body = _read_body(resp, deadline=deadline)
        if len(body) > MAX_UPSTREAM_BYTES:
            raise UpstreamDataError(f"Upstream reply larger than {MAX_UPSTREAM_BYTES} bytes")
        return json.loads(body.decode("utf-8", errors="replace"))
    finally:
        if alarm is not None:
            alarm.cancel()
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
    except UPSTREAM_ERRORS:
        return []
    if not isinstance(raw, list):
        return []

    samples: list[HistorySample] = []
    for block in reversed(raw[:15]):
        if not isinstance(block, dict):
            continue
        extras = block.get("extras")
        if not isinstance(extras, dict):
            continue
        try:
            ts = _require_number(block, "timestamp", minimum=0.0, strict=True)
            sat_vb = _fee_rate(_fee_field(extras, "medianFee", minimum=0.0))
            timestamp = datetime.fromtimestamp(int(ts), tz=UTC).isoformat()
        except UPSTREAM_ERRORS:
            continue
        eur = round((sat_vb * STANDARD_SEGWIT_VBYTES / SATOSHIS_PER_BTC) * btc_eur, 2)
        samples.append(
            HistorySample(timestamp=timestamp, fastest_sat_vb=sat_vb, standard_eur=eur)
        )
    return samples


def _standard_fiat(sat_per_vb: float, btc_price: float) -> float:
    """Fiat cost of a standard 141 vB transfer at ``sat_per_vb``."""
    return round(sat_per_vb * STANDARD_SEGWIT_VBYTES / SATOSHIS_PER_BTC * btc_price, 2)


def summarize_history(
    history: list[HistorySample], btc_eur: float, btc_usd: float
) -> dict[str, Any]:
    """Min/avg/max of the sampled sat/vB rates, plus the cost of a standard transfer at each.

    ``current`` is the newest sample. With no samples, ``count`` is 0 and the rest is None.
    """
    if not history:
        return {
            "count": 0,
            "min_sat_vb": None,
            "avg_sat_vb": None,
            "max_sat_vb": None,
            "current_vs_avg_pct": None,
            "fiat": None,
        }
    rates = [sample.fastest_sat_vb for sample in history]
    low, high, average = min(rates), max(rates), sum(rates) / len(rates)
    return {
        "count": len(rates),
        "min_sat_vb": low,
        "avg_sat_vb": round(average, 2),
        "max_sat_vb": high,
        "current_vs_avg_pct": round((rates[-1] - average) / average * 100, 1),
        "fiat": {
            name: {
                "eur": _standard_fiat(rate, btc_eur),
                "usd": _standard_fiat(rate, btc_usd),
            }
            for name, rate in (("min", low), ("avg", average), ("max", high))
        },
    }


# The trend looks at this many samples: about half an hour at the default cache TTL.
TREND_WINDOW = 30
# Smaller moves are noise: the change must reach 1 sat/vB and this share of the older average.
TREND_MIN_SHARE = 0.10
Trend = Literal["rising", "falling", "stable"]


def fee_trend(history: list[HistorySample], seeded: frozenset[str]) -> Trend | None:
    """Compare the newer half of the recent samples with the older half.

    ``seeded`` holds the timestamps taken from mined blocks. Those are median rates and the
    live samples are fastest rates, so the two are never compared with each other: the seed
    is used only until there are two live samples. None when there is nothing to compare.
    """
    series = [s for s in history if s.timestamp not in seeded]
    if len(series) < 2:
        series = [s for s in history if s.timestamp in seeded]
    rates = [s.fastest_sat_vb for s in series[-TREND_WINDOW:]]
    if len(rates) < 2:
        return None
    half = len(rates) // 2
    older = sum(rates[:half]) / half
    change = sum(rates[half:]) / (len(rates) - half) - older
    if abs(change) < max(1.0, older * TREND_MIN_SHARE):
        return "stable"
    return "rising" if change > 0 else "falling"


class FeeStore:
    """Thread-safe cached fee fetcher with single-flight refresh and failure backoff.

    Network I/O never runs while ``_lock`` is held: readers always get the cached (or
    stale) snapshot immediately while one thread refreshes. Failures are cached
    ("negative cache") for at least one TTL, or longer when upstream sends Retry-After.
    """

    def __init__(self, cache_ttl_sec: float = 60.0) -> None:
        self._ttl = cache_ttl_sec
        self._lock = threading.Lock()  # guards the state below (never held during I/O)
        self._fetch_lock = threading.Lock()  # single-flight upstream refresh
        self._cached_at: float = 0.0
        self._next_fetch_at: float = 0.0
        self._cached: FeeSnapshot | None = None
        self._history: deque[HistorySample] = deque(maxlen=144)
        self._seeded: frozenset[str] = frozenset()  # timestamps of the block-based seed

    @property
    def ttl(self) -> float:
        return self._ttl

    def peek(self) -> FeeSnapshot | None:
        """Return the cached snapshot without ever contacting upstream."""
        with self._lock:
            return self._cached

    def history_view(self) -> tuple[FeeSnapshot | None, list[HistorySample], frozenset[str]]:
        """Cached snapshot, a copy of its samples and the seeded timestamps, taken together."""
        with self._lock:
            history = list(self._cached.history) if self._cached else []
            return self._cached, history, self._seeded

    def _build_snapshot(
        self,
        *,
        mode: str,
        fastest: float,
        half_hour: float,
        hour: float,
        btc_eur: float,
        btc_usd: float,
        green_max: float,
        yellow_max: float,
    ) -> FeeSnapshot:
        """Build a snapshot and append a history sample. Caller must hold ``_lock``."""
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
        # Fallback rates are placeholders: recording them would skew the history statistics
        # and block the block-based seed once upstream recovers.
        if mode != "fallback" and (
            not self._history or self._history[-1].timestamp != sample.timestamp
        ):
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

    def _cache_hit(self, mode: str, now: float) -> FeeSnapshot | None:
        """Return the cached snapshot if still valid for ``mode``. Caller holds ``_lock``."""
        cached = self._cached
        if cached is None or now >= self._next_fetch_at:
            return None
        if (mode == "demo") != (cached.mode == "demo"):
            return None
        return cached

    def _demo_snapshot(self, now: float, green_max: float, yellow_max: float) -> FeeSnapshot:
        with self._lock:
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
            self._next_fetch_at = now + self._ttl
            return snap

    def get_snapshot(self, *, force_refresh: bool = False) -> FeeSnapshot:
        mode = os.getenv("FEE_LIGHT_MODE", "live").strip().lower()
        green_max = env_float("GREEN_MAX_EUR", 0.50)
        yellow_max = env_float("YELLOW_MAX_EUR", 2.00)

        with self._lock:
            if not force_refresh and (hit := self._cache_hit(mode, time.monotonic())):
                return hit

        if mode == "demo":
            return self._demo_snapshot(time.monotonic(), green_max, yellow_max)

        # Single-flight: if another thread is already refreshing and we have something
        # cached, serve it immediately instead of queueing behind upstream I/O.
        with self._lock:
            have_cache = self._cached is not None
        if not self._fetch_lock.acquire(blocking=not have_cache):
            with self._lock:
                if self._cached is not None:
                    return self._cached
            self._fetch_lock.acquire()
        try:
            with self._lock:
                if not force_refresh and (hit := self._cache_hit(mode, time.monotonic())):
                    return hit  # refreshed by another thread while we waited
                need_seed = not self._history
            return self._refresh_live(green_max, yellow_max, need_seed)
        finally:
            self._fetch_lock.release()

    def _refresh_live(self, green_max: float, yellow_max: float, need_seed: bool) -> FeeSnapshot:
        """Fetch upstream (outside ``_lock``), then publish the result under ``_lock``."""
        base = os.getenv("MEMPOOL_API_BASE", "https://mempool.space").rstrip("/")
        data: ValidatedFees | None = None
        seed: list[HistorySample] = []
        backoff = self._ttl
        try:
            fees = _http_get_json(f"{base}/api/v1/fees/recommended", timeout=5.0)
            prices = _http_get_json(f"{base}/api/v1/prices", timeout=5.0)
            data = _validate_payload(fees, prices)
            if need_seed:
                seed = _seed_history_from_blocks(base, data.btc_eur)
        except UpstreamHTTPError as exc:
            if exc.retry_after is not None:
                backoff = min(MAX_BACKOFF_SEC, max(self._ttl, exc.retry_after))
        except UPSTREAM_ERRORS:
            pass

        now = time.monotonic()
        with self._lock:
            if data is None:
                # Negative cache: do not hit upstream again before the backoff expires.
                self._next_fetch_at = now + backoff
                if self._cached is not None and self._cached.mode != "demo":
                    stale = (
                        self._cached
                        if self._cached.mode in ("stale", "fallback")
                        else replace(self._cached, mode="stale")
                    )
                    self._cached = stale
                    return stale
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
            else:
                if not self._history:
                    self._history.extend(seed)
                    self._seeded = frozenset(sample.timestamp for sample in seed)
                snap = self._build_snapshot(
                    mode="live",
                    fastest=data.fastest,
                    half_hour=data.half_hour,
                    hour=data.hour,
                    btc_eur=data.btc_eur,
                    btc_usd=data.btc_usd,
                    green_max=green_max,
                    yellow_max=yellow_max,
                )
                self._next_fetch_at = now + self._ttl
            self._cached = snap
            self._cached_at = now
            return snap

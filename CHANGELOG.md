# Changelog

## [Unreleased]
### Fixed
- The Compose template reads an optional `.env`, so the settings of `.env.example`, such as the Telegram alerts, reach the container. It needs Docker Compose 2.24 or later.

### Changed
- CI scans the Compose template with the `compose-guard` 1.10.0 GitHub Action (37 rules), pinned by commit.

## [1.8.0] - 2026-12-27
### Added
- `GET /api/estimate`: vBytes and sats/EUR/USD of a typical `segwit`, `taproot` or `legacy` (P2PKH) transaction at the three cached rates, with a matching section on the page.
- Opt-in threshold alert: `BTC_ALERT_THRESHOLD_SAT_VB` alerts while the normal rate is below it, by `BTC_ALERT_WEBHOOK_URL` and/or Telegram. While set, it replaces the green-light condition for Telegram.
### Changed
- Alert requests time out after 5 seconds (was 10), have a total deadline, do not read the reply body, and a failed delivery is logged without URL or token.

## [1.7.1] - 2026-12-27
### Changed
- Tests for the fee history with no samples, flat and extreme fees and concurrent reads. The code that runs is the same as in 1.7.0.

## [1.7.0] - 2026-12-26
### Added
- `GET /api/history`: the fee trend (`rising`, `falling`, `stable`, or `null` without data) and the newest samples (`limit`, 1–144, default 30), from the in-memory buffer, with the same security headers as the rest of `/api/`. The block-based seed (median rates) is never compared with live samples (fastest rates).
### Fixed
- The README and the `/api/fees` description promised 24 hours of history; the buffer holds 144 samples, about 2.4 hours at the default refresh.

### Changed
- CI scans the Compose template with `compose-guard` 1.7.0 (35 rules).

## [1.6.1] - 2026-12-24
### Security
- **F1** in [SECURITY_AUDIT.md](SECURITY_AUDIT.md): the time limit of a request to the fee server now covers the whole reply. A server that sent its headers slowly could hold the refresh without limit. `/api/health` no longer waits for requests that are waiting for the first fees.

## [1.6.0] - 2026-12-24
### Changed
- CI scans the Compose template with `compose-guard` 1.6.0 (33 rules).
### Fixed
- **The page showed a green light and "cheap right now"** in the same situation; it now says there is no fee data and hides the placeholder prices.
- **A failed refresh left the page unchanged** with no sign the figures were old (or blank on the first load); it now says the server is unreachable.
- **The badge was green with invented fees** when mempool.space had not answered since start-up: it now reads `unavailable` in grey.

## [1.5.0] - 2026-12-18
### Added
- **Conditional badge requests:** `/api/v1/badge.svg` sends a deterministic `ETag` and answers `304 Not Modified` to a matching `If-None-Match`.
### Security
- Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`; JSON and metrics under `/api/` also `Cache-Control: no-store` (errors included). The badge keeps `no-cache` for ETag revalidation.
- CI: all GitHub Actions are pinned to full commit SHAs (with the version as a comment).
- CI scans the Compose template with `compose-guard` 1.5.0 (27 rules, 100/100).
### Fixed
- **Deeply nested or oversized upstream JSON** made every endpoint fail with 500; replies are now read up to 1 MiB and fall back cleanly (an unusable blocks list only skips the history seed).
- **Absurd upstream values** (fees above 100 000 sat/vB or BTC prices above 100 000 000) were served as `live`, with 300-digit costs and a badge thousands of pixels wide; they now count as broken data.
- **A slow, dripping upstream** could hold the refresh for hours (the socket timeout only bounds each read); a reply is now abandoned after twice the request timeout.
- **Invalid `GREEN_MAX_EUR`/`YELLOW_MAX_EUR`** (empty, non-numeric) made every request fail with 500, and `nan`/`inf`/negative values gave a light that is never green; `ALERT_COOLDOWN_SECONDS` and `ALERT_CHECK_INTERVAL_SECONDS` had the same weaknesses. All fall back to their defaults.
- `HEAD` requests to `/api/health` and `/api/v1/badge.svg` return 200 instead of 405, so `curl -I` and HTTP monitors work.
### Tests
- Robustness: nested, oversized and dripping upstream replies, value ceilings, invalid numeric settings, security headers on every route, hostile `If-None-Match` (non-ASCII, binary, 5 000 tags), injected badge parameters and SVG without active content (280 tests in total).

## [1.4.0] - 2026-12-15
### Added
- **`GET /api/v1/badge.svg`:** Shields-style SVG traffic-light status badge (`?currency=eur|usd&lang=en|pt`) served from the cached fee snapshot (`Cache-Control: no-cache`, `X-Content-Type-Options: nosniff`, zero extra upstream calls).
- **Tests:** unit tests covering default/custom SVG badge rendering, well-formed XML, security headers, and strict parameter validation (HTTP 422).
### Security
- Hardened `docker-compose.example.yml` with `cpus: 0.5`, `pids_limit: 128`, and `json-file` log rotation (`10m × 3`), achieving `100/100` on `compose-guard` 1.4.0 (25 CIS/CWE rules).
- Upgraded Security CI to `ghcr.io/dev-profectus/compose-guard:1.4.0`.
### Changed
- Version bumped to 1.4.0 (`pyproject.toml`, `__version__`, `/api/health`, `User-Agent`, image `ghcr.io/dev-profectus/btc-fee-light:1.4.0`).

## [1.3.0] - 2026-12-13
### Added
- **`GET /api/v1/history`:** cached sparkline samples with `count`, min / average / max sat/vB, `current_vs_avg_pct` and the EUR/USD cost of a 141 vB transfer, with no extra upstream calls.
- **UI:** bilingual PT-PT/EN min / average / max pill row under the trend chart, following the selected currency.
- **Tests:** 7 new cases for the history statistics (empty, single and multiple samples), strict JSON and the Content-Security-Policy.
### Security
- The page script now lives in `/static/app.js` and `script-src` no longer allows `'unsafe-inline'`.
### Fixed
- Placeholder `fallback` rates are no longer recorded in the history, which also stopped the block-based seed from running once upstream recovered.
### Changed
- Version bumped to 1.3.0 (`pyproject.toml`, `__version__`, `/api/health`, `User-Agent`, image `ghcr.io/dev-profectus/btc-fee-light:1.3.0`).

## [1.2.0] - 2026-12-12
### Added
- **Consolidation calculator:** Taproot (`P2TR`) and Nested SegWit (`P2SH-P2WPKH`) alongside Native SegWit (`P2WPKH`, default), with a bilingual PT-PT/EN address-type selector in the UI and a `script_type` query parameter on `/api/consolidate`. vBytes are exact BIP141 virtual sizes computed in weight units (`ceil(weight / 4)`), including the 3-byte CompactSize count from 253 inputs/outputs.
- **`GET /api/v1/estimate`:** custom `inputs` (1–500), `outputs` (1–50) and `script_type` (`p2wpkh` | `p2tr` | `p2sh`) with strict query validation (HTTP 422 on out-of-range or unknown values). Returns vBytes, sats, EUR, USD, the transaction's traffic-light level, the network light, the snapshot mode and per-speed costs, all from the existing fee cache (no extra upstream calls).
- **Tests:** 67 new cases for exact P2WPKH/P2TR/P2SH vByte math (per-input/per-output deltas, CompactSize boundary) and `/api/v1/estimate` / `/api/consolidate` validation.
### Changed
- Version bumped to 1.2.0 (`pyproject.toml`, `__version__`, `/api/health`, `User-Agent`, image `ghcr.io/dev-profectus/btc-fee-light:1.2.0`).

## [1.1.1] - 2026-12-07
- **Fixed:** a failed Telegram delivery no longer consumes the alert cooldown window; the next background cycle retries.
- **Fixed (UI):** API errors (`!r.ok`) no longer break the page with an unhandled rejection, and out-of-order `/api/consolidate` responses can no longer overwrite the estimate for the current slider value.
- **Tests:** added 57 edge-case tests covering the SegWit consolidation calculator and `/api/consolidate` bounds, strict upstream payload validation and `Retry-After` parsing, and live → stale → fallback cache transitions.

## v1.1.0 (2026-12-04)
### Fixes
- **Dependencies:** upper bounds `fastapi<0.166`, `opentelemetry-api<1.46`, `uvicorn<1.0`. A clean install resolved fastapi 0.165.1 + opentelemetry-api 1.46.0, which broke every request (`TypeError` in `get_logger`).
- **No false alerts:** Telegram alerts only fire on fresh `live` data. Never on `fallback` (placeholder values), `stale` (upstream failing) or `demo`.
- **Upstream validation:** `_validate_payload()` requires `fastestFee/halfHourFee/hourFee` (finite, >= 1) and `EUR/USD` (finite, > 0). Missing, null, NaN/Infinity, negative or non-numeric values now degrade cleanly to `stale`/`fallback` instead of HTTP 500 or silently wrong "live" values.
- **Fee rounding:** fractional sat/vB rates are rounded **up** (`math.ceil`) instead of truncated (1.9 -> 2, not 1).
- **Concurrency & outages:** upstream I/O runs outside the store lock (single-flight refresh; readers get the cached/stale snapshot immediately). Failures are negatively cached for one TTL, or `Retry-After` up to 1h, instead of retrying on every request. `/api/health` no longer contacts upstream.
- **Autonomous alerts:** a FastAPI lifespan background task refreshes fees and evaluates alerts every `ALERT_CHECK_INTERVAL_SECONDS` (default 60s), without depending on `/api/fees` traffic.
### Added
- Prometheus gauges `btc_fee_upstream_up` and `btc_fee_snapshot_age_seconds`. New snapshot mode `stale`.
- Versioned `User-Agent` (`btc-fee-light/1.1.0`), image `ghcr.io/dev-profectus/btc-fee-light:1.1.0`.

## v1.0.1 (2026-12-04)
- Added interactive EUR / USD currency toggle button in the web UI header.
- Polished PT-PT accents and green indicator in Telegram notifications.
- Added live UI screenshot, Mermaid architecture diagram, and .env.example.

## v1.0.0 (2026-12-03)
- Seeded live fee trend chart on startup from the 15 most recently mined Bitcoin blocks (mempool.space/api/v1/blocks).
- Upgraded SVG sparkline with area fill and min / max / 
ow sat/vB labels.
- Added plain-language collapsible consolidation explainer inside the UI (PT-PT / EN).
- Published immutable ghcr.io/dev-profectus/btc-fee-light:1.0.0 non-root image.

## v0.1.0 (2026-12-03)
- Initial release of `btc-fee-light`: zero-jargon Bitcoin fee traffic light in EUR/USD/sats.
- Added Native SegWit consolidation calculator (`GET /api/consolidate`), 24h history sparkline, Prometheus `/api/metrics`, and optional Telegram green-fee alerts.
- Added bilingual `PT-PT` / `EN` zero-dependency SPA with strict CSP headers.
- Added hardened non-root `Dockerfile`, `100/100` `compose-guard` Compose template, and full CI & Security pipeline.

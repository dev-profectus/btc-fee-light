# btc-fee-light

> Zero-jargon **Bitcoin network fee traffic light** in **EUR / USD / satoshis** — built for newcomers who want to know at a glance whether it is a cheap time to withdraw or consolidate UTXOs, without ever touching wallets, addresses, or private keys.

[![CI & Security](https://github.com/dev-profectus/btc-fee-light/actions/workflows/ci.yml/badge.svg)](https://github.com/dev-profectus/btc-fee-light/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Container](https://img.shields.io/badge/GHCR-Non--Root_Image-2496ED?style=flat-square&logo=docker&logoColor=white)](https://github.com/dev-profectus/btc-fee-light/pkgs/container/btc-fee-light)
[![License: MIT](https://img.shields.io/badge/License-MIT-2EA44F?style=flat-square)](LICENSE)

---

![Bitcoin Fee Light — Live Traffic Light UI](docs/screenshot.png)

## Architecture

```mermaid
flowchart LR
    MP["mempool.space API<br/>(or self-hosted node)"] -->|"60s TTL cache<br/>+ 15-block seed"| API["btc-fee-light<br/>FastAPI (UID 10001, read-only)"]
    API --> UI["Bilingual SPA (PT-PT / EN)<br/>Traffic Light + Consolidation + Sparkline"]
    API --> PROM["/api/metrics<br/>Prometheus Gauges"]
    API -->|"Green <= 0.50 EUR<br/>(4h cooldown)"| TG["Telegram Bot Alert"]
```

## Why `btc-fee-light`?

Newcomers opening a Bitcoin fee explorer see numbers like `14 sat/vB` and have no idea whether that means €0.20 or €20.00. **`btc-fee-light`** translates live `mempool.space` fee estimates into a clear traffic light:

- 🟢 **Green (`<= €0.50`):** Great time to transfer or consolidate small DCA purchases.
- 🟡 **Yellow (`€0.50 – €2.00`):** Reasonable if needed today; often cheaper overnight or on weekends.
- 🔴 **Red (`> €2.00`):** Mempool is busy — wait a few hours unless urgent.

## Features

- **100% Read-Only & Zero-Custody:** Never asks for wallets, addresses, xpubs, or keys.
- **Bilingual UI (`PT-PT` / `EN`):** Self-contained single-page app with strict `Content-Security-Policy` headers.
- **UTXO Consolidation Calculator:** Interactive slider (`2–200` inputs → 1 output) with an address-type selector — Native SegWit (`P2WPKH`, default), Taproot (`P2TR`) or Nested SegWit (`P2SH-P2WPKH`) — showing exact vBytes, sats, EUR, and USD.
- **Typical Transaction Estimate (`/api/estimate`):** vBytes and cost of a SegWit, Taproot or legacy transaction at the fast, normal and economy rates, also on the page.
- **Custom Estimate API (`/api/v1/estimate`):** vBytes, sats, EUR, USD and a traffic-light level for any `1–500` inputs × `1–50` outputs of one script type, served from the cached fee snapshot.
- **Fee History (`/api/v1/history`):** the sparkline samples with min / average / max, also shown under the chart in the selected currency.
- **Fee Trend (`/api/history`):** `rising`, `falling` or `stable`, comparing the newer and older half of the last 30 samples (at least 1 sat/vB and 10%), with the newest samples (`?limit=1–144`, default 30). `null` until there are two samples or while only placeholder data exists. Samples live in memory (at most 144) and are lost on restart; no upstream call.
- **Embeddable SVG Badge (`/api/v1/badge.svg`):** Shields-style traffic-light status badge (`?currency=eur|usd&lang=en|pt`) served from the cached snapshot with zero extra upstream calls.
- **Trend Sparkline & Prometheus `/api/metrics`:** The last 144 samples, about 2.4 hours at the default 60-second refresh. Ready for self-hosting behind Caddy / Beszel / Uptime Kuma.
- **Optional Telegram Green-Light Alerts:** Notifies once per cooldown window when fees drop to green.
- **Hardened Non-Root Container:** `UID 10001`, `read_only: true`, `cap_drop: ALL`, `100/100` on [`compose-guard`](https://github.com/dev-profectus/compose-guard).

---

## Quick Start

### Run Locally (Python)
```bash
pip install -e .
uvicorn btc_fee_light.app:app --host 127.0.0.1 --port 8000
# Optional offline preview:
# FEE_LIGHT_MODE=demo uvicorn btc_fee_light.app:app --host 127.0.0.1 --port 8000
```

### Run via Docker Compose (Self-Hosted)
```bash
docker compose -f docker-compose.example.yml up -d
```

### Fee Estimate API
```bash
# 10 Taproot inputs -> 2 outputs (strict bounds: inputs 1-500, outputs 1-50; invalid values -> HTTP 422)
curl "http://127.0.0.1:8000/api/v1/estimate?inputs=10&outputs=2&script_type=p2tr"
```
Returns `vbytes` plus `sat_per_vb`, `sats`, `eur`, `usd` at the normal (~30 min) rate, `light` (this transaction's cost against `GREEN_MAX_EUR` / `YELLOW_MAX_EUR`), `network_light`, `mode` and a `speeds` breakdown (`fast` / `medium` / `economy`).

vBytes are exact BIP141 virtual sizes, `ceil(weight / 4)`, for single-key spends:
- **Inputs:** `P2WPKH` 68 vB, `P2TR` key-path 57.5 vB, `P2SH-P2WPKH` 91 vB. ECDSA signatures use the 72-byte worst case; Taproot uses 64-byte `SIGHASH_DEFAULT` Schnorr signatures.
- **Outputs:** 31 / 43 / 32 vB.
- **Fixed overhead:** 10.5 vB, growing by 2 vB once the input or output count reaches 253 (CompactSize).

### Typical Transaction Estimate
```bash
curl "http://127.0.0.1:8000/api/estimate?type=legacy&inputs=2&outputs=2"
```
`type` is `segwit` (P2WPKH, default), `taproot` (P2TR) or `legacy` (P2PKH), `inputs` is `1–500` (default 1) and `outputs` `1–50` (default 2); other values get HTTP 422. It returns `vbytes`, `mode`, `updated_at` and `fast` / `medium` / `economy`, each with `sat_per_vb`, `sats`, `eur` and `usd`, from the cached fee snapshot. A P2PKH input counts 148 vB and an output 34 vB. With `mode: "fallback"` the rates are placeholders, not prices.

### Fee History API
```bash
curl "http://127.0.0.1:8000/api/v1/history"
```
Returns `points` (the cached sparkline samples, oldest first), `mode`, `updated_at`, `standard_vbytes` and `stats`: `count`, `min_sat_vb`, `avg_sat_vb`, `max_sat_vb`, `current_vs_avg_pct` (newest sample against the average) and `fiat` (EUR/USD cost of a 141 vB transfer at min, average and max, at the current BTC price).

It only reads the cache and never calls upstream. With no samples, `count` is `0` and the other statistics are `null`. Placeholder `fallback` rates are never recorded. The first samples are median fees of recent blocks; later ones are the recommended fast rate.

For the trend alone, with the newest samples:
```bash
curl "http://127.0.0.1:8000/api/history?limit=10"
```
It returns `trend`, `mode`, `updated_at` and `samples` (oldest first).

### Embeddable SVG Badge
```bash
# Default (EUR, EN) or custom currency/language (?currency=usd&lang=pt)
curl "http://127.0.0.1:8000/api/v1/badge.svg?currency=eur&lang=en"
```
Returns a self-contained `image/svg+xml` traffic-light badge (`Cache-Control: no-cache`, `ETag` with `304 Not Modified` on a matching `If-None-Match`, `HEAD` supported, `X-Content-Type-Options: nosniff`) ready for homelab dashboards or Markdown documentation, using only the cached fee snapshot.

Embed it in Markdown or HTML (replace the host with your own instance):
```markdown
![Bitcoin fee](https://fees.example.com/api/v1/badge.svg?currency=eur&lang=en)
```
```html
<img src="https://fees.example.com/api/v1/badge.svg?currency=usd&lang=pt" alt="Bitcoin fee light" height="20">
```

`no-cache` lets browsers and proxies keep the badge but makes them revalidate it on every use. The `ETag` is a hash of the rendered SVG, so it changes only when the badge does, and each `currency`/`lang` variant has its own tag. A revalidation that still matches costs a `304` with no body:
```bash
URL="http://127.0.0.1:8000/api/v1/badge.svg"
ETAG=$(curl -sI "$URL" | tr -d '\r' | awk -F': ' 'tolower($1)=="etag" {print $2}')
curl -s -o /dev/null -w "%{http_code}\n" -H "If-None-Match: $ETAG" "$URL"   # 304 while unchanged
```

### Environment Variables
| Variable | Default | Description |
| :--- | :--- | :--- |
| `FEE_LIGHT_MODE` | `live` | `live` (queries `MEMPOOL_API_BASE`) or `demo` (offline preview) |
| `MEMPOOL_API_BASE` | `https://mempool.space` | Point to your own self-hosted mempool instance if desired |
| `GREEN_MAX_EUR` | `0.50` | Upper EUR bound for 🟢 green light |
| `YELLOW_MAX_EUR` | `2.00` | Upper EUR bound for 🟡 yellow light |
| `TELEGRAM_BOT_TOKEN` | *(empty)* | Optional Telegram bot token for green-fee alerts |
| `TELEGRAM_CHAT_ID` | *(empty)* | Optional Telegram chat ID |
| `ALERT_COOLDOWN_SECONDS` | `14400` | Minimum interval between Telegram notifications (4h) |
| `ALERT_CHECK_INTERVAL_SECONDS` | `60` | Background task interval to refresh fees and evaluate alerts (only fresh `live` data can alert) |
| `BTC_ALERT_THRESHOLD_SAT_VB` | *(empty)* | Opt-in: alert while the normal (~30 min) rate is below this many sat/vB. Empty, `0` or invalid keeps it off |
| `BTC_ALERT_WEBHOOK_URL` | *(empty)* | `http(s)` URL that receives the threshold alert as a JSON `POST`. Treat it as a secret |

### Threshold Alerts
Set `BTC_ALERT_THRESHOLD_SAT_VB` and at least one channel: `BTC_ALERT_WEBHOOK_URL`, or the two Telegram variables. While a threshold is set it **replaces** the green-light condition for Telegram, so you do not get both. The webhook body has `event` (`fee_below_threshold`), `threshold_sat_vb`, `fast_sat_vb`, `medium_sat_vb`, `economy_sat_vb`, `updated_at` and `text`.

At most one alert per `ALERT_COOLDOWN_SECONDS`; it is delivered if any channel answers 2xx, and if none does the next cycle retries. Requests time out after 5 seconds, redirects are not followed, and the log names only the channel and the kind of failure, never a URL or token. The cooldown is kept in memory, so a restart can alert again.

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
- **UTXO Consolidation Calculator:** Interactive slider (`2–200` Native SegWit inputs → 1 output) showing exact vBytes, sats, EUR, and USD.
- **24h Trend Sparkline & Prometheus `/api/metrics`:** Ready for self-hosting behind Caddy / Beszel / Uptime Kuma.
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

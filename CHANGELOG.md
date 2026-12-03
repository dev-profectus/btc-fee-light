# Changelog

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

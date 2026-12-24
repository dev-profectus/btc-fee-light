# Security audit, 2026-12-24

Internal red-team review of the API, the upstream client, the cache, the badge and the page, starting from version 1.6.0. It looked for
server-side request forgery, injection in the SVG and the page, memory and time exhaustion, and race conditions.

**Versions up to and including 1.6.0 are affected by the finding below.** It is fixed on `main` and will be part of the next release,
with tests that fail without the fix (`tests/test_security_audit.py`).

| Id | Severity | Finding | Fix |
| :- | :------: | :------ | :-- |
| F1 | P3 | A slow fee server held a request far beyond its time limit | One deadline covers the whole reply |

## Findings

### F1 · P3 · A slow fee server held a request far beyond its time limit
- **Where:** `src/btc_fee_light/fees.py`, `src/btc_fee_light/app.py`.
- **Effect:** the time limit only covered the body of the reply. A server that sent its headers a few bytes at a time could hold the
  refresh for as long as it liked. Until the first fees arrive every request waits for that refresh, and with 60 of them waiting
  `/api/health` took 4.6 s, enough for the container healthcheck to fail. It takes a fee server that is broken or hostile.
- **Fix:** the limit counts from the connection and ends it, whatever is being read by then. `/api/health` no longer needs one of the
  threads that those requests hold.

## Checked, without findings

- Request forgery: the address of the fee server comes only from the configuration, and redirects are not followed.
- The badge and the page: every value is validated or escaped, and the page allows no inline scripts.
- Memory: replies are read up to 1 MiB and numbers have sane ranges.
- Concurrency: one request refreshes the cache while the others get the last fees.

## Known limits

- Until the first fees arrive there is nothing to serve, so requests to `/api/fees` wait for the refresh.

# Load Test Report

Date: 2026-11-26. **Status: scripts prepared; no load test has been executed.** No production or staging traffic was generated, so no capacity claim is made.

## 1. What was created

A separate `load-tests/` directory with k6 scripts:

| Script | Scenario |
|---|---|
| `normal-load.js` | Realistic admin journey (login → dashboard → leads → queue → notifications), 50 → 100 → 250 VUs |
| `stress.js` | 250 → 500 → 1000 → 2500 VUs to find the breaking point |
| `spike.js` | Sudden jump from 50 to 5000 VUs |
| `soak.js` | 100 VUs for 1 hour to detect leaks |
| `critical-api.js` | 200 VUs across the main read endpoints |
| `auth.js` | Login/refresh under load, including 429 behaviour |
| `concurrent-writes.js` | Concurrent lead status updates on a disposable staging DB copy |
| `config.js`, `README.md` | Shared config, thresholds, safety instructions |

Each script uses `check()` on realistic journeys rather than hammering a single endpoint, and tags requests by name for per-endpoint analysis.

## 2. Thresholds configured

- Normal/critical/soak: `http_req_failed < 1%`, `p(95) < 500 ms`, `p(99) < 1500 ms`.
- Stress: `http_req_failed < 5%`, `p(95) < 1000 ms`.
- Spike: `http_req_failed < 5%`, `p(95) < 1500 ms`.
- Writes: `http_req_failed < 1%`, `p(95) < 800 ms`.
- Auth: `p(95) < 500 ms`; 200/429 both accepted because rate limiting is intentional.

## 3. Staged VU plan

50 → 100 → 250 → 500 → 1,000 → 2,500 → 5,000 → 10,000.

Scripts currently stage up to 5,000 VUs. **10,000 VU runs were deliberately not scripted**, because:
- the deployment is a single container with an in-process scheduler and local file storage;
- the DB pool defaults to 5 connections per instance;
- no staging environment or infrastructure budget was provided.

Reaching 10,000 users requires a shared session/queue/storage design, a DB pooler/plan review, and multiple instances with a distributed limiter. See `REMAINING_ISSUES.md`.

## 4. Safety rules (must be followed)

1. Run against **staging only**, set `BASE_URL` explicitly in CI.
2. Staging must have `EMAIL_ENABLED=false` and no real SMTP/payment/AI credentials.
3. `concurrent-writes.js` mutates statuses — use a disposable DB copy.
4. Monitor backend RSS, `pg_stat_activity` connection count and slow query logs during every run.
5. Do not report capacity without successful test evidence.

## 5. Results

| Metric | Baseline | After fixes | Target |
|---|---|---|---|
| Login p95 | Not measured | Not measured | < 500 ms |
| Leads list p95 | Not measured | Not measured | < 500 ms |
| Error rate at expected load | Not measured | Not measured | < 1% |
| Duplicate transactions | Not measured | Not measured | 0 |
| DB connection exhaustion | Not measured | Not measured | None |
| Process restarts / memory growth | Not measured | Not measured | None |

**Conclusion:** capacity is **unknown**, not assumed. Once a staging environment is available, run the scripts in the order above and fill in this table with actual numbers (include k6 summary output and server-side metrics).

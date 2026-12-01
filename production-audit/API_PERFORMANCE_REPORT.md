# API Performance Report

Date: 2026-11-26. No live traffic was generated against production or staging. All numbers below are from static analysis, build output and unit tests; load-test results are pending (see `LOAD_TEST_REPORT.md`).

## 1. Endpoint surface

98 application routes across 9 routers. Most handlers are synchronous `def` and therefore run in FastAPI's threadpool; DB work is blocking but off the event loop. Three handlers were `async def` while doing blocking work and were corrected as follows:

| Endpoint | Issue | Fix |
|---|---|---|
| `POST /api/import/excel` | `openpyxl` + sync DB work on event loop, no upload cap | Bounded chunked upload read; N+1 preloading reduces DB work per row. Work is still synchronous inside the async handler — see REMAINING_ISSUES |
| `POST /api/leads/{id}/documents` | Whole file read before size check, sync filesystem write on loop | Bounded read before storage call |
| `GET /api/stream/leads` | Sync DB lookup before streaming | Left unchanged; SSE client is currently unused |

## 2. Latency risks by endpoint class

| Class | Risk | Mitigation status |
|---|---|---|
| `/api/auth/login`, `/api/auth/refresh` | Brute force / token minting | Fixed: per-IP 10/min and 30/min sliding windows |
| `/api/import/*` | Expensive parsing, unbounded error lists | Partly fixed: upload cap, preloaded lookups, bounded `batches`/`errors` with aggregate counts |
| `/api/reports/*` | `q.all()` with no row limit; synchronous XLSX/JSON; PDF queue | Deferred: needs pagination/keyset and background processing for synchronous exports |
| `/api/dashboard` and aggregates | Non-sargable date expressions; 60 s cache | Partly fixed: cache jitter + commit invalidation; expression indexes not yet added |
| `/api/admin/email/test`, `/api/admin/overdue-digest/run` | Unlimited SMTP sends | Fixed: 10/hour per IP; SMTP jittered retries; masked recipient logs |
| `/api/leads/{id}/*` writes | Concurrent saves could overlap | Frontend now guards per-lead in-flight set; server-side uniqueness/concurrency protection still partial |

## 3. Request/response limits

- Lead list: page size capped at 100 (`leads.py:256`), search debounced 300 ms in the UI.
- Queue/notifications/reassignment lists: bounded (`le(1000)`, `.limit(50)`, `.limit(100)`).
- Import batches/errors: now bounded via `Query` (200 / 5000 max), with counts from aggregate queries so the UI's semantics are unchanged.
- Detailed lead report and several other report endpoints remain unbounded — documented as remaining risk.
- Uploads: 15 MB cap, chunked reads, 413 on overflow.

## 4. Error handling

- All uncaught exceptions now produce `500 {"detail":"Internal server error","error_id":"<request id>"}`, with full traceback in server logs. HTTPExceptions raised deliberately by endpoints are unchanged.
- Missing Authorization header still returns 403 (FastAPI `HTTPBearer` default) while invalid tokens return 401. Left unchanged to avoid client-side behaviour changes; documented.
- `Retry-After` is returned with 429 responses.

## 5. Timeouts and retries

- DB: `connect_timeout=10`, `pool_timeout=30`, keepalives, and new `statement_timeout=30000`.
- SMTP: `SMTP_TIMEOUT=30` (floor of 5 s), 3 attempts with **jittered** delays now.
- Frontend axios timeout: 15 s default, 60 s for imports/list fetches.
- No outbound HTTP clients exist, so no HTTP timeout gaps.

## 6. What still needs measurement

We cannot claim any latency or capacity numbers without a staging run. Targets to evaluate with `load-tests/`:

- p95 < 500 ms for dashboard, leads list, queue, notifications, masters.
- Error rate < 1% under expected load.
- No DB connection exhaustion; no monotonic memory growth in a 1 h soak.
- Auth endpoints: verify 429 behaviour and that legitimate retries are not locked out.

Run `k6 run load-tests/normal-load.js` etc. against staging with `EMAIL_ENABLED=false`, and record results in `LOAD_TEST_REPORT.md`.

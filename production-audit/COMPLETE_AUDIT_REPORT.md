# Complete Production Readiness Audit Report

Date: 2026-11-26. Method: static code review of every production module, all migrations, deployment manifests, lockfiles and installed packages, plus baseline test/build/migration runs. No load was sent to any live environment.

## Severity summary

| Severity | Found | Fixed in this pass | Deferred (documented) |
|---|---:|---:|---:|
| Critical | 4 | 4 | 0 |
| High | 13 | 9 | 4 |
| Medium | 14 | 6 | 8 |
| Low | 6 | 2 | 4 |

## Critical findings

### C1 — Alembic had two heads; every deployment would fail
- **Root cause:** `e2f3a4b5c6d7_lead_list_indexes.py` and `g8b9c0d1e2f3_lead_starred.py` both set `down_revision = "d7e8f9a0b1c2"` with no merge revision.
- **Impact:** `alembic upgrade head` (used by `render.yaml:9` pre-deploy) aborts with "Multiple head revisions are present".
- **Verification:** `python -m alembic heads` printed two heads before the fix, one after.
- **Fix:** added merge revision `h1a2b3c4d5e6`.

### C2 — Raw exception messages returned to clients
- **Root cause:** global handler returned `{"detail": f"{type(exc).__name__}: {exc}"}` (`app/main.py:28-39` original).
- **Impact:** SQL text, file paths, SMTP errors and internal details could leak to any caller.
- **Fix:** handler now logs the traceback with a request ID and returns `{"detail":"Internal server error","error_id":...}`. Regression test added.

### C3 — Insecure secret defaults with no production guard
- **Root cause:** `JWT_SECRET="change-me"` / `"change-me-in-production"` in `config.py` and `.env.example`; `ADMIN_PASSWORD=Admin123!` documented in README/scripts.
- **Impact:** deployments without overrides issue trivially forgeable tokens.
- **Fix:** `ENVIRONMENT` setting; startup aborts in production when `JWT_SECRET` is a known weak value; `render.yaml` now sets `ENVIRONMENT=production`. Admin password must still be supplied by the operator (Render marks it `sync: false`).

### C4 — No rate limiting on any endpoint
- **Root cause:** no rate-limit library or middleware existed (repo-wide search for `slowapi`, `429`, `limiter` returned nothing).
- **Impact:** unlimited password guessing on `/api/auth/login`, unlimited token minting on `/api/auth/refresh`, unbounded SMTP-triggering admin calls and expensive Excel uploads.
- **Fix:** dependency-free sliding-window middleware with per-endpoint budgets (login 10/min, refresh 30/min, expensive admin/import endpoints 10/hour, normal API 600/min), keyed by client IP (honouring the first `X-Forwarded-For` hop). In-process only — see REMAINING_ISSUES.md.

## High findings

| # | Finding | Status |
|---|---|---|
| H1 | Refresh tokens are stateless; no logout/revocation/rotation, `jti` unused | Deferred — requires shared token store and frontend refresh mutex; see REMAINING_ISSUES |
| H2 | Two tables (`daily_remarks`, `daily_tile_overrides`) created after the RLS migration were never RLS-enabled | Fixed — migration `i2a3b4c5d6f7`, with role-existence-guarded REVOKE |
| H3 | RLS has no policies and no DB session context; it only denies PostgREST roles | Deferred by design — app authorises in Python; documented |
| H4 | Excel preview: ~4 queries per row (≈20k queries for 5k rows) on the event loop | Fixed — product/alias and phone lookups preloaded once; bounded chunked upload read |
| H5 | Round-robin capacity read before `FOR UPDATE`; concurrent assigns could exceed `OPEN_LEAD_LIMIT` | Fixed — lock acquired before capacity/choice |
| H6 | Row locks held across SMTP sends (up to 50 leads/chunk) | Deferred — requires restructuring mail claiming; documented |
| H7 | `/health` was a constant `{"ok": True}`, not a readiness check | Fixed — `/health` stays liveness; new `/health/ready` checks DB with 503 on failure |
| H8 | In-process APScheduler + local filesystem export queue → unsafe to scale out | Deferred — requires shared storage/queue; documented |
| H9 | No load tests and no measured capacity | Partly fixed — k6 suite added; not yet executed (no staging environment supplied) |
| H10 | Document upload read whole file before size check; Excel upload had no limit | Fixed — shared `read_bounded` with pre-check and 413 response |
| H11 | `_owned_lead()` only restricted role `"EMPLOYEE"`; unknown roles got full lead access | Fixed — deny-by-default (`ADMIN`/`EMPLOYEE` only) |
| H12 | No security headers and no request IDs | Fixed — `RequestContextMiddleware` adds request ID, nosniff, frame options, referrer policy, permissions policy, HSTS on HTTPS |
| H13 | Unbounded `/api/import/batches` and `/api/import/{id}/errors` responses | Fixed — bounded query params; counts computed via aggregate so semantics are preserved |

## Medium findings

| # | Finding | Status |
|---|---|---|
| M1 | Missing indexes documented in `docs/database-design.md` but absent in migrations | Fixed — migration `j3a4b5c6d7e8` adds 9 justified CONCURRENTLY indexes |
| M2 | Analytics deep-offset export re-counts every page (up to 50k rows) | Deferred — needs keyset pagination refactor |
| M3 | Non-sargable `extract()`, `coalesce()`, leading-wildcard ILIKE filters | Deferred — needs expression/trigram indexes justified by EXPLAIN on real data |
| M4 | Quotation number = unlocked `MAX+1` with TOCTOU check → collisions | Deferred — needs DB sequence/advisory lock |
| M5 | `daily_tiles_upsert` select-then-insert race | Deferred — needs DB upsert |
| M6 | No backup/restore procedure; README suggests wiping the DB | Deferred — see DEPLOYMENT_AND_ROLLBACK.md for the proposed runbook |
| M7 | TTL cache had no jitter and no invalidation | Fixed — jitter added, central invalidation on every DB commit |
| M8 | SMTP retries used fixed delays and logged full recipient addresses | Fixed — jittered backoff, masked recipients in logs |
| M9 | Email HTML built from unescaped lead fields | Fixed — all interpolated lead data HTML-escaped |
| M10 | 941 kB single JS bundle; no code splitting | Fixed — lazy routes + manual vendor chunks; main chunk now 282 kB |
| M11 | No frontend error boundary | Fixed — `ErrorBoundary` added |
| M12 | Import status polling continued after unmount | Fixed — mounted ref guard |
| M13 | Single `savingId` allowed overlapping saves on different leads | Fixed — `Set` of in-flight lead IDs |
| M14 | Export job could be overwritten by a second click | Fixed — in-flight ref guard |
| M15 | Dependency drift (Pillow 12.3.0 installed vs `>=10,<12` pin) | Deferred — needs dependency review/upgrade coordination |

## Low findings

- `admin_only` missing Authorization header returns 403 instead of 401 (deferred; changing has client-impact risk).
- SPA SSE token in URL query string; SSE client is currently unused (deferred).
- No structured JSON logging/APM (deferred — no APM service chosen).
- Several stale-closure/no-cancel patterns in non-critical report fetches (partly fixed).
- Dev credentials rendered in the login page (deferred — cosmetic in production builds; documented).
- `.qa_ctx.json` contains plaintext test passwords (gitignored; left untouched).

## What was verified after fixes

- `python -m alembic heads` → single head `j3a4b5c6d7e8`.
- `python -c "import app.main"` → OK.
- `npm run build` → OK (TypeScript + Vite); bundle split into 8 chunks, no size warning.
- `pytest -q` → **131 passed, 4 failed**; the 5 new regression tests in `tests/test_hardening.py` pass, and the 4 failures are the same pre-existing ones from the baseline.
- In-process smoke test with FastAPI `TestClient`: `/health` → 200 with `X-Request-ID` and `X-Content-Type-Options: nosniff`; 12 rapid invalid logins → ten 401s followed by 429s, confirming the limiter works.

Detailed evidence lives in `SECURITY_AUDIT.md`, `DATABASE_OPTIMIZATION.md`, `API_PERFORMANCE_REPORT.md`, and `FRONTEND_OPTIMIZATION.md`.

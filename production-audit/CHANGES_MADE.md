# Changes Made

Date: 2026-11-26. Checkpoint: git tag `pre-audit-checkpoint` at the pre-change `HEAD` (which included one local unpushed UI commit). No production data was deleted or rewritten. No business rules, role semantics or visual design were changed.

## New files — backend

| File | Purpose |
|---|---|
| `backend/app/core/http_middleware.py` | Dependency-free sliding-window rate limiter (per endpoint class) and request-context/security-header middleware |
| `backend/app/utils/uploads.py` | `read_bounded()` — bounded, chunked multipart reads with 413 on overflow |
| `backend/tests/test_hardening.py` | Regression tests for rate limiting, error sanitisation, email escaping, upload cap and cache jitter/invalidation |
| `backend/alembic/versions/h1a2b3c4d5e6_merge_indexes_and_starred_heads.py` | Merges the two open Alembic heads |
| `backend/alembic/versions/i2a3b4c5d6f7_rls_daily_tables.py` | RLS + guarded REVOKE for daily diary tables |
| `backend/alembic/versions/j3a4b5c6d7e8_hot_path_indexes.py` | 9 CONCURRENTLY indexes for documented hot query paths |

## Modified files — backend

| File | Change |
|---|---|
| `app/core/config.py` | Added `ENVIRONMENT`, rate-limit settings, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_STATEMENT_TIMEOUT_MS` |
| `app/main.py` | Production weak-secret guard; error handler no longer leaks exception text; CORS wildcard-with-credentials guard; middleware wiring; new `/health/ready` endpoint; `/health` remains liveness |
| `app/db/session.py` | Configurable pool sizes, 30 s statement timeout, `_AppSession` that invalidates aggregate caches after every commit |
| `app/api/auth.py` | *(unchanged)* — rate limiting applied in middleware instead |
| `app/api/importer.py` | Bounded Excel upload; preloaded product/alias and phone lookups (N+1 fix); bounded `batches` and `errors` with aggregate counts |
| `app/api/leads.py` | Bounded document upload; `_owned_lead()` deny-by-default; cache registration |
| `app/api/dashboard.py` | Cache registration |
| `app/services/lead_service.py` | Round-robin pointer locked before capacity read, closing the `OPEN_LEAD_LIMIT` race |
| `app/services/email_service.py` | Jittered retry backoff; HTML-escaped lead data in all email bodies; recipient addresses masked in logs |
| `app/services/ttl_cache.py` | TTL jitter, registry and `invalidate_all()` |
| `app/services/live.py` | `bump()` invalidates caches |
| `.env.example` | Documents new environment/rate-limit/DB settings |
| `render.yaml` | Sets `ENVIRONMENT=production` |

## New files — frontend

| File | Purpose |
|---|---|
| `frontend/src/components/ErrorBoundary.tsx` | Prevents a render error from blanking the app |

## Modified files — frontend

| File | Change |
|---|---|
| `frontend/src/main.tsx` | Wraps routes in `ErrorBoundary` |
| `frontend/src/routes/router.tsx` | Lazy-loads Analytics/CreateLead/EmployeeDailyReport with `Suspense` |
| `frontend/src/pages/index.tsx` | Removed page re-exports; import poll cancellation guard; per-lead in-flight `Set` replaces single `savingId`; export job in-flight guard |
| `frontend/vite.config.ts` | `manualChunks` for charts/React/router/axios |

## New files — load testing

`load-tests/config.js`, `normal-load.js`, `stress.js`, `spike.js`, `soak.js`, `critical-api.js`, `auth.js`, `concurrent-writes.js`, `README.md`.

## Reports

All 11 reports in `production-audit/`.

## Verification performed

| Check | Before | After |
|---|---|---|
| `python -m alembic heads` | 2 heads | 1 head (`j3a4b5c6d7e8`) |
| `python -c "import app.main"` | OK | OK |
| `npm run build` | OK, 941.50 kB single JS chunk, 500 kB warning | OK, 282.30 kB main chunk + 7 split chunks, no warning |
| `pytest -q` | 126 passed, 4 failed | 131 passed, 4 failed (5 new regression tests pass; same 4 pre-existing failures) |

The 4 pre-existing failures are in `tests/test_lead_completion.py` (2) and `tests/test_report_counts.py` (2); they are unrelated to these changes and are documented in `REMAINING_ISSUES.md`.

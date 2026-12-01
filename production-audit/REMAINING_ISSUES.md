# Remaining Issues

Nothing here was silently changed. Each item states the issue, why it was not fixed in this pass, and what is required.

## Critical / High

### R1 — Refresh-token revocation and server-side logout (High)
`jti` is issued but never validated; refresh "rotation" does not revoke old tokens; there is no logout endpoint and no password recovery. Fixing this requires a shared token store (DB table or Redis) **and** a frontend mutex: the current axios interceptor fires one refresh per failed request, so revoking old tokens would cause concurrent refreshes to fail and unexpectedly sign users out.
**Required:** approve a token denylist/rotation store; add a single-flight refresh interceptor; add logout/password-recovery endpoints; regression-test concurrency.

### R2 — Horizontal scaling blockers (High)
APScheduler, `live.py` state and the filesystem export queue are process-local; local `STORAGE_DIR` is not shared. Multiple replicas would duplicate scheduled emails and lose cross-instance jobs/files.
**Required:** decision on shared storage/queue (object storage + DB-backed job queue, or Redis). Not introduced without approval.

### R3 — Distributed rate limiting (High)
The new limiter is per process. Behind a load balancer each replica has its own budget.
**Required:** shared counter store, tied to R2 infrastructure decision.

### R4 — Row locks held across SMTP sends (High)
`scheduler.py:290-331` holds `FOR UPDATE SKIP LOCKED` rows while sending up to 50 emails. Under SMTP outage, locks persist for many seconds.
**Required:** restructure to claim rows, commit, send, then record results in a short second transaction. Needs careful testing of the existing fail-open/idempotency behaviour.

### R5 — Load-test evidence missing (High)
Scripts exist but were not run: no staging environment, credentials or infrastructure budget were supplied. **10,000-user capacity is not claimed.**
**Required:** staging URL with `EMAIL_ENABLED=false`, disposable DB copy, and permission to generate load.

## Medium

### R6 — Backup and restore (Medium)
No `pg_dump`/`pg_restore` procedure exists; README suggests wiping the database as a remedy.
**Required:** implement scheduled backups (Supabase PITR or `pg_dump` to object storage) and rehearse a restore. See `DEPLOYMENT_AND_ROLLBACK.md`.

### R7 — Unbounded report endpoints (Medium)
`/api/reports/detailed-leads` and several others call `.all()` with no limit; the UI renders all rows.
**Required:** server-side pagination + UI controls; changes report UX, so not done blind.

### R8 — Non-sargable analytics queries (Medium)
`extract()`, `coalesce()` and leading-wildcard `ILIKE` defeat indexes.
**Required:** `EXPLAIN ANALYZE` on production-sized data, then expression or trigram indexes where justified.

### R9 — Quotation numbering and daily-tile upsert races (Medium)
`MAX+1` TOCTOU and select-then-insert races remain.
**Required:** DB sequence/advisory lock and `ON CONFLICT DO UPDATE`, each with data-compatibility testing.

### R10 — Dependency drift (Medium)
Pillow 12.3.0 installed vs `Pillow>=10,<12` pin; Vite 5 behind current major.
**Required:** coordinated dependency upgrade with full test/build run.

### R11 — Observability (Medium)
No centralised logs, APM, error tracker, disk/network metrics, billing alerts or autoscale policy.
**Required:** choose provider(s) and configure; no external service was introduced without approval.

## Low

- Missing auth header returns 403 instead of 401 (`HTTPBearer` default) — changing could affect client error handling.
- SSE JWT in URL query string; SSE client currently unused — remove or move to a header-based mechanism later.
- No CSP — deliberately omitted because recharts/Tailwind rely on inline styles; would require a UI-affecting refactor.
- Dev credentials text in the production bundle — cosmetic; no API keys are exposed.
- Admin diagnostics can return SMTP driver error strings to admins — low exposure, admin-only.
- Four pre-existing test failures (same at baseline, not caused by these changes):
  - `test_lead_completion.py` — 2 parametrized cases expect `sla_state=PENDING` after a status change to a terminal status; production code intentionally keeps `COMPLETED` via `stop_followup_sla()`. The **test expectation is stale**, not the business logic. Do not "fix" by changing production behaviour without product approval.
  - `test_report_counts.py` — 2 cases use a flat `Mock` chain that does not stub the second aggregate query added earlier in `_product_live_payload`; the fixture is stale, not a runtime defect. Fixing requires a smarter `db.query` side effect in the test.
  Both were left untouched to avoid silently changing business logic or masking real regressions.

## Deliberate non-changes

- No CRM functionality added or removed; no UI redesign; no database data deleted/migrated; no new paid service or infrastructure introduced.
- RLS remains "no policies, backend authorises in code" — this is the existing documented design; adding policies without a DB session context would not improve tenancy isolation.

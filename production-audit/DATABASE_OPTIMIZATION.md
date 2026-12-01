# Database Optimisation Report

Date: 2026-11-26. Method: static review of `app/db/`, all 26 Alembic revisions, all ORM models and every query construction site. No live `EXPLAIN` was possible without a staging database; recommendations are evidence-based but should be confirmed with query plans on real data.

## 1. Schema and constraints

- 21 tables, UUID primary keys generated in Python (`models/__init__.py:16-17`), `created_at`/`updated_at` server defaults.
- Unique constraints: `roles.name`, `users.email`, lookup names, `leads.enquiry_number`, `quotations.quotation_number`, partial unique indexes for `leads.legacy_enquiry_no` and non-empty `leads.contact_number_norm`, and composite unique for `daily_tile_overrides (employee_id, day, tile_key)`.
- Gap: `users.phone` has no unique constraint; duplicate phones can be created under concurrency (app-level check only).
- Model/DB metadata diverge (composite unique only in migration; no `deleted_at` despite docs). Autogenerate would propose changes — verify before using it.

## 2. Migration chain

Before the fix, `python -m alembic heads` reported **two heads**:
```
e2f3a4b5c6d7 (head)   # lead list indexes
g8b9c0d1e2f3 (head)   # lead starred
```
`render.yaml` runs `alembic upgrade head` on every deploy, so deployment would fail. Added:

| Revision | Purpose |
|---|---|
| `h1a2b3c4d5e6` | Merge the two heads (no data change) |
| `i2a3b4c5d6f7` | Enable RLS on `daily_remarks` / `daily_tile_overrides`; role-existence-guarded REVOKE for Supabase roles |
| `j3a4b5c6d7e8` | Nine `CREATE INDEX CONCURRENTLY` statements for documented hot paths |

After the fix: `python -m alembic heads` → `j3a4b5c6d7e8 (head)`.

**No production data was deleted, migrated or rewritten.** All new migrations are additive and reversible.

## 3. Indexes added (justification)

| Index | Query evidence |
|---|---|
| `leads(status_id)` | `/api/leads` status filter and `status_id IN (...)` for NOT_INTERESTED (`leads.py:272-283`) |
| `leads(source_id)` | `/api/leads` source filter (`leads.py:274-275`) |
| `leads(product_id)` | `/api/leads` product filter (`leads.py:276-277`) |
| `leads(sla_state, sla_deadline)` | SLA sweep and `sla` filter (`scheduler.py`, `leads.py:284-287`) |
| `leads(next_followup_at)` | reminder sweep (`scheduler.py`) |
| `lead_assignments(employee_id, is_current)` | assignment history queries in scheduler/dashboard |
| `lead_activities(activity_type, activity_at)` | global Work Progress filters without lead ID |
| `notifications(user_id, is_read, created_at DESC)` | `/api/notifications` and scheduler reminder checks |
| `lead_status_history(lead_id, changed_at)` | timeline queries |

All are created with `CONCURRENTLY` inside `autocommit_block()` so writes are not blocked during deployment.

## 4. Connection pooling

Original settings (kept as safe defaults for the Supabase Session pooler, which caps concurrent clients):

```
pool_size=3, max_overflow=2, pool_timeout=30, pool_recycle=180,
pool_pre_ping=True, connect_timeout=10, keepalives enabled
```

Changes:
- Pool sizes are now configurable via `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` (defaults unchanged) so they can be tuned to the actual pooler plan.
- Added `DB_STATEMENT_TIMEOUT_MS=30000` via psycopg `options`, preventing runaway queries from holding connections indefinitely.

**Capacity caveat:** 5 connections per instance is appropriate for a single instance on the current Supabase plan but cannot serve 10,000 concurrent users; horizontal scaling requires a pooler/plan review (see `REMAINING_ISSUES.md`). No second engine exists in application code; all sessions come from the one factory.

## 5. N+1 queries fixed

- **Excel preview** (`importer.py`): previously up to 3 product queries + 1 lead-existence query per spreadsheet row (~20k queries for 5k rows) while blocking the event loop. Product/alias indexes are now loaded once (`_preload_product_indexes`) and known phone numbers are loaded once (`known_phones`), with optional parameters that preserve the previous behaviour for other callers/tests.
- **Background import** now reuses the same product index.
- `auto_assign()` now takes the round-robin `FOR UPDATE` lock before reading capacity, closing a race that could exceed `OPEN_LEAD_LIMIT`.

## 6. Remaining query issues (not fixed in this pass)

| Issue | Evidence | Why deferred |
|---|---|---|
| Deep-offset export loop re-counts every page (`iter_export_rows`) | `analytics.py:1305,1349-1364` | Needs keyset pagination redesign; changing report output order would alter behaviour |
| Non-sargable `extract()`, `coalesce()`, leading-wildcard `ILIKE` | `analytics.py:192-194,823-826`, `leads.py:261-266` | Needs expression/trigram indexes justified by `EXPLAIN ANALYZE` on production-sized data |
| Quotation number `MAX+1` TOCTOU | `quotation_form.py:107-117`, `leads.py:1392-1397` | Needs DB sequence or advisory lock; risk of changing numbering behaviour |
| `daily_tiles_upsert` select-then-insert | `dashboard.py:3193-3206` | Needs PostgreSQL `ON CONFLICT DO UPDATE` migration |
| Row locks held across SMTP sends | `scheduler.py:290-331` | Requires restructuring job claiming; currently fail-open by design |
| Several per-lead `db.get()` loops in scheduler/report code | `scheduler.py:84-137,220-226`, `dashboard.py:250-268` | Read-only and bounded in most paths; lower priority |

## 7. Caching

- `ttl_cache.py` gained TTL jitter (±10%) to avoid synchronised expiry stampedes, a registry, and `invalidate_all()`.
- `_AppSession.commit()` invalidates all registered caches after every successful commit, so dashboards and counters are never stale for a full TTL after a write.
- Cache keys still include raw search strings (retained in memory for ~60 s) — aggregates only, no customer rows.

## 8. Backup and restore

No backup/restore mechanism existed. No backup was performed during this audit (no production access). A proposed runbook is in `DEPLOYMENT_AND_ROLLBACK.md`; **it must be implemented and rehearsed before production traffic**.

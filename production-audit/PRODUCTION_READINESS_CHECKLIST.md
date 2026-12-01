# Production Readiness Checklist

Legend: **PASS** = verified fixed/working · **PARTIAL** = improved but incomplete · **NOT DONE** = remains open · **NOT TESTED** = requires staging/production access.

## DATABASE (5)

| # | Check | Status | Notes |
|---|---|---|---|
| 1 | Connection pooling | PARTIAL | QueuePool with pre-ping/recycle/timeout, configurable sizes, 30 s statement timeout; 5 connections/instance still limits scale |
| 2 | Slow query optimisation | PARTIAL | Excel N+1 eliminated; other non-sargable queries documented and deferred |
| 3 | Index review | PASS | 9 justified CONCURRENTLY indexes added; migration head merged |
| 4 | Connection limit verification | NOT TESTED | Pool settings verified in code; must check `pg_stat_activity` under load |
| 5 | Backup and restore verification | NOT DONE | No backup exists; runbook proposed in DEPLOYMENT_AND_ROLLBACK.md |

## BACKEND (5)

| # | Check | Status | Notes |
|---|---|---|---|
| 6 | API rate limiting | PARTIAL | Per-endpoint in-process limiters added; shared store needed for multi-instance |
| 7 | Outbound timeouts | PASS | DB connect/pool/statement timeouts and SMTP timeout verified |
| 8 | Retry backoff and jitter | PARTIAL | SMTP retries now jittered; no circuit breaker; other callers are not retried |
| 9 | Background processing | PARTIAL | Excel/PDF jobs exist and are bounded; export queue is filesystem/local-process only |
| 10 | Pagination | PARTIAL | Lead list, queue, notifications, import batches/errors bounded; report endpoints unbounded |

## ARCHITECTURE (5)

| # | Check | Status | Notes |
|---|---|---|---|
| 11 | Stateless instances | NOT DONE | APScheduler, live state and export queue are process-local |
| 12 | Shared sessions | PARTIAL | JWT sessions are stateless (no server state), but tokens cannot be revoked |
| 13 | Health checks | PARTIAL | `/health` liveness + new `/health/ready`; no startup/readiness probe config in render.yaml beyond liveness path |
| 14 | Multi-instance testing | NOT TESTED | Only one instance deployed; no test performed |
| 15 | Single-point-of-failure review | PARTIAL | Single DB + single container + local storage identified; documented in REMAINING_ISSUES |

## INFRASTRUCTURE AND COST (5)

| # | Check | Status | Notes |
|---|---|---|---|
| 16 | CPU and memory monitoring | NOT DONE | No APM/metrics agent; request IDs and structured logs are partially in place |
| 17 | Disk and network monitoring | NOT DONE | No disk/network alerting |
| 18 | Bounded autoscaling | NOT DONE | Single static instance; no autoscale configuration |
| 19 | Billing and quota alerts | NOT DONE | Render/Supabase billing alerts not configured in repo |
| 20 | Third-party and AI usage limits | PASS | No AI service; SMTP chunking/retry caps and rate limits added |

## SECURITY (5)

| # | Check | Status | Notes |
|---|---|---|---|
| 21 | Server-side authorisation | PASS | Verified across all ID-addressed endpoints; `_owned_lead` hardened |
| 22 | Input validation and parameterised queries | PASS | No SQL injection found; uploads bounded; typed bodies and allowlists |
| 23 | Secrets outside source code | PARTIAL | Defaults guarded in production; `.env` gitignored; secrets not in code |
| 24 | Authentication rate limiting | PASS | Login 10/min, refresh 30/min per IP with Retry-After |
| 25 | No exposed frontend secrets | PARTIAL | No API keys in frontend; dev credentials text remains in bundle |

## TESTING AND MONITORING (6)

| # | Check | Status | Notes |
|---|---|---|---|
| 26 | Expected-load testing | NOT DONE | Scripts ready; not executed (no staging environment) |
| 27 | Stress testing | NOT DONE | Script ready; not executed |
| 28 | Spike testing | NOT DONE | Script ready; not executed |
| 29 | p95 and p99 measurements | NOT DONE | Thresholds configured; no measurements yet |
| 30 | Centralised logging and error tracking | PARTIAL | Request IDs + server-side traceback logging; no central aggregator/error tracker |
| 31 | End-to-end rollback testing | NOT DONE | Rollback plan documented but not rehearsed |

**Overall:** not production-ready for high traffic yet. Critical code defects are fixed, but infrastructure/observability, load-test evidence, backup/restore and token revocation remain open before a 10,000-user claim can be made.

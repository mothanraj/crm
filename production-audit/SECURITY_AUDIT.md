# Security Audit

Date: 2026-11-26. Scope: all backend API modules, auth/session/security code, frontend sources, SMTP service, migrations and deployment config. No destructive or live exploitation tests were run.

## 1. Authentication

| Check | Result |
|---|---|
| Login endpoint | `POST /api/auth/login` — bcrypt verify, uniform 401, no account lockout originally |
| Token format | JWT HS256 with `sub`, `typ`, `iat`, `exp`, `jti` (`app/core/security.py:19-33`) |
| Access / refresh lifetime | 60 min / 7 days (`config.py:11-12`) |
| Refresh "rotation" | Mints a new pair but **does not revoke** the old token; `jti` is issued but never checked. No logout endpoint, no password recovery, no OTP in the application |
| Rate limiting | Added during this audit: login 10/min, refresh 30/min per IP |
| Weak default secret | Fixed: `ENVIRONMENT=production` aborts startup on weak `JWT_SECRET`; Render generates a secret and now sets the environment flag |
| SSE token | Query-string JWT (`/api/stream/leads?token=`) is logged by proxies; client is currently unused |

**Remaining risk (High):** stolen refresh tokens stay valid for 7 days and there is no server-side logout. Fixing this correctly requires a shared token denylist/rotation store plus a frontend refresh mutex to avoid unexpected logouts from concurrent 401s (the frontend currently fires one refresh per failed request). Deferred and documented in `REMAINING_ISSUES.md`.

## 2. Authorisation / IDOR

- 98 API routes inventoried. Only `/health`, SPA routes, `login`, `refresh` and the SSE route lack `Depends(current_user)`; SSE validates the query token itself.
- Every ID-addressed sensitive operation checked during the audit had a server-side role or ownership check: lead writes (`_require_lead_write` + `_owned_lead`), notifications, daily remarks/tiles, export jobs (owner check by user ID), employee management, import batches, period reports, analytics and admin maintenance.
- **Fixed:** `_owned_lead()` previously restricted only role `"EMPLOYEE"`, so a user with any other non-admin role could read any lead by ID. It now denies by default (`ADMIN`/`EMPLOYEE` only).
- Admin cross-record access is by design. `_require_staff()` prevents managing admin accounts via the employees API.
- `GET /api/masters` exposes active employee names/IDs to any authenticated user — consistent with existing UI needs, not a cross-user data leak.

## 3. Input validation / injection

- **SQL injection:** none found. All application queries use SQLAlchemy ORM; the only `text()` calls are `pg_try_advisory_lock(:key)` with bound parameters (`email_service.py:59,73`). `LIKE` wildcards are escaped. UUID/date/report-type filters are validated/allowlisted.
- **Command injection:** no `subprocess`, `os.system`, `eval`, `exec`, `pickle` or shell invocation in `app/`.
- **Uploads:** fixed bounded reads (15 MB cap, chunked, 413 on overflow) for Excel and documents; filename sanitisation and extension allowlist already existed; path traversal is guarded in the SPA fallback and storage helper.
- **Pydantic validation:** most bodies are typed; some query filters remain plain strings but are parsed allowlisted or via `_parse_uuid`. `ExportRequest.params` remains an arbitrary dict (deferred).

## 4. Data exposure

- **Fixed:** global 500 handler no longer returns raw exception text (`main.py`), regression-tested.
- **Fixed:** SMTP log lines now mask recipient addresses (`_mask_email`); exception details from SMTP remain server-side.
- **Fixed:** all lead fields interpolated into assignment/digest HTML emails are escaped with `html.escape(..., quote=True)`.
- Admin diagnostics (`/api/admin/email/diagnose`) return SMTP host/port and status flags, no credentials.
- Import job error text is stored in `import_batches.error_message` and surfaced to admins; it may contain driver messages. Deferred (admin-only).

## 5. Transport / browser security

- **Fixed:** `RequestContextMiddleware` adds `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, and HSTS on HTTPS requests, plus `X-Request-ID` on every response.
- **Fixed:** CORS wildcard (`*`) with credentials is now rejected — credentials are disabled and a critical warning is logged.
- CSP was **not** added: recharts/Tailwind rely on inline styles, and a strict CSP would alter the existing UI. Documented as a deliberate trade-off.
- No `dangerouslySetInnerHTML`, `innerHTML`, `eval` or frontend console logging of lead data was found. React text interpolation escapes content.

## 6. Rate limiting

| Endpoint class | Budget | Rationale |
|---|---:|---|
| `/api/auth/login` | 10 / min / IP | Brute-force protection |
| `/api/auth/refresh` | 30 / min / IP | Token-mint abuse |
| `/api/import/excel`, `/api/admin/email/test`, `/api/admin/overdue-digest/run`, `/api/employees/*` | 10 / hour / IP (60/hour for employees) | Expensive parsing, SMTP send and admin mutations |
| Other `/api/*` | 600 / min / IP | Generous enough for SPA polling |

Limitation: the limiter is per process. Behind multiple replicas each instance enforces its own budget; a shared store is needed before horizontal scaling.

## 7. Secrets and configuration

- No production secret is hard-coded in Python source; insecure defaults were the issue and are now guarded in production.
- `backend/.env` exists and is gitignored; `.env.example` now documents `ENVIRONMENT`, rate limits and DB pool settings.
- `render.yaml` supplies `JWT_SECRET` via `generateValue`; `DATABASE_URL`, `ADMIN_PASSWORD` and `FRONTEND_URL` are operator-supplied (`sync: false`).
- Company bank account/IFSC appear in the quotation PDF/UI by design (business data, not credentials).

## 8. Dependency posture

- No known malicious packages; versions are current-ish (FastAPI 0.115.14, SQLAlchemy 2.0.52, React 18.3.1, Vite 5.4.21).
- `Pillow 12.3.0` is installed although `requirements.txt` pins `<12` — environment drift that should be reconciled.
- `npm audit` / `pip-audit` were not run (they would require network access and may write lockfiles); recommended in CI.

## 9. Summary of security fixes applied

1. Error-detail sanitisation + request IDs.
2. Production secret guard.
3. Per-endpoint rate limiting.
4. Security headers + CORS wildcard guard.
5. Deny-by-default lead ownership.
6. Bounded uploads.
7. HTML-escaped email content and masked recipient logs.
8. Jittered SMTP retries.

Open items: token revocation/rotation, distributed rate limiting, CSP, admin diagnostic error detail, dependency audit automation.

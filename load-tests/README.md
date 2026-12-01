# Load testing (k6)

Run these against **staging only**, never production.

```powershell
# Install k6 (Windows): winget install k6 --source winget
$env:BASE_URL = "https://your-staging-url"
$env:EMAIL = "admin@crm.local"
$env:PASSWORD = "<staging admin password>"
k6 run load-tests/normal-load.js
k6 run load-tests/stress.js
k6 run load-tests/spike.js
k6 run load-tests/soak.js
k6 run load-tests/critical-api.js
k6 run load-tests/auth.js
k6 run load-tests/concurrent-writes.js
```

Safety requirements:

- Staging must have `EMAIL_ENABLED=false`, `ENVIRONMENT=staging`, no real SMTP/SMS/payment credentials, and a database that is a copy of production (or representative seeded data).
- Do not point these scripts at a production URL. `BASE_URL` must be set explicitly in CI.
- `concurrent-writes.js` mutates lead statuses; use a disposable staging database copy.
- Monitor backend RSS, DB connection count (`pg_stat_activity`), and slow queries while tests run. Soak test is 1 hour.

Stages available in `normal-load.js`: 50 → 100 → 250 VUs. `stress.js`: 250 → 500 → 1000 → 2500. `spike.js`: jumps to 5000. 10,000 VU runs are intentionally not scripted by default because the current single-instance deployment cannot support them; see LOAD_TEST_REPORT.md.

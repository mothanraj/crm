# Frontend Optimisation Report

Date: 2026-11-26. The visual design and user workflows were preserved; no UI redesign was performed.

## 1. Bundle size (measured)

Before (baseline `npm run build`):
```
index.html                0.69 kB
assets/index-*.css       57.56 kB  (gzip 11.24 kB)
assets/index-*.js       941.50 kB  (gzip 256.68 kB)   <-- 500 kB warning
```

After (fixes applied):
```
index.html                1.00 kB
assets/index-*.css       57.59 kB  (gzip 11.25 kB)
assets/index-*.js       282.30 kB  (gzip  65.72 kB)
assets/charts-*.js      400.07 kB  (gzip 108.54 kB)
assets/react-vendor-*   142.35 kB  (gzip  45.61 kB)
assets/axios-*           51.44 kB  (gzip  19.49 kB)
assets/router-vendor-*   22.50 kB  (gzip   8.28 kB)
assets/createLead-*      10.19 kB  (gzip   3.71 kB)
assets/dailyReport-*     13.59 kB  (gzip   4.42 kB)
assets/analytics-*       20.76 kB  (gzip   5.98 kB)
```

Changes: `manualChunks` in `vite.config.ts` splits charts/React/router/axios into cacheable vendor chunks; `Analytics`, `CreateLead` and `EmployeeDailyReport` are `React.lazy` routes with a `Suspense` fallback. The build warning is gone. Recharts remains in a separate chunk loaded at startup because the main dashboard also renders charts; fully deferring it would require a larger chart-component refactor (deferred).

## 2. Reliability fixes

| Issue | Fix |
|---|---|
| No error boundary; a render error blanked the app | `ErrorBoundary` added in `main.tsx`; logs only a generic message (no lead data in browser console) |
| Import status poll ran up to 30 min after unmount | `mountedRef` guard added to the loop and final state updates |
| Single `savingId` guard allowed overlapping saves on different leads | Replaced with a `Set<string>` of in-flight lead IDs; all guards/disabled states updated |
| A second PDF export click overwrote the first job ID | `exportInFlight` ref prevents a new export until the current job reaches a terminal state |
| No code splitting | Lazy routes + vendor chunks (see above) |

## 3. Existing good patterns preserved

- Leads list uses server-side pagination (15 rows/page) with a 300 ms debounced search and `AbortController`.
- Analytics period/date-range fetches and the login popup already cancel on unmount.
- Export polling already had a `cancelled` flag and timer cleanup.
- Form submit buttons use `busy`/`disabled` state in most components.
- `AppShell` and `HourlyReminderPopup` clean up intervals and listeners.
- Google Fonts is the only external frontend asset.

## 4. Known frontend issues not fixed

| Issue | Why deferred |
|---|---|
| Detailed Lead Report renders all returned rows; backend endpoint unbounded | Needs server-side pagination + UI controls; changes report UX |
| `fetchAllLeads` sequentially pages up to 500 rows with no cancellation | Low frequency; needs coordinated refactor |
| `/masters` fetched independently by many components | Needs a shared cache/query layer; risk of stale UI data |
| SSE client (`services/live.ts`) is unused; token in URL query string | No UI currently subscribes; can be removed or secured later |
| Several report fetches capture stale closures and lack abort controllers | Lower severity; no reproducible data corruption observed |
| `HourlyReminderPopup` uses a global throttle not cleared on logout | Cosmetic/correctness edge case |
| Dev credentials displayed in login page | Inert in production builds; remove later if desired |

## 5. Verification

`npm run build` (tsc + Vite) passes after all changes. No visual/layout classes were changed by this audit.

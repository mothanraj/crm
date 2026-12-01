// Shared configuration. Override with -e BASE_URL=... -e EMAIL=... -e PASSWORD=...
import { check, http } from 'k6';

export const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8000';
export const EMAIL = __ENV.EMAIL || 'admin@crm.local';
export const PASSWORD = __ENV.PASSWORD || 'Admin123!';

// Endpoints that may trigger email/SMS/payment side effects are deliberately
// NOT called. Run these scripts only against staging with EMAIL_ENABLED=false.
export const thresholds = {
  http_req_failed: ['rate<0.01'],
  http_req_duration: ['p(95)<500', 'p(99)<1500'],
};

export function login() {
  const r = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  const ok = check(r, {
    'login 200': (x) => x.status === 200,
    'login returns token': (x) => Boolean(x.json('access_token')),
  });
  return ok ? r.json('access_token') : null;
}

export function authHeaders(token) {
  return { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
}

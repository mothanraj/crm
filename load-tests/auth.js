// Authentication testing, including rate-limit behaviour on login/refresh.
// Expect 200s under normal load and 429s once the per-IP budget is exceeded.
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, thresholds } from './config.js';

export const options = {
  scenarios: {
    auth: { executor: 'ramping-vus', vus: 50, duration: '5m' },
  },
  thresholds: {
    // Auth is intentionally rate-limited; allow controlled 429s here.
    http_req_duration: ['p(95)<500'],
  },
};

export default function () {
  const r = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  check(r, {
    'login 200 or 429': (x) => x.status === 200 || x.status === 429,
    'has rate-limit headers on 429': (x) => x.status !== 429 || Boolean(x.headers['Retry-After']),
  });
  if (r.status === 200) {
    const refresh = r.json('refresh_token');
    if (refresh) {
      const rr = http.post(`${BASE_URL}/api/auth/refresh`, JSON.stringify({ refresh_token: refresh }),
        { headers: { 'Content-Type': 'application/json' }, tags: { name: 'refresh' } });
      check(rr, { 'refresh 200 or 429': (x) => x.status === 200 || x.status === 429 });
    }
  }
  sleep(2);
}

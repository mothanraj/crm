// Normal load: realistic admin journey at increasing concurrency.
// k6 run -e BASE_URL=https://staging.example load-tests/normal-load.js
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, authHeaders, thresholds } from './config.js';

export const options = {
  scenarios: {
    normal: {
      executor: 'ramping-vus',
      stages: [
        { duration: '1m', target: 50 },
        { duration: '2m', target: 100 },
        { duration: '2m', target: 250 },
        { duration: '1m', target: 0 },
      ],
    },
  },
  thresholds,
};

export default function () {
  const login = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  check(login, { 'login ok': (r) => r.status === 200 });
  const token = login.json('access_token');
  if (!token) return;
  const h = authHeaders(token);

  let r = http.get(`${BASE_URL}/api/dashboard`, { headers: h, tags: { name: 'dashboard' } });
  check(r, { 'dashboard ok': (x) => x.status === 200 });
  r = http.get(`${BASE_URL}/api/leads?page=1&size=20`, { headers: h, tags: { name: 'leads-list' } });
  check(r, { 'leads ok': (x) => x.status === 200 });
  r = http.get(`${BASE_URL}/api/dashboard/queue?limit=50`, { headers: h, tags: { name: 'queue' } });
  check(r, { 'queue ok': (x) => x.status === 200 });
  r = http.get(`${BASE_URL}/api/notifications`, { headers: h, tags: { name: 'notifications' } });
  check(r, { 'notifications ok': (x) => x.status === 200 });
  sleep(1);
}

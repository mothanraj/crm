// Stress: push past expected throughput to find the breaking point.
// k6 run load-tests/stress.js
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, authHeaders } from './config.js';

export const options = {
  scenarios: {
    stress: {
      executor: 'ramping-vus',
      stages: [
        { duration: '2m', target: 250 },
        { duration: '3m', target: 500 },
        { duration: '3m', target: 1000 },
        { duration: '2m', target: 2500 },
        { duration: '3m', target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.05'],
    http_req_duration: ['p(95)<1000'],
  },
};

export default function () {
  const login = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  const token = login.json('access_token');
  if (!check(login, { 'login ok': (r) => r.status === 200 }) || !token) return;
  const h = authHeaders(token);
  const r = http.get(`${BASE_URL}/api/leads?page=1&size=20`, { headers: h, tags: { name: 'leads-list' } });
  check(r, { 'leads ok': (x) => x.status === 200 });
  http.get(`${BASE_URL}/api/dashboard/queue?limit=50`, { headers: h, tags: { name: 'queue' } });
  sleep(0.5);
}

// Sudden traffic spike: jump from 50 to 5,000 VUs quickly, then back down.
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, authHeaders } from './config.js';

export const options = {
  scenarios: {
    spike: {
      executor: 'ramping-vus',
      stages: [
        { duration: '30s', target: 50 },
        { duration: '10s', target: 5000 },
        { duration: '2m', target: 5000 },
        { duration: '10s', target: 50 },
        { duration: '1m', target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.05'],
    http_req_duration: ['p(95)<1500'],
  },
};

export default function () {
  const login = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  const token = login.json('access_token');
  if (!check(login, { 'login ok': (r) => r.status === 200 }) || !token) return;
  const r = http.get(`${BASE_URL}/api/leads?page=1&size=20`,
    { headers: authHeaders(token), tags: { name: 'leads-list' } });
  check(r, { 'leads ok': (x) => x.status === 200 });
  sleep(1);
}

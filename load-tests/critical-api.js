// Critical API endpoints covering the main read journeys.
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, authHeaders, thresholds } from './config.js';

export const options = {
  scenarios: {
    critical: { executor: 'constant-vus', vus: 200, duration: '5m' },
  },
  thresholds,
};

const ENDPOINTS = [
  ['dashboard', '/api/dashboard'],
  ['leads-list', '/api/leads?page=1&size=20'],
  ['employee-summary', '/api/leads/employee-summary'],
  ['queue', '/api/dashboard/queue?limit=50'],
  ['notifications', '/api/notifications'],
  ['masters', '/api/masters'],
];

export default function () {
  const login = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  const token = login.json('access_token');
  if (!token) return;
  const h = authHeaders(token);
  ENDPOINTS.forEach(([name, path]) => {
    const r = http.get(`${BASE_URL}${path}`, { headers: h, tags: { name } });
    check(r, { [`${name} ok`]: (x) => x.status === 200 });
  });
  sleep(1);
}

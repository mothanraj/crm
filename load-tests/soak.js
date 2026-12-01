// Soak: 100 VUs for 1 hour to expose leaks and slowly growing memory.
// Monitor process RSS and DB connection count alongside k6 output.
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, authHeaders, thresholds } from './config.js';

export const options = {
  scenarios: {
    soak: { executor: 'constant-vus', vus: 100, duration: '1h' },
  },
  thresholds,
};

export default function () {
  const login = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  const token = login.json('access_token');
  if (!token) return;
  const h = authHeaders(token);
  http.get(`${BASE_URL}/api/dashboard`, { headers: h, tags: { name: 'dashboard' } });
  http.get(`${BASE_URL}/api/leads?page=1&size=20`, { headers: h, tags: { name: 'leads-list' } });
  http.get(`${BASE_URL}/api/masters`, { headers: h, tags: { name: 'masters' } });
  sleep(2);
}

// Concurrent write testing on a staging copy of the database.
// Writes go to status updates only; EMAIL_ENABLED=false must be set on staging
// so no real emails are sent. Verify afterwards that no duplicate ENQ numbers
// and no lost status-history rows exist.
import { check, sleep } from 'k6';
import http from 'k6/http';
import { BASE_URL, EMAIL, PASSWORD, authHeaders } from './config.js';

export const options = {
  scenarios: {
    writes: { executor: 'constant-vus', vus: 50, duration: '3m' },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<800'],
  },
};

export default function () {
  const login = http.post(`${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  const token = login.json('access_token');
  if (!token) return;
  const h = authHeaders(token);

  const list = http.get(`${BASE_URL}/api/leads?page=1&size=5`,
    { headers: h, tags: { name: 'leads-list' } });
  const leads = list.json('items') || [];
  if (!leads.length) return;
  const lead = leads[Math.floor(Math.random() * leads.length)];
  const masters = http.get(`${BASE_URL}/api/masters`, { headers: h }).json();
  const statuses = masters?.statuses || [];
  if (!statuses.length) return;
  const status = statuses[Math.floor(Math.random() * statuses.length)];

  const r = http.post(`${BASE_URL}/api/leads/${lead.id}/status`,
    JSON.stringify({ new_status_id: status.id, reason: 'load-test status change' }),
    { headers: h, tags: { name: 'status-change' } });
  check(r, { 'status update 200 or 403': (x) => [200, 403].includes(x.status) });
  sleep(1);
}

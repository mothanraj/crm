import axios from 'axios';

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL ?? '/api',
  timeout: 15000,
});

/** Human-readable message from an API error. Never returns the raw `detail`
 *  payload: FastAPI validation errors arrive as an array of objects, and
 *  putting that straight into React state crashes the render. */
export function apiErrorMessage(e: any, fallback: string): string {
  const detail = e?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail.trim();
  if (Array.isArray(detail) && detail.length) {
    return detail.map((x: any) => (typeof x === 'string' ? x : x?.msg || 'Invalid input')).join('; ');
  }
  if (detail && typeof detail === 'object' && typeof detail.msg === 'string' && detail.msg.trim()) return detail.msg.trim();
  if (e?.code === 'ECONNABORTED') return `${fallback} — request timed out, please retry.`;
  if (e?.response?.status) return `${fallback} (HTTP ${e.response.status})`;
  return fallback;
}

api.interceptors.request.use((c) => {
  const t = localStorage.getItem('token');
  if (t) c.headers.Authorization = `Bearer ${t}`;
  return c;
});

function signOut() {
  localStorage.removeItem('token');
  localStorage.removeItem('refresh_token');
  localStorage.removeItem('role');
  if (!location.pathname.startsWith('/login')) {
    location.href = '/login?expired=1';
  }
}

api.interceptors.response.use(
  (r) => r,
  async (e) => {
    const cfg: any = e?.config || {};
    if (e?.response?.status === 401 && !cfg._retried && !cfg.url?.includes('/auth/')) {
      cfg._retried = true;
      const rt = localStorage.getItem('refresh_token');
      if (rt) {
        try {
          const { data } = await api.post('/auth/refresh', { refresh_token: rt });
          localStorage.setItem('token', data.access_token);
          if (data.refresh_token) localStorage.setItem('refresh_token', data.refresh_token);
          cfg.headers = cfg.headers || {};
          cfg.headers.Authorization = `Bearer ${data.access_token}`;
          return api(cfg);
        } catch {
          // fall through to sign out
        }
      }
      signOut();
    }
    return Promise.reject(e);
  },
);

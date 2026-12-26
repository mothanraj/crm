import { api } from '../services/api';

export const PRODUCTS = [
  'Two Post Stack Parking',
  'Four Post Stack Parking',
  'Pit Stack Parking',
  'Puzzle Parking',
  'Pit Puzzle Parking',
  'Tower Parking',
  'Shuttle Parking',
  'Car Elevator',
  'ASRS Parking',
  'Bike Parking',
  'Others',
] as const;

export const SOURCES = [
  'Google Ads',
  'SEO',
  'Direct Call',
  'Facebook/Instagram',
  'India Mart',
  'Referral',
  'WhatsApp',
  'Email Campaign',
  'Email Enquiry',
  'Others',
  'Expo/Stall',
] as const;

const PREFERRED_EMPLOYEES = ['abinaya', 'estarengineers', 'karthick', 'mothanraj', 'ramkumar'];

export const EMAIL_RE = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

export function digitsOnly(raw: string): string {
  let d = (raw || '').replace(/\D/g, '');
  if (d.startsWith('00')) d = d.slice(2);
  if (d.length === 12 && d.startsWith('91') && '6789'.includes(d[2])) d = d.slice(2);
  else if (d.length === 11 && d.startsWith('0') && '6789'.includes(d[1])) d = d.slice(1);
  return d;
}

export function isValidPhone(raw: string): boolean {
  return /^[6-9]\d{9}$/.test(digitsOnly(raw));
}

/** Any whole number ≥ 2 for these; even ≥ 2 for stack / tower products. Blank allowed. */
const ODD_OK_PRODUCTS = new Set([
  'Puzzle Parking',
  'Pit Puzzle Parking',
  'Shuttle Parking',
  'Car Elevator',
  'ASRS Parking',
]);

export function validateCars(raw: string, product: string): string | null {
  const text = (raw || '').trim();
  if (!text) return null;
  if (!/^\d+$/.test(text)) return 'You have entered wrong No. of Cars — numbers only, whole number ≥ 2';
  const n = Number(text);
  if (product === 'Others') {
    // Per-vehicle pricing (₹5,00,000 × vehicles): no min-2/even rules.
    if (!Number.isInteger(n) || n < 1) return 'You have entered wrong No. of Cars — whole number starting at 1';
    return null;
  }
  if (!Number.isInteger(n) || n < 2) return 'You have entered wrong No. of Cars — whole number starting at 2';
  if (!product || ODD_OK_PRODUCTS.has(product)) return null;
  if (n % 2 !== 0) {
    if (product === 'Bike Parking') return 'Bike Parking accepts even number of vehicles only (2 bikes = 1 unit) — odd numbers are not allowed';
    return 'You have entered wrong No. of Cars — even numbers only for Tower / Two Post / Four Post / Pit Stack / Bike Parking';
  }
  return null;
}

/** Local YYYY-MM-DD (not UTC ISO, which can lag IST around midnight). */
export function todayLocalISO(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function sortEmployees(list: Array<{ id: string; name: string }>) {
  const rank = (name: string) => {
    const n = name.trim().toLowerCase().replace(/[\s._-]+/g, '');
    const idx = PREFERRED_EMPLOYEES.findIndex((p) => n === p || n.includes(p) || p.includes(n));
    return idx === -1 ? 1000 : idx;
  };
  return [...list].sort((a, b) => {
    const ra = rank(a.name);
    const rb = rank(b.name);
    if (ra !== rb) return ra - rb;
    return a.name.localeCompare(b.name);
  });
}

/** Loads active non-admin employees from masters + /employees (same source as Create Lead). */
export async function loadActiveEmployees(): Promise<Array<{ id: string; name: string }>> {
  const normalize = (rows: any[]): Array<{ id: string; name: string }> =>
    (rows || [])
      .filter((e: any) => e && e.is_active !== false && String(e.role || 'EMPLOYEE').toUpperCase() !== 'ADMIN')
      .map((e: any) => ({ id: String(e.id), name: String(e.name || '').trim() }))
      .filter((e) => e.id && e.name);

  const settled = await Promise.allSettled([
    api.get('/masters'),
    api.get('/employees'),
  ]);

  let list: Array<{ id: string; name: string }> = [];
  for (const result of settled) {
    if (result.status !== 'fulfilled') continue;
    const data = result.value.data;
    const fromMasters = normalize(data?.employees || []);
    const fromEmployees = normalize(Array.isArray(data) ? data : []);
    const merged = [...fromMasters, ...fromEmployees];
    if (merged.length > list.length) list = merged;
  }
  const byId = new Map(list.map((e) => [e.id, e]));
  return sortEmployees([...byId.values()]);
}

/** Splits the server's " · "-joined validation detail into readable lines. */
export function splitApiErrors(detail: any, fallback: string): string[] {
  if (typeof detail === 'string') {
    return detail.split(/\s*·\s*|\n+/).map((s: string) => s.trim()).filter(Boolean);
  }
  return [fallback];
}

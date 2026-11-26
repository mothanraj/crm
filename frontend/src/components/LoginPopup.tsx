import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../services/api';
import { fmtDMY, Modal } from './ui';

const POP_FLAG = 'crm:login-popup';
const ROW_CAP = 8;

type Bucket = 'overdue' | 'reminders' | 'new';

type PulseRow = {
  id: string;
  enquiry_number: string;
  customer_name: string;
  remarks: string;
  reminder_date?: string | null;
  sla_deadline?: string | null;
  enquiry_date?: string | null;
  assigned_at?: string | null;
};

function greeting(): string {
  const h = Number(new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', hour12: false }).format(new Date()));
  if (h < 12) return 'Good morning';
  if (h < 17) return 'Good afternoon';
  return 'Good evening';
}

const SECTIONS: Array<{ key: Bucket; title: string; hint: string; bar: string; badge: string }> = [
  { key: 'reminders', title: 'Reminders due', hint: 'Due today or earlier', bar: 'border-[#E8890C]', badge: 'bg-[#E8890C] text-white' },
  { key: 'overdue', title: 'Overdue follow-ups', hint: 'Act now', bar: 'border-[#E03131]', badge: 'bg-[#E03131] text-white' },
  { key: 'new', title: 'Newly assigned leads', hint: 'Pending — speak to customer', bar: 'border-[#2F9E44]', badge: 'bg-[#2F9E44] text-white' },
];

/**
 * One-time login popup for employees: reminders due (amber), overdue (red),
 * newly assigned pending (green) — in that order. Silent when empty.
 * Single fast GET /dashboard/login-pulse (no full /leads download).
 */
export function EmployeeLoginPopup() {
  const [open, setOpen] = useState(false);
  const [groups, setGroups] = useState<Record<Bucket, PulseRow[]>>({ overdue: [], reminders: [], new: [] });
  const [totals, setTotals] = useState<Record<Bucket, number>>({ overdue: 0, reminders: 0, new: 0 });
  const [userName, setUserName] = useState('');

  useEffect(() => {
    if (localStorage.getItem('role') !== 'EMPLOYEE') return;
    let armed = false;
    let testMode = false;
    try {
      armed = sessionStorage.getItem(POP_FLAG) === '1';
      testMode = new URLSearchParams(window.location.search).get('popup') === 'test';
    } catch { armed = false; }
    if (!armed && !testMode) return;
    // NOTE: the flag is consumed only AFTER the fetch resolves (see below), so
    // React StrictMode's double-mount in dev cannot swallow this one-shot popup.
    setUserName(localStorage.getItem('user_name') || 'there');
    const ctrl = new AbortController();
    let cancelled = false;
    const consume = () => { try { sessionStorage.removeItem(POP_FLAG); } catch { /* private mode */ } };
    api.get('/dashboard/login-pulse', { params: { limit: ROW_CAP }, signal: ctrl.signal as any })
      .then((r) => {
        if (cancelled) return;
        consume();
        const pick = (b: Bucket): { total: number; rows: PulseRow[] } => ({
          total: Number(r.data?.[b]?.total ?? 0),
          rows: Array.isArray(r.data?.[b]?.rows) ? r.data[b].rows : [],
        });
        const o = pick('overdue');
        const m = pick('reminders');
        const n = pick('new');
        if (o.total + m.total + n.total === 0) return;
        setGroups({ overdue: o.rows, reminders: m.rows, new: n.rows });
        setTotals({ overdue: o.total, reminders: m.total, new: n.total });
        setOpen(true);
      })
      .catch(() => { consume(); /* stay silent on failure — dashboard still loads */ });
    return () => { cancelled = true; ctrl.abort(); };
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open ]);

  return (
    <Modal
      open={open}
      onClose={() => setOpen(false)}
      size="lg"
      title={
        <div className="min-w-0">
          <div className="text-lg sm:text-xl font-bold text-graphite-900 break-words">{greeting()}, {userName}</div>
          <div className="text-sm font-normal text-graphite-500 mt-0.5">
            {new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'short' })} · here's what needs you today
          </div>
        </div>
      }
      footer={
        <div className="flex flex-col sm:flex-row gap-2 w-full">
          <Link to="/leads" onClick={() => setOpen(false)} className="btn-primary flex-1 text-center">View all my leads →</Link>
          <button type="button" onClick={() => setOpen(false)} className="btn-secondary flex-1">Got it</button>
        </div>
      }
    >
      <div className="space-y-4">
          {SECTIONS.map((s) => {
            const rows = groups[s.key] || [];
            if (!rows.length) return null;
            return (
              <section key={s.key} aria-label={s.title}>
                <div className="flex items-center gap-2">
                  <span className={`inline-flex items-center justify-center min-w-[1.75rem] h-7 px-2 rounded-full text-sm font-bold tabular-nums ${s.badge}`}>{totals[s.key]}</span>
                  <h3 className="text-sm font-bold uppercase tracking-wide text-graphite-700">{s.title}</h3>
                  <span className="text-xs text-graphite-400">· {s.hint}</span>
                </div>
                <ul className={`mt-2 space-y-2 border-l-4 ${s.bar} pl-2`}>
                  {rows.slice(0, ROW_CAP).map((l: PulseRow) => (
                    <li key={`${s.key}-${l.id}`} className="rounded-lg border border-graphite-200 bg-white px-3 py-2 shadow-sm">
                      <div className="flex items-center justify-between gap-2">
                        <Link to={`/leads/${l.id}`} onClick={() => setOpen(false)} className="font-semibold text-brand-700 hover:underline text-sm break-words min-w-0">
                          {l.enquiry_number}
                        </Link>
                        {s.key === 'reminders' && l.reminder_date && (
                          <span className="text-[11px] font-semibold tabular-nums text-graphite-600 bg-graphite-100 rounded px-1.5 py-0.5 shrink-0">
                            {fmtDMY(l.reminder_date)}
                          </span>
                        )}
                      </div>
                      <div className="text-sm font-medium text-graphite-900 break-words mt-0.5">{l.customer_name || '—'}</div>
                      {(l.remarks || '').trim() && (
                        <div className="text-xs text-graphite-500 break-words mt-0.5 [display:-webkit-box] [-webkit-line-clamp:2] [-webkit-box-orient:vertical] overflow-hidden">
                          {(l.remarks || '').trim()}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
                {totals[s.key] > ROW_CAP && (
                  <Link to="/leads" onClick={() => setOpen(false)} className="inline-block mt-1.5 text-xs font-semibold text-brand-700 hover:underline">
                    +{totals[s.key] - ROW_CAP} more → View all my leads
                  </Link>
                )}
              </section>
            );
          })}
      </div>
    </Modal>
  );
}

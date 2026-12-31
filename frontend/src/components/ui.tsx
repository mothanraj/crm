import React, { useEffect, useRef } from 'react';
import { useDragScroll } from '../hooks/useDragScroll';

/** Plain number for money table cells; the ₹ symbol belongs in the column header. */
export function moneyCell(n: unknown): string {
  if (n == null || n === '') return '—';
  const value = Math.round(Number(n));
  if (Number.isNaN(value)) return '—';
  return value.toLocaleString('en-IN', { maximumFractionDigits: 0, minimumFractionDigits: 0 });
}

/** Money column header label, e.g. "Lead Value (₹)". */
export const moneyHeader = (label: string) => `${label} (₹)`;

/** Chart label: share of the chart total, e.g. 55%. Sub-1% keeps one decimal. */
export function chartPercent(value: unknown, total: number): string {
  const v = Number(value) || 0;
  if (!(total > 0)) return '0%';
  const p = (v / total) * 100;
  if (p > 0 && p < 1) return `${p.toFixed(1)}%`;
  return `${Math.round(p)}%`;
}

/** Shorten a category axis tick so dense/rotated labels stay readable. */
export function shortTick(value: unknown, max = 14): string {
  const s = String(value ?? '');
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/** Readable label colour for a coloured slice/bar (light fills need dark text). */
export function contrastText(hex: string): string {
  const m = String(hex || '').replace('#', '');
  if (!/^[0-9a-fA-F]{6}$/.test(m)) return '#fff';
  const r = parseInt(m.slice(0, 2), 16);
  const g = parseInt(m.slice(2, 4), 16);
  const b = parseInt(m.slice(4, 6), 16);
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance > 0.6 ? '#1C1E1A' : '#fff';
}

/* Progress colours used on dashboards, reports, charts, and badges. */
export const PROGRESS_HEX: Record<string, string> = {
  'In Followup': '#E8890C',
  Meeting: '#38BDF8',
  'Site Visit': '#0D9488',
  'Quotation sent': '#FACC15',
  Converted: '#16A34A',
  'Not Interested': '#DC2626',
  'Not Interested/Spam': '#DC2626',
};

export const PROGRESS_TILE_BG: Record<string, string> = {
  'In Followup': 'bg-[#E8890C]',
  Meeting: 'bg-[#38BDF8]',
  'Site Visit': 'bg-[#0D9488]',
  'Quotation sent': 'bg-[#FACC15]',
  Converted: 'bg-[#16A34A]',
  'Not Interested': 'bg-[#DC2626]',
};

export const PROGRESS_TILE_TEXT: Record<string, string> = {
  'In Followup': 'text-white',
  Meeting: 'text-white',
  'Site Visit': 'text-white',
  'Quotation sent': 'text-slate-900',
  Converted: 'text-white',
  'Not Interested': 'text-white',
};

/* Category — soft mid tones (not pale), distinct from progress. */
export const CATEGORY_HEX: Record<string, string> = {
  'A+ (Immediate)': '#D946EF',
  'A (3-6 months)': '#EC4899',
  'B (6-9 months)': '#6366F1',
  'C (Planning Stage)': '#64748B',
};

export const CATEGORY_TILE_BG: Record<string, string> = {
  'A+ (Immediate)': 'bg-[#D946EF]',
  'A (3-6 months)': 'bg-[#EC4899]',
  'B (6-9 months)': 'bg-[#6366F1]',
  'C (Planning Stage)': 'bg-[#64748B]',
};

export const CATEGORY_TILE_TEXT: Record<string, string> = {
  'A+ (Immediate)': 'text-white',
  'A (3-6 months)': 'text-white',
  'B (6-9 months)': 'text-white',
  'C (Planning Stage)': 'text-white',
};

export function categoryTileBg(label: string): string {
  if (label.startsWith('A+')) return CATEGORY_TILE_BG['A+ (Immediate)'];
  if (label.startsWith('A ')) return CATEGORY_TILE_BG['A (3-6 months)'];
  if (label.startsWith('B ')) return CATEGORY_TILE_BG['B (6-9 months)'];
  if (label.startsWith('C ')) return CATEGORY_TILE_BG['C (Planning Stage)'];
  return CATEGORY_TILE_BG[label] || 'bg-[#64748B]';
}

export function categoryTileText(label: string): string {
  if (label.startsWith('A+')) return CATEGORY_TILE_TEXT['A+ (Immediate)'];
  if (label.startsWith('A ')) return CATEGORY_TILE_TEXT['A (3-6 months)'];
  if (label.startsWith('B ')) return CATEGORY_TILE_TEXT['B (6-9 months)'];
  if (label.startsWith('C ')) return CATEGORY_TILE_TEXT['C (Planning Stage)'];
  return CATEGORY_TILE_TEXT[label] || 'text-white';
}

/* ---------- status / sla color maps (single source of truth for badges) ---------- */
const STATUS_STYLES: Record<string, string> = {
  'New Lead': 'bg-sky-100 text-sky-800 ring-sky-200',
  'Assigned': 'bg-blue-100 text-blue-800 ring-blue-200',
  'In Followup': 'bg-orange-100 text-orange-800 ring-orange-200',
  'Meeting': 'bg-sky-100 text-sky-800 ring-sky-200',
  'A - Prospect': 'bg-violet-100 text-violet-800 ring-violet-200',
  'A+ - Immediate': 'bg-fuchsia-100 text-fuchsia-800 ring-fuchsia-200',
  'RNR / Not reachable': 'bg-orange-100 text-orange-800 ring-orange-200',
  'Not Interested': 'bg-red-100 text-red-800 ring-red-200',
  'Not Interested/Spam': 'bg-red-100 text-red-800 ring-red-200',
  'Site Visit': 'bg-teal-100 text-teal-800 ring-teal-200',
  'Quotation sent': 'bg-yellow-100 text-yellow-800 ring-yellow-200',
  Converted: 'bg-green-100 text-green-800 ring-green-200',
  Duplicate: 'bg-graphite-100 text-graphite-500 ring-graphite-200',
  Investor: 'bg-teal-100 text-teal-800 ring-teal-200',
  'Channel Partner': 'bg-indigo-100 text-indigo-800 ring-indigo-200',
  'Approval Client': 'bg-cyan-100 text-cyan-800 ring-cyan-200',
};

const SLA_STYLES: Record<string, string> = {
  PENDING: 'bg-[#1971C2]/10 text-[#155E9E] ring-[#1971C2]/30',
  COMPLETED: 'bg-[#2F9E44]/10 text-[#237A35] ring-[#2F9E44]/30',
  OVERDUE: 'bg-[#E03131]/10 text-[#B32727] ring-[#E03131]/30',
};

/** Display an ISO YYYY-MM-DD date as DD-MM-YY. Display-only; revolves around raw slice(0,10) values. */
export function fmtDMY(v: any) {
  const s = String(v || '').slice(0, 10);
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return s || '—';
  return `${m[3]}-${m[2]}-${m[1].slice(2)}`;
}

export function StatusBadge({ value }: { value: string }) {
  const cls = STATUS_STYLES[value] ?? 'bg-graphite-100 text-graphite-600 ring-graphite-200';
  return <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ring-1 ${cls}`}>{value || '—'}</span>;
}

export function SlaBadge({ value }: { value: string }) {
  const cls = SLA_STYLES[value] ?? 'bg-graphite-100 text-graphite-600 ring-graphite-200';
  const dot = value === 'OVERDUE' ? 'bg-[#E03131]' : value === 'COMPLETED' ? 'bg-[#2F9E44]' : 'bg-[#1971C2]';
  const label = value === 'OVERDUE' ? 'Overdue' : value === 'COMPLETED' ? 'Completed' : value === 'PENDING' ? 'Pending' : (value || '—');
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium ring-1 ${cls}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}

export function Card({ title, action, children, className = '' }: { title?: string; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={`card p-4 sm:p-5 min-w-0 overflow-hidden ${className}`}>
      {(title || action) && (
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4 shrink-0">
          {title && <h2 className="text-[13px] sm:text-sm font-semibold uppercase tracking-wide text-graphite-500 break-words min-w-0">{title}</h2>}
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: React.ReactNode }) {
  return (
    <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center sm:justify-between gap-3 mb-4 sm:mb-6">
      <div className="min-w-0">
        <h1 className="text-lg sm:text-2xl font-bold text-graphite-900 break-words leading-snug">{title}</h1>
        {subtitle && <p className="text-[13px] sm:text-sm text-graphite-500 mt-1 break-words">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-col sm:flex-row sm:flex-wrap gap-2 w-full sm:w-auto">{actions}</div>}
    </div>
  );
}

export function Spinner() {
  return (
    <div className="flex items-center justify-center p-12" role="status" aria-label="Loading">
      <div className="w-8 h-8 border-[3px] border-graphite-200 border-t-brand-600 rounded-full animate-spin" />
    </div>
  );
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="text-center py-12 px-4">
      <div className="mx-auto w-12 h-12 rounded-full bg-graphite-100 flex items-center justify-center text-graphite-400 text-xl">∅</div>
      <p className="mt-3 font-medium text-graphite-700">{title}</p>
      {hint && <p className="text-sm text-graphite-500 mt-1">{hint}</p>}
    </div>
  );
}

export function KpiCard({ label, value, sub, tone = 'slate', icon, className = '', tall = false, tileBg = '', tileText = 'text-white' }: { label: string; value: React.ReactNode; sub?: string; tone?: 'slate' | 'red' | 'green' | 'amber' | 'blue'; icon?: string; className?: string; tall?: boolean; tileBg?: string; tileText?: string }) {
  const tones: Record<string, string> = {
    slate: 'bg-graphite-100 text-graphite-500', red: 'bg-red-100 text-[#E03131]',
    green: 'bg-brand-50 text-brand-700', amber: 'bg-amber-100 text-[#E8890C]',
    blue: 'bg-brand-400 text-signalink',
  };
  // Dashboard-style solid colour tile: white text on a filled background,
  // icon in a translucent badge.
  const colored = !!tileBg;
  const iconCls = colored ? 'bg-white/15 text-white' : tones[tone];
  // Tall summary variant: fixed-height header block at the top, value + sub
  // centred horizontally at the bottom under a divider.
  if (tall) {
    return (
      <div className={`card flex h-full w-full min-w-0 flex-col justify-between gap-4 p-5 ${colored ? `${tileBg} ${tileText} border-transparent shadow-sm` : 'border-2 border-brand-100 bg-brand-50/50'} ${className}`}>
        <div className="flex min-h-[6.5rem] flex-col space-y-3">
          {icon && <div className={`flex h-12 w-12 items-center justify-center rounded-xl text-2xl ${iconCls}`}>{icon}</div>}
          <div className={`min-w-0 break-words text-sm font-bold uppercase leading-6 tracking-wider ${colored ? `${tileText} opacity-95` : 'text-graphite-600'}`}>{label}</div>
        </div>
        <div className={`border-t pt-4 text-center ${colored ? 'border-white/25' : 'border-brand-200/70'}`}>
          <div className={`min-w-0 break-words text-3xl font-extrabold tabular-nums leading-tight ${colored ? tileText : 'text-graphite-900'}`}>{value}</div>
          {sub && <div className={`mt-1 min-w-0 break-words text-sm leading-snug ${colored ? `${tileText} opacity-80` : 'text-graphite-500'}`}>{sub}</div>}
        </div>
      </div>
    );
  }
  return (
    <div className={`card flex h-full w-full min-w-0 flex-col p-4 ${colored ? `${tileBg} ${tileText} border-transparent shadow-sm` : ''} ${className}`}>
      {/* Fixed-height title row so values line up across every tile in a row. */}
      <div className="flex h-12 min-w-0 items-center gap-3">
        {icon && <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-lg ${iconCls}`}>{icon}</div>}
        <div className={`min-w-0 break-words text-xs uppercase leading-5 tracking-wider ${colored ? `${tileText} font-bold opacity-95` : 'font-medium text-graphite-500'}`}>{label}</div>
      </div>
      <div className={`mt-3 text-center min-w-0 break-words tabular-nums leading-snug ${colored ? `${tileText} text-2xl sm:text-3xl font-extrabold` : 'text-xl font-bold text-graphite-900'}`}>{value}</div>
      {sub && <div className={`mt-1 text-center min-w-0 break-words text-xs leading-snug ${colored ? `${tileText} opacity-80` : 'text-graphite-400'}`}>{sub}</div>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Mobile-safe dialog. One implementation for every popup in the app.   */
/* ------------------------------------------------------------------ */

const MODAL_WIDTHS: Record<string, string> = {
  sm: 'max-w-sm', md: 'max-w-md', lg: 'max-w-lg', xl: 'max-w-4xl', full: 'max-w-[calc(100vw-1.5rem)]',
};

export function Modal({
  open,
  onClose,
  title,
  header,
  children,
  footer,
  size = 'md',
  busy = false,
  closeOnBackdrop = true,
  hideClose = false,
  bodyClassName = '',
}: {
  open: boolean;
  onClose: () => void;
  title?: React.ReactNode;
  /** Replaces the default title bar entirely (for dialogs with custom controls). */
  header?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  busy?: boolean;
  closeOnBackdrop?: boolean;
  hideClose?: boolean;
  bodyClassName?: string;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const restoreRef = useRef<HTMLElement | null>(null);
  // Callers pass inline arrows; keep them in refs so typing in a form field
  // does not re-run this effect (which would steal focus back to the panel).
  const onCloseRef = useRef(onClose);
  const busyRef = useRef(busy);
  useEffect(() => { onCloseRef.current = onClose; busyRef.current = busy; }, [onClose, busy]);

  useEffect(() => {
    if (!open) return;
    restoreRef.current = document.activeElement as HTMLElement | null;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busyRef.current) {
        e.preventDefault();
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab') return;
      const panel = panelRef.current;
      if (!panel) return;
      const focusables = Array.from(
        panel.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
      ).filter((el) => el.offsetParent !== null);
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    const raf = requestAnimationFrame(() => panelRef.current?.focus());
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener('keydown', onKey);
      restoreRef.current?.focus?.();
    };
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[100] bg-black/45 flex overflow-y-auto overscroll-contain p-3 sm:p-6 safe-bottom"
      onMouseDown={(e) => {
        if (closeOnBackdrop && !busy && e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === 'string' ? title : 'Dialog'}
        className={`m-auto w-full ${MODAL_WIDTHS[size] || MODAL_WIDTHS.md} max-h-[calc(100vh-1.5rem)] supports-[height:100dvh]:max-h-[calc(100dvh-1.5rem)] flex flex-col rounded-xl ${header ? 'bg-[#cfcfcf]' : 'bg-white'} shadow-xl outline-none`}
      >
        {header || (title && (
          <div className="flex items-start justify-between gap-3 px-4 sm:px-5 py-3 border-b border-graphite-200 shrink-0">
            <div className="min-w-0 break-words font-semibold text-graphite-900">{title}</div>
            {!hideClose && (
              <button
                type="button"
                onClick={onClose}
                disabled={busy}
                aria-label="Close dialog"
                className="tap-target -mr-2 -mt-1 rounded-lg text-graphite-500 hover:bg-graphite-100 disabled:opacity-40"
              >
                <span className="text-2xl leading-none" aria-hidden="true">×</span>
              </button>
            )}
          </div>
        ))}
        <div className={`flex-1 min-h-0 overflow-y-auto overscroll-contain px-4 sm:px-5 py-4 ${bodyClassName}`}>
          {children}
        </div>
        {footer && (
          <div className="shrink-0 sticky bottom-0 bg-white border-t border-graphite-200 px-4 sm:px-5 py-3 flex flex-wrap gap-2 justify-end">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Wide tables: one scroll container, touch hint, consistent edge bleed. */
/* ------------------------------------------------------------------ */

export function TableScroll({
  children,
  minWidthClass = '',
  hint = true,
  bleed = true,
  className = '',
}: {
  children: React.ReactNode;
  /** A literal Tailwind class, e.g. "min-w-[900px]", so the JIT can see it. */
  minWidthClass?: string;
  hint?: boolean | string;
  bleed?: boolean;
  className?: string;
}) {
  // Every table gets real mouse drag-to-scroll, not just a decorative cursor.
  const drag = useDragScroll<HTMLDivElement>();
  return (
    <div className={`min-w-0 ${className}`}>
      {hint !== false && <div className="table-scroll-hint">{typeof hint === 'string' ? hint : '⇔ Swipe sideways to see all columns'}</div>}
      <div
        ref={drag.ref}
        className={`scroll-thin drag-scroll overflow-x-auto ${bleed ? '-mx-4 px-4 sm:mx-0 sm:px-0' : ''} ${drag.dragging ? 'is-dragging' : ''}`}
      >
        <div className={`w-full ${minWidthClass}`}>{children}</div>
      </div>
    </div>
  );
}

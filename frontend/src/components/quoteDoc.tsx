import { useLayoutEffect, useRef } from 'react';

/** Shared Word-like quotation-sheet helpers (lead quotation form + standalone template). */

export function inrIndian(n: number) {
  const v = Math.round(Math.abs(n || 0));
  const s = String(v);
  if (s.length <= 3) return (n < 0 ? '-' : '') + s;
  const last3 = s.slice(-3);
  let rest = s.slice(0, -3);
  const parts: string[] = [];
  while (rest.length) {
    parts.unshift(rest.slice(-2));
    rest = rest.slice(0, -2);
  }
  return `${n < 0 ? '-' : ''}${parts.join(',')},${last3}`;
}

export function arrowStep(value: string, key: string, step = 1, min = 0) {
  if (key !== 'ArrowUp' && key !== 'ArrowDown') return null;
  const raw = String(value ?? '').replace(/,/g, '').trim();
  if (!raw) return String(min);
  const current = Number(raw);
  const base = Number.isFinite(current) ? current : min;
  const next = Math.max(min, base + (key === 'ArrowUp' ? step : -step));
  const rounded = Math.round(next * 100) / 100;
  return Number.isInteger(rounded) ? String(rounded) : String(rounded);
}

function quoteDocField({
  multiline,
  className,
  readOnly,
  onKeyDown,
  onChange,
  ...rest
}: {
  multiline?: boolean;
  className?: string;
  readOnly?: boolean;
  onKeyDown?: (e: any) => void;
  onChange?: (e: any) => void;
  [key: string]: any;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const value = rest.value;
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = '0px';
    el.style.height = `${el.scrollHeight}px`;
  }, [value, multiline]);
  const base = readOnly
    ? 'bg-transparent border-0 border-b border-transparent px-0.5 py-0.5 w-full min-w-0 text-[15px] leading-snug cursor-default'
    : 'bg-transparent border-0 border-b border-dashed border-sky-400/80 outline-none focus:border-brand-600 focus:bg-amber-50/40 px-0.5 py-0.5 w-full min-w-0 text-[15px] leading-snug';
  const handleKeyDown = (e: any) => {
    onKeyDown?.(e);
    if (e.defaultPrevented || multiline || readOnly) return;
    const numeric = rest.inputMode === 'numeric' || rest.type === 'number';
    if (!numeric) return;
    const step = Number(rest.step) > 0 ? Number(rest.step) : 1;
    const min = rest.min === undefined || rest.min === '' ? 0 : Number(rest.min);
    const next = arrowStep(String(rest.value ?? ''), e.key, step, Number.isFinite(min) ? min : 0);
    if (next == null) return;
    e.preventDefault();
    onChange?.({ target: { value: next } });
  };
  if (multiline) {
    return (
      <textarea
        {...rest}
        ref={box}
        readOnly={readOnly}
        rows={2}
        onChange={onChange}
        onKeyDown={handleKeyDown}
        className={`${base} whitespace-pre-wrap resize-none overflow-hidden ${className || ''}`}
      />
    );
  }
  return <input {...rest} readOnly={readOnly} onChange={onChange} onKeyDown={handleKeyDown} className={`${base} ${className || ''}`} />;
}

export function QuoteField(props: any) {
  return quoteDocField(props);
}

/** First non-empty line of a multi-line To field; the '—' placeholder counts as empty. */
export function firstToLine(text?: string | null): string {
  for (const line of String(text ?? '').split(/\r?\n/)) {
    const t = line.trim();
    if (t && t !== '—') return t;
  }
  return '';
}

/** Download name from the server's Content-Disposition (REF - To name), if present. */
export function filenameFromDisposition(res: any): string | null {
  const cd = String(res?.headers?.['content-disposition'] || '');
  const star = cd.match(/filename\*=(?:UTF-8'')?([^;]+)/i);
  if (star) {
    try { return decodeURIComponent(star[1].trim().replace(/^"|"$/, '')) || null; } catch { /* fall through */ }
  }
  const plain = cd.match(/filename="([^"]+)"/i) || cd.match(/filename=([^;]+)/i);
  return plain ? plain[1].trim().replace(/^"|"$/, '') || null : null;
}

export function quotationPdfFilename(number: string, customerName?: string, companyName?: string) {
  const num = (number || 'quotation').trim();
  const raw = [customerName, companyName].map((v) => (v || '').trim()).find((v) => v && v !== '—') || '';
  const name = raw
    .replace(/[\\/:*?"<>|\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[. ]+$/, '')
    .slice(0, 80)
    .replace(/[. ]+$/, '');
  return name ? `${num} - ${name}.pdf` : `${num}.pdf`;
}

import { useEffect, useState } from 'react';
import { api, apiErrorMessage } from '../services/api';
import { QuoteField, filenameFromDisposition, firstToLine, inrIndian, quotationPdfFilename } from '../components/quoteDoc';
import { Spinner } from '../components/ui';

/**
 * Standalone blank quotation template (employee left-menu page).
 * Not linked to any lead. Like the lead quotation form, Save reserves the
 * REF: EEPL{DDMM}Q{seq}R{rev} (no CP, seq starts at Q0, global series).
 * The latest saved template is restored from the server; localStorage only
 * caches the page (including unsaved edits) on this browser.
 */

const DEFAULT_INTRODUCTION =
  'E STAR Engineers Private Limited is a high-end Automated Multilevel Car/Auto/Bike Parking System, Design & Manufacturing Company in Association with International Tycoons from Japan, Germany & Korea, also a Group Company of MECHCI since 1995.';
const DEFAULT_PAYMENT =
  '1. 60% Advance along with P.O\n2. 30% Advance for Structural Erection & Procurement\n3. 10% on successful Testing & Commissioning';
const DEFAULT_DELIVERY =
  '1. 2 - 3 Months from the date of receipt of Advance payment along with PO or on-site readiness condition.';
const DEFAULT_POST_WARRANTY =
  '1. After the warranty period AMC is applicable.\n2. 3 - 4% of the Total cost per unit/year will be approximately charged for AMC.';
const DEFAULT_GENERAL_TERMS =
  '1. GST and Other Taxes as extra applicable.\n2. This offer is valid for 15 days only.\n3. One-year Warranty and Maintenance on the installed system.';
// Safety cap only (mirrors the backend schema limit) — Duplicate keeps adding
// Option 4, 5, 6… until this many tables exist.
const MAX_OPTIONS = 10;

type ExtraLine = { description: string; unit_cost: string; units: string };
type TemplateOption = {
  heading: string;
  product_description: string;
  unit_cost: string;
  units: string;
  extra_lines: ExtraLine[];
  gst_enabled: boolean;
};
type TemplateForm = {
  quotation_number: string;
  quotation_date: string;
  to_name: string;
  to_address: string;
  subject: string;
  introduction: string;
  general_terms: string;
  payment_terms: string;
  delivery_period: string;
  post_warranty: string;
  options: TemplateOption[];
};

const blankOption = (heading: string): TemplateOption => ({
  heading,
  product_description: '',
  unit_cost: '',
  units: '',
  extra_lines: [],
  gst_enabled: true,
});

const blankForm = (): TemplateForm => ({
  quotation_number: '',
  quotation_date: new Date().toISOString().slice(0, 10),
  to_name: '',
  to_address: '',
  subject: '',
  introduction: DEFAULT_INTRODUCTION,
  general_terms: DEFAULT_GENERAL_TERMS,
  payment_terms: DEFAULT_PAYMENT,
  delivery_period: DEFAULT_DELIVERY,
  post_warranty: DEFAULT_POST_WARRANTY,
  options: [blankOption('Option 1')],
});

function storageKey() {
  return `crm:quotation-template:${localStorage.getItem('user_id') || 'employee'}`;
}

function sanitizeOption(raw: any, index: number): TemplateOption {
  const blank = blankOption(`Option ${index + 1}`);
  if (!raw || typeof raw !== 'object') return blank;
  return {
    heading: typeof raw.heading === 'string' && raw.heading ? raw.heading : blank.heading,
    product_description: typeof raw.product_description === 'string' ? raw.product_description : '',
    unit_cost: raw.unit_cost != null ? String(raw.unit_cost) : '',
    units: raw.units != null ? String(raw.units) : '',
    extra_lines: Array.isArray(raw.extra_lines)
      ? raw.extra_lines.map((line: any) => ({
          description: typeof line?.description === 'string' ? line.description : '',
          unit_cost: line?.unit_cost != null ? String(line.unit_cost) : '',
          units: line?.units != null ? String(line.units) : '1',
        }))
      : [],
    gst_enabled: raw.gst_enabled !== false,
  };
}

function toTemplateForm(d: any): TemplateForm {
  const blank = blankForm();
  if (!d || typeof d !== 'object') return blank;
  const options = Array.isArray(d.options) && d.options.length
    ? d.options.slice(0, MAX_OPTIONS).map((o: any, i: number) => sanitizeOption(o, i))
    : blank.options;
  return {
    quotation_number: typeof d.quotation_number === 'string' ? d.quotation_number : '',
    quotation_date: typeof d.quotation_date === 'string' && d.quotation_date ? d.quotation_date.slice(0, 10) : blank.quotation_date,
    to_name: typeof d.to_name === 'string' ? d.to_name : '',
    to_address: typeof d.to_address === 'string' ? d.to_address : '',
    subject: typeof d.subject === 'string' ? d.subject : '',
    introduction: typeof d.introduction === 'string' ? d.introduction : DEFAULT_INTRODUCTION,
    general_terms: typeof d.general_terms === 'string' && d.general_terms.trim() ? d.general_terms : DEFAULT_GENERAL_TERMS,
    payment_terms: typeof d.payment_terms === 'string' ? d.payment_terms : DEFAULT_PAYMENT,
    delivery_period: typeof d.delivery_period === 'string' ? d.delivery_period : DEFAULT_DELIVERY,
    post_warranty: typeof d.post_warranty === 'string' ? d.post_warranty : DEFAULT_POST_WARRANTY,
    options,
  };
}

type CachedTemplate = { form: TemplateForm; templateId: string | null; revision: string };

function loadCached(): CachedTemplate {
  try {
    const raw = localStorage.getItem(storageKey());
    if (!raw) return { form: blankForm(), templateId: null, revision: 'R0' };
    const d = JSON.parse(raw);
    if (!d || typeof d !== 'object') return { form: blankForm(), templateId: null, revision: 'R0' };
    return {
      form: toTemplateForm(d),
      templateId: typeof d.template_id === 'string' && d.template_id ? d.template_id : null,
      revision: typeof d.revision === 'string' && d.revision ? d.revision : 'R0',
    };
  } catch {
    return { form: blankForm(), templateId: null, revision: 'R0' };
  }
}

const rowAmount = (cost: string, qty: string) => {
  const c = Number(cost) || 0;
  let q = Number(qty);
  if (!Number.isFinite(q) || q <= 0) q = c ? 1 : 0;
  return Math.round(c * q);
};

function optionTotals(opt: TemplateOption) {
  const excl = rowAmount(opt.unit_cost, opt.units)
    + opt.extra_lines.reduce((sum, line) => sum + rowAmount(line.unit_cost, line.units), 0);
  const gst = opt.gst_enabled ? Math.round(excl * 0.18) : 0;
  return { excl, gst, grand: excl + gst };
}


function QuoteFooter() {
  return (
    <div className="mt-auto pt-6">
      <img
        src="/quote-footer-banner.jpg"
        alt="E STAR address"
        className="w-full object-contain"
        onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
      />
    </div>
  );
}

function QuotePage({ children }: { children: any }) {
  return (
    <section
      className="quote-sheet mx-auto bg-white shadow-lg w-full min-w-0 max-w-[210mm] flex flex-col min-h-0 sm:min-h-[297mm] px-3 sm:px-[14mm] pt-[10mm] pb-[8mm] text-base sm:text-[15px] text-slate-800 relative"
      style={{ fontFamily: '"Times New Roman", Times, Georgia, serif' }}
    >
      {children}
    </section>
  );
}

export function QuotationTemplate() {
  const [cached] = useState<CachedTemplate>(loadCached);
  const [form, setForm] = useState<TemplateForm>(cached.form);
  const [templateId, setTemplateId] = useState<string | null>(cached.templateId);
  const [revision, setRevision] = useState(cached.revision);
  const [issued, setIssued] = useState(Boolean(cached.templateId));
  const [nextSeq, setNextSeq] = useState<number | null>(null);
  const [stateFailed, setStateFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(true);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [ok, setOk] = useState('');

  // Restore the latest server-saved template (any device). A cached draft of
  // the same template with unsaved edits wins over the server copy.
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api.get('/quotation-template/state')
      .then((r) => {
        if (cancelled) return;
        setStateFailed(false);
        if (typeof r.data?.next_seq === 'number') setNextSeq(r.data.next_seq);
        const srv = r.data?.template;
        if (!srv) return;
        const srvForm = toTemplateForm(srv);
        if (cached.templateId === srv.template_id && JSON.stringify(cached.form) !== JSON.stringify(srvForm)) {
          setTemplateId(srv.template_id);
          setRevision(srv.revision || 'R0');
          setIssued(true);
          setDirty(true);
          // REF is server-assigned — adopt it even when local edits win.
          setForm((cur) => ({ ...cur, quotation_number: srv.quotation_number || cur.quotation_number }));
        } else {
          setForm(srvForm);
          setTemplateId(srv.template_id);
          setRevision(srv.revision || 'R0');
          setIssued(true);
          setDirty(false);
          setEditing(false);
        }
      })
      .catch((e: any) => {
        if (cancelled) return;
        // Keep the browser-cached copy, but say so — a silent failure is why
        // the REF preview used to stick at "…".
        setStateFailed(true);
        const status = e?.response?.status;
        const detail = typeof e?.response?.data?.detail === 'string' ? e.response.data.detail.trim() : '';
        const detailPart = detail && detail !== 'Internal server error' ? `: ${detail}` : '';
        setErr(`Could not load the saved template / REF preview from the server${status ? ` (HTTP ${status})` : ''}${detailPart}. Showing this browser's copy — Save may fail until the server is reachable and up to date.`);
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Cache every edit in this browser (identity + fields) so a refresh keeps
  // unsaved work; the server record only changes on Save.
  useEffect(() => {
    if (loading) return;
    try {
      localStorage.setItem(storageKey(), JSON.stringify({ ...form, template_id: templateId, revision }));
    } catch { /* storage unavailable — server save still works */ }
  }, [form, templateId, revision, loading]);

  const set = (patch: Partial<TemplateForm>) => {
    if (!editing) return;
    setForm((cur) => ({ ...cur, ...patch }));
    setDirty(true);
  };

  const updateOption = (index: number, patch: Partial<TemplateOption>) => {
    if (!editing) return;
    setForm((cur) => ({
      ...cur,
      options: cur.options.map((opt, i) => (i === index ? { ...opt, ...patch } : opt)),
    }));
    setDirty(true);
  };

  const renumberHeadings = (options: TemplateOption[]) => options.map((opt, i) => (
    /^Option \d+$/.test(opt.heading.trim()) ? { ...opt, heading: `Option ${i + 1}` } : opt
  ));

  const duplicateOption = (index: number) => {
    if (!editing || form.options.length >= MAX_OPTIONS) return;
    setForm((cur) => {
      if (cur.options.length >= MAX_OPTIONS) return cur;
      const copy: TemplateOption = JSON.parse(JSON.stringify(cur.options[index]));
      copy.heading = `Option ${cur.options.length + 1}`;
      const options = [...cur.options];
      options.splice(index + 1, 0, copy);
      return { ...cur, options: renumberHeadings(options) };
    });
    setDirty(true);
    setErr(''); setOk('');
  };

  const removeOption = (index: number) => {
    if (!editing || form.options.length <= 1) return;
    setForm((cur) => ({
      ...cur,
      options: renumberHeadings(cur.options.filter((_, i) => i !== index)),
    }));
    setDirty(true);
  };

  const applySaved = (data: any) => {
    const savedForm = toTemplateForm(data);
    setForm(savedForm);
    setTemplateId(data.template_id || null);
    setRevision(data.revision || 'R0');
    setIssued(true);
    setDirty(false);
    setEditing(false);
    setStateFailed(false);
    if (typeof data.seq === 'number') setNextSeq(data.seq + 1);
    return data.template_id as string;
  };

  const save = async (): Promise<any | null> => {
    setBusy(true); setErr(''); setOk('');
    try {
      const { data } = await api.put('/quotation-template', { ...payload(), template_id: templateId });
      applySaved(data);
      setOk(`Saved ${data.quotation_number} (${data.revision}). Edit and save again for the next revision.`);
      return data;
    } catch (e: any) {
      setErr(apiErrorMessage(e, 'Save failed — please try again.'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const clearTemplate = () => {
    if (!window.confirm('Start a new blank template? The saved copy stays in the admin Quotation Report, but this page will start fresh (next Q number on Save).')) return;
    try { localStorage.removeItem(storageKey()); } catch { /* ignore */ }
    setForm(blankForm());
    setTemplateId(null);
    setRevision('R0');
    setIssued(false);
    setEditing(true);
    setDirty(false);
    setErr(''); setOk('Blank template — fill the details, Preview, Save, then Download PDF.');
    api.get('/quotation-template/state')
      .then((r) => { setStateFailed(false); if (typeof r.data?.next_seq === 'number') setNextSeq(r.data.next_seq); })
      .catch(() => { setStateFailed(true); /* preview number refresh is best-effort; hint shows the failure */ });
  };

  const payload = () => ({
    quotation_date: form.quotation_date || undefined,
    to_name: form.to_name.trim(),
    to_address: form.to_address.trim(),
    subject: form.subject.trim(),
    introduction: form.introduction,
    general_terms: form.general_terms.trim(),
    payment_terms: form.payment_terms.trim(),
    delivery_period: form.delivery_period.trim(),
    post_warranty: form.post_warranty.trim(),
    options: form.options.map((opt) => ({
      heading: opt.heading.trim(),
      product_description: opt.product_description.trim(),
      unit_cost: Number(opt.unit_cost) || 0,
      units: Number(opt.units) || 0,
      extra_lines: opt.extra_lines
        .filter((line) => (line.description || '').trim() || Number(line.unit_cost))
        .map((line) => ({
          description: (line.description || '').trim(),
          unit_cost: Number(line.unit_cost) || 0,
          units: Number(line.units) > 0 ? Number(line.units) : 1,
        })),
      gst_enabled: opt.gst_enabled,
    })),
  });

  const downloadPdf = async () => {
    setBusy(true); setErr(''); setOk('');
    try {
      // Mirror the lead form: first/changed Save reserves QnRn, then download that revision.
      let id = templateId;
      let refNumber = form.quotation_number.trim();
      if (!issued || dirty) {
        const saved = await save();
        if (!saved) return;
        id = saved.template_id;
        refNumber = saved.quotation_number || refNumber;
      }
      const res = await api.get(`/quotation-template/${id}/pdf`, { responseType: 'blob' });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = url;
      a.download = filenameFromDisposition(res)
        || quotationPdfFilename(refNumber || 'quotation-template', firstToLine(form.to_name));
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      setOk(`Downloaded ${refNumber || 'PDF'}. Edit and save again for the next revision.`);
    } catch (e: any) {
      setErr(apiErrorMessage(e, 'PDF download failed — please try again.'));
    } finally {
      setBusy(false);
    }
  };

  const dateDisp = (() => {
    try {
      const [y, m, d] = (form.quotation_date || '').split('-');
      if (y && m && d) return `${d}-${m}-${y}`;
    } catch { /* ignore */ }
    return form.quotation_date;
  })();

  const refShown = (() => {
    if (issued && form.quotation_number) return form.quotation_number;
    if (nextSeq == null) return '';
    const parts = (form.quotation_date || '').split('-');
    const ddmm = parts.length === 3 ? `${parts[2].padStart(2, '0')}${parts[1].padStart(2, '0')}` : '0101';
    return `EEPL${ddmm}Q${nextSeq}R0`;
  })();

  const optionCount = form.options.length;
  // Two tables per page: page 1 = Options 1+2, page 2 = Options 3+4, page 3 =
  // Options 5+6, … then a final payment/signature page. 1–2 options stay at
  // 2 pages (see blocks below).
  const totalPages = optionCount <= 2 ? 2 : Math.ceil(optionCount / 2) + 1;

  const headerBlock = (
    <>
        <div className="relative mb-5 pt-4">
          <div className="flex justify-center">
            <div className="relative inline-block">
              <div className="absolute -top-4 left-0 right-0 flex text-[10px] text-slate-700 pointer-events-none">
                <span className="w-[38%] text-center tracking-wide">GURUKRIBA</span>
                <span className="flex-1 text-center">Sree Laal SidthBabaji</span>
              </div>
              <img src="/quote-letterhead-logo.jpg" alt="E STAR Engineers" className="h-14 object-contain" onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }} />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 mb-6">
          <div className="flex items-baseline gap-2 min-w-0 break-words">
            <span className="font-bold shrink-0">REF:</span>
            <span className="font-semibold tracking-wide">{refShown || (loading ? '…' : '—')}</span>
            {!issued && refShown ? (
              <span className="text-xs text-graphite-500 font-sans ml-1">(preview — count after Save)</span>
            ) : null}
            {!issued && !refShown && !loading && stateFailed ? (
              <span className="text-xs text-red-600 font-sans ml-1">(REF preview unavailable — server state could not be loaded)</span>
            ) : null}
          </div>
          <div className="flex flex-wrap items-baseline gap-2 min-w-0 sm:ml-auto">
            <span className="font-bold">Date:</span>
            <QuoteField readOnly={!editing}
              type="date"
              value={form.quotation_date}
              onChange={(e: any) => set({ quotation_date: e.target.value })}
              className="!w-auto max-w-full font-sans text-base sm:text-sm"
            />
            <span className="text-graphite-500 text-sm font-sans">({dateDisp})</span>
          </div>
        </div>

        <div className="mb-1 font-bold">To</div>
        <QuoteField readOnly={!editing}
          multiline
          value={form.to_name}
          onChange={(e: any) => set({ to_name: e.target.value })}
          placeholder="Company / Customer name"
          className="font-bold mb-1"
        />
        <QuoteField readOnly={!editing}
          multiline
          value={form.to_address}
          onChange={(e: any) => set({ to_address: e.target.value })}
          placeholder="Address"
          className="text-[14px] mb-5 font-bold"
        />

        <p className="mb-4 font-bold">Dear Sir,</p>

        <div className="flex items-baseline gap-2 mb-4">
          <span className="font-bold shrink-0">Sub: -</span>
          <QuoteField readOnly={!editing}
            value={form.subject}
            onChange={(e: any) => set({ subject: e.target.value })}
            placeholder="Offer for Parking System"
            className="font-bold"
          />
        </div>

        <QuoteField readOnly={!editing}
          multiline
          value={form.introduction}
          onChange={(e: any) => set({ introduction: e.target.value })}
          placeholder="Paragraph after the subject"
          className="mb-6 text-justify leading-relaxed"
        />
    </>
  );

  const renderOption = (opt: TemplateOption, optIndex: number) => {
          const totals = optionTotals(opt);
          return (
            <div key={optIndex} className={optIndex === 1 ? 'pt-4' : 'pt-2'}>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <QuoteField readOnly={!editing}
                  value={opt.heading}
                  onChange={(e: any) => updateOption(optIndex, { heading: e.target.value })}
                  className="font-bold !text-[15px] !w-auto min-w-[180px]"
                />
                {editing && (
                  <div className="flex items-center gap-1.5 font-sans">
                    {form.options.length < MAX_OPTIONS && (
                      <button type="button" className="min-h-[44px] px-3 text-xs font-semibold rounded border border-[#1e3a5f] text-[#1e3a5f] hover:bg-[#1e3a5f] hover:text-white" title={`Duplicate this table as the next option`} onClick={() => duplicateOption(optIndex)}>Duplicate table</button>
                    )}
                    {form.options.length > 1 && (
                      <button type="button" className="min-h-[44px] px-3 text-xs font-semibold rounded border border-red-300 text-red-600 hover:bg-red-50" title="Remove this option" aria-label={`Remove ${opt.heading || `option ${optIndex + 1}`}`} onClick={() => removeOption(optIndex)}>Remove option</button>
                    )}
                  </div>
                )}
              </div>
              <div className="table-scroll-hint font-sans">⇔ Swipe sideways to see all columns</div>
              {editing && (
                <label className="mb-2 flex min-h-[44px] cursor-pointer items-center justify-end gap-2 font-sans text-sm font-semibold text-slate-700">
                  <input
                    type="checkbox"
                    className="h-5 w-5 accent-[#1e3a5f]"
                    checked={opt.gst_enabled}
                    onChange={(e: any) => updateOption(optIndex, { gst_enabled: e.target.checked })}
                  />
                  Include GST @ 18%
                  <span className="text-xs font-normal text-slate-500">{opt.gst_enabled ? '(GST added to Grand Total)' : '(Grand Total = Total, no GST)'}</span>
                </label>
              )}
              <div className="scroll-thin overflow-x-auto overscroll-x-contain -mx-3 px-3">
                <table className="w-full min-w-[520px] border-collapse text-base sm:text-[13px] mb-6" style={{ fontFamily: 'Helvetica, Arial, sans-serif' }}>
                  <thead>
                    <tr className="bg-[#1e3a5f] text-white">
                      <th className="border border-slate-400 px-2 py-2 w-14">S. No</th>
                      <th className="border border-slate-400 px-2 py-2 text-left">Description</th>
                      <th className="border border-slate-400 px-2 py-2 w-[22%]">Unit Cost (INR)</th>
                      <th className="border border-slate-400 px-2 py-2 w-[14%]">No of Units</th>
                      <th className="border border-slate-400 px-2 py-2 w-[18%]">Total Cost (INR)</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="border border-slate-400 px-2 py-2 text-center align-middle">1</td>
                      <td className="border border-slate-400 px-2 py-2 align-top">
                        <QuoteField readOnly={!editing}
                          multiline
                          value={opt.product_description}
                          onChange={(e: any) => updateOption(optIndex, { product_description: e.target.value })}
                          placeholder="Design, Manufacture, Supply and Erection of Parking System"
                          className="!border-b-slate-300 min-h-[44px] text-base sm:text-[13px]"
                        />
                      </td>
                      <td className="border border-slate-400 px-2 py-2 text-center align-middle">
                        <QuoteField readOnly={!editing}
                          inputMode="numeric"
                          value={opt.unit_cost}
                          onChange={(e: any) => updateOption(optIndex, { unit_cost: e.target.value.replace(/[^\d]/g, '') })}
                          className="text-center tabular-nums"
                        />
                      </td>
                      <td className="border border-slate-400 px-2 py-2 text-center align-middle">
                        <QuoteField readOnly={!editing}
                          inputMode="numeric"
                          value={opt.units}
                          onChange={(e: any) => updateOption(optIndex, { units: e.target.value.replace(/[^\d.]/g, '') })}
                          className="text-center tabular-nums"
                        />
                      </td>
                      <td className="border border-slate-400 px-2 py-2 text-center align-middle tabular-nums font-medium">
                        {inrIndian(rowAmount(opt.unit_cost, opt.units))}
                      </td>
                    </tr>
                    {opt.extra_lines.map((line, index) => (
                      <tr key={index}>
                        <td className="border border-slate-400 px-2 py-2 text-center align-middle">
                          <div className="flex items-center justify-center gap-1">
                            <span>{index + 2}</span>
                            {editing && (
                              <button
                                type="button"
                                className="min-h-[44px] min-w-[44px] text-slate-400 hover:text-red-600 leading-none"
                                title="Remove row"
                                onClick={() => updateOption(optIndex, { extra_lines: opt.extra_lines.filter((_, i) => i !== index) })}
                              >
                                ×
                              </button>
                            )}
                          </div>
                        </td>
                        <td className="border border-slate-400 px-2 py-2 align-top">
                          <QuoteField readOnly={!editing}
                            value={line.description}
                            onChange={(e: any) => updateOption(optIndex, { extra_lines: opt.extra_lines.map((row, i) => i === index ? { ...row, description: e.target.value } : row) })}
                            placeholder="Transport"
                            className="text-base sm:text-[13px]"
                          />
                        </td>
                        <td className="border border-slate-400 px-2 py-2 text-center align-middle">
                          <QuoteField readOnly={!editing}
                            inputMode="numeric"
                            value={line.unit_cost}
                            onChange={(e: any) => updateOption(optIndex, { extra_lines: opt.extra_lines.map((row, i) => i === index ? { ...row, unit_cost: e.target.value.replace(/[^\d]/g, '') } : row) })}
                            className="text-center tabular-nums"
                          />
                        </td>
                        <td className="border border-slate-400 px-2 py-2 text-center align-middle">
                          <QuoteField readOnly={!editing}
                            inputMode="numeric"
                            value={line.units}
                            onChange={(e: any) => updateOption(optIndex, { extra_lines: opt.extra_lines.map((row, i) => i === index ? { ...row, units: e.target.value.replace(/[^\d.]/g, '') } : row) })}
                            className="text-center tabular-nums"
                          />
                        </td>
                        <td className="border border-slate-400 px-2 py-2 text-center align-middle tabular-nums font-medium">
                          {inrIndian(rowAmount(line.unit_cost, line.units))}
                        </td>
                      </tr>
                    ))}
                    {editing && (
                      <tr>
                        <td className="border border-slate-400 px-2 py-1" colSpan={5}>
                          <button
                            type="button"
                            className="font-bold text-[#1e3a5f] px-3 py-2 min-h-[44px] leading-none text-lg"
                            title="Add a row"
                            onClick={() => updateOption(optIndex, { extra_lines: [...opt.extra_lines, { description: '', unit_cost: '', units: '1' }] })}
                          >
                            +
                          </button>
                        </td>
                      </tr>
                    )}
                    <tr>
                      <td className="border border-slate-400 px-2 py-2" />
                      <td className="border border-slate-400 px-2 py-2 font-bold">Total</td>
                      <td className="border border-slate-400 px-2 py-2" colSpan={2} />
                      <td className="border border-slate-400 px-2 py-2 text-center tabular-nums font-bold">{inrIndian(totals.excl)}</td>
                    </tr>
                    {opt.gst_enabled && (
                      <tr>
                        <td className="border border-slate-400 px-2 py-2" />
                        <td className="border border-slate-400 px-2 py-2">GST 18%</td>
                        <td className="border border-slate-400 px-2 py-2" colSpan={2} />
                        <td className="border border-slate-400 px-2 py-2 text-center tabular-nums">{inrIndian(totals.gst)}</td>
                      </tr>
                    )}
                    <tr className="bg-slate-100 font-bold">
                      <td className="border border-slate-400 px-2 py-2" />
                      <td className="border border-slate-400 px-2 py-2">GRAND TOTAL (INR)</td>
                      <td className="border border-slate-400 px-2 py-2" colSpan={2} />
                      <td className="border border-slate-400 px-2 py-2 text-center tabular-nums">{inrIndian(totals.grand)}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          );
  };


  const miniLetterhead = (
    <div className="relative mb-5 pt-4">
      <div className="flex justify-center">
        <div className="relative inline-block">
          <div className="absolute -top-4 left-0 right-0 flex text-[10px] text-slate-700 pointer-events-none">
            <span className="w-[38%] text-center tracking-wide">GURUKRIBA</span>
            <span className="flex-1 text-center">Sree Laal SidthBabaji</span>
          </div>
          <img src="/quote-letterhead-logo.jpg" alt="E STAR Engineers" className="h-14 object-contain" onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }} />
        </div>
      </div>
    </div>
  );

  const termLineClass = '!text-[13.5px] !leading-relaxed whitespace-pre-wrap';

  const termsScope = (
    <div className="space-y-5 text-base sm:text-[13.5px] leading-relaxed">
          <div>
            <div className="font-bold mb-2">General Terms &amp; Conditions:</div>
            <QuoteField readOnly={!editing}
              multiline
              value={form.general_terms}
              onChange={(e: any) => set({ general_terms: e.target.value })}
              className={termLineClass}
            />
          </div>
          <div>
            <div className="font-bold mb-2">Customer Scope:</div>
            <ol className="list-decimal pl-5 space-y-1 leading-relaxed">
              <li>Approval from the Competent Authority. Site Clearance if required.</li>
              <li>Civil Foundations, Civil Works and Cladding are Additional</li>
              <li>3 Phase Power Supply. Stabilized Power &amp; dedicated Earth for installation and operation to be provided by the Client.</li>
              <li>The Client must provide an appropriate storage area at the site.</li>
            </ol>
          </div>
    </div>
  );

  const paymentBlock = (
    <div className="space-y-5 text-base sm:text-[13.5px] leading-relaxed">
              <div>
                <div className="font-bold mb-2">Payment Terms:</div>
                <QuoteField readOnly={!editing}
                  multiline
                  value={form.payment_terms}
                  onChange={(e: any) => set({ payment_terms: e.target.value })}
                  className={termLineClass}
                />
              </div>
              <div>
                <div className="font-bold mb-2">Delivery Period:</div>
                <QuoteField readOnly={!editing}
                  multiline
                  value={form.delivery_period}
                  onChange={(e: any) => set({ delivery_period: e.target.value })}
                  className={termLineClass}
                />
              </div>
              <div>
                <div className="font-bold mb-2">Post Warranty:</div>
                <QuoteField readOnly={!editing}
                  multiline
                  value={form.post_warranty}
                  onChange={(e: any) => set({ post_warranty: e.target.value })}
                  className={termLineClass}
                />
              </div>
    </div>
  );

  const signatureBlock = (
    <div className="space-y-5 text-base sm:text-[13.5px] leading-relaxed">
              <div className="pt-4">
                <p className="mb-1">Regards,</p>
                <p className="mb-3">For, <b>ESTAR ENGINEERS PRIVATE LIMITED</b></p>
                <img
                  src="/quote-signature.jpg"
                  alt="Signature"
                  className="h-16 w-auto object-contain mb-1"
                  onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                />
                <p className="font-bold">JAYARAMAN K</p>
                <p className="font-bold">Director</p>
              </div>
              <div className="pt-4">
                <div className="font-bold mb-2">BANKING DETAILS:</div>
                <p>Account Name: E STAR ENGINEERS PRIVATE LIMITED</p>
                <p>Account Number: 8428210000009812</p>
                <p>Bank Name: DBS Bank</p>
                <p>Branch Name: Chennai</p>
                <p>Any RTGS/NEFT to our IFSC code: DBSS0IN0428</p>
              </div>
    </div>
  );

  const addOptionButton = editing && form.options.length < MAX_OPTIONS ? (
    <button
      type="button"
      className="mb-6 min-h-[44px] px-4 text-sm font-semibold rounded border border-dashed border-[#1e3a5f] text-[#1e3a5f] hover:bg-[#1e3a5f] hover:text-white"
      onClick={() => duplicateOption(form.options.length - 1)}
    >
      + Add Option {form.options.length + 1} (duplicate table)
    </button>
  ) : null;

  // Pages beyond page 1: options paired two-per-page (3+4, 5+6, …). The Add
  // button sits below the last table (just before the terms on that page).
  const extraOptionPages: any[] = [];
  if (optionCount >= 3) {
    for (let start = 2; start < form.options.length; start += 2) {
      const pair = form.options.slice(start, start + 2);
      const pageNo = start / 2 + 1;
      const containsLast = start + pair.length === form.options.length;
      extraOptionPages.push(
        <div key={`opt-page-${pageNo}`}>
          <div className="mx-auto w-full max-w-[210mm] mb-2 text-xs font-sans text-graphite-500">Page {pageNo} of {totalPages}</div>
          <QuotePage>
            {miniLetterhead}
            {pair.map((opt, j) => renderOption(opt, start + j))}
            {containsLast && addOptionButton}
            {containsLast && termsScope}
            <QuoteFooter />
          </QuotePage>
        </div>
      );
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h1 className="text-xl font-bold text-graphite-800">Quotation Template</h1>
          <p className="text-sm text-graphite-500">
            Blank template — not linked to any lead. Fill the details, duplicate the table for Option 2, Option 3, Option 4…,
            Preview, Save (assigns REF {refShown || 'EEPL…Q0R0'}), then Download PDF.
            {issued ? ` · ${revision}` : ''}
            {dirty ? ' · unsaved changes' : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {!editing ? (
            <button type="button" className="min-h-[44px] px-4 text-sm bg-amber-400 hover:bg-amber-300 text-[#1e3a5f] font-semibold rounded" disabled={busy} onClick={() => { setEditing(true); setErr(''); setOk(''); }}>Edit</button>
          ) : (
            <button type="button" className="min-h-[44px] px-4 text-sm bg-white border border-graphite-300 hover:bg-graphite-100 rounded font-semibold" disabled={busy} onClick={() => { setEditing(false); setErr(''); setOk(''); }}>Preview</button>
          )}
          <button type="button" className="min-h-[44px] px-4 text-sm bg-[#1e3a5f] hover:bg-[#2b4a73] text-white font-semibold rounded" disabled={busy || loading} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</button>
          <button type="button" className="min-h-[44px] px-4 text-sm bg-emerald-600 hover:bg-emerald-500 text-white font-semibold rounded" disabled={busy || loading} onClick={() => void downloadPdf()}>{busy ? 'Working…' : 'Download PDF'}</button>
          <button type="button" className="min-h-[44px] px-4 text-sm bg-white border border-red-300 text-red-600 hover:bg-red-50 rounded font-semibold" disabled={busy} onClick={clearTemplate}>New Blank</button>
        </div>
      </div>

      <div className="px-3 py-2 bg-[#1e4a7a] text-[11px] text-white/90 rounded">
        {editing
          ? 'Edit mode — dashed underlines are editable. Use “Duplicate” under a table to add Option 2, Option 3, Option 4… (up to 10), each with its own rates and totals. First Save assigns the REF (starting Q0); edit and save again for the next revision (R1, R2…).'
          : 'Preview mode — this is how the PDF will look. Click Edit to revise, Save for the next revision, or Download PDF for this revision.'}
      </div>

      {(busy || loading) && <div className="flex justify-center py-4"><Spinner /></div>}

      {err && <div className="mx-auto w-full max-w-[210mm] text-sm text-red-700 bg-red-50 border border-red-200 rounded px-3 py-2 font-sans">{err}</div>}
      {ok && <div className="mx-auto w-full max-w-[210mm] text-sm text-emerald-800 bg-emerald-50 border border-emerald-200 rounded px-3 py-2 font-sans">{ok}</div>}

      <div className="space-y-6">
        <div>
          <div className="mx-auto w-full max-w-[210mm] mb-2 text-xs font-sans text-graphite-500">Page 1 of {totalPages}</div>
          <QuotePage>
            {headerBlock}
            {form.options.slice(0, 2).map((opt, i) => renderOption(opt, i))}
            {optionCount <= 2 && addOptionButton}
            {optionCount === 1 && termsScope}
            <QuoteFooter />
          </QuotePage>
        </div>

        {optionCount === 1 && (
          <div>
            <div className="mx-auto w-full max-w-[210mm] mb-2 text-xs font-sans text-graphite-500">Page 2 of {totalPages}</div>
            <QuotePage>
              {miniLetterhead}
              {paymentBlock}
              {signatureBlock}
              <QuoteFooter />
            </QuotePage>
          </div>
        )}

        {optionCount === 2 && (
          <div>
            <div className="mx-auto w-full max-w-[210mm] mb-2 text-xs font-sans text-graphite-500">Page 2 of {totalPages}</div>
            <QuotePage>
              {miniLetterhead}
              <div className="space-y-5">
                {termsScope}
                {paymentBlock}
                {signatureBlock}
              </div>
              <QuoteFooter />
            </QuotePage>
          </div>
        )}

        {extraOptionPages}

        {optionCount >= 3 && (
          <div>
            <div className="mx-auto w-full max-w-[210mm] mb-2 text-xs font-sans text-graphite-500">Page {totalPages} of {totalPages}</div>
            <QuotePage>
              {miniLetterhead}
              {paymentBlock}
              {signatureBlock}
              <QuoteFooter />
            </QuotePage>
          </div>
        )}
      </div>

      <p className="mx-auto w-full max-w-[210mm] text-[11px] text-slate-400 font-sans">
        {editing
          ? 'Dashed underlines = editable. First Save assigns the REF (Q0, R0); edit and save again for R1, R2… Download PDF anytime.'
          : 'Preview mode. Click Edit to revise for the next revision, or Download PDF for this revision.'}
      </p>
    </div>
  );
}

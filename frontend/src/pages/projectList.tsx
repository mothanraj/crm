import { FormEvent, ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, apiErrorMessage } from '../services/api';
import { EmptyState, KpiCard, fmtDMY, Modal, PageHeader, Spinner, moneyCell } from '../components/ui';
import {
  PRODUCTS, isValidPhone, splitApiErrors, todayLocalISO, validateCars,
} from '../components/leadFormShared';
import { DistrictSelect, StateSelect } from '../components/stateDistrictSelect';
import Select from 'react-select';

const SIZE = 20;
const ACCEPT = 'image/*,audio/*,.pdf,.xlsx';

/** Progress and AMC are separate concepts: progress is only
 *  OnGoing/Completed; AMC (Under/Not) applies once Completed. */
type ProjectStatus = 'ONGOING' | 'COMPLETED';
type AmcStatus = 'UNDER_AMC' | 'NOT_UNDER_AMC';

const PROJECT_STATUSES: ProjectStatus[] = ['ONGOING', 'COMPLETED'];
const AMC_STATUSES: AmcStatus[] = ['UNDER_AMC', 'NOT_UNDER_AMC'];

const PROJECT_STATUS_LABELS: Record<ProjectStatus, string> = {
  ONGOING: 'OnGoing',
  COMPLETED: 'Completed',
};

const PROJECT_STATUS_SHORT: Record<ProjectStatus, string> = {
  ONGOING: 'OnGoing',
  COMPLETED: 'Completed',
};

const AMC_STATUS_LABELS: Record<AmcStatus, string> = {
  UNDER_AMC: 'Under AMC',
  NOT_UNDER_AMC: 'Not under AMC',
};

/** Coerce an unknown project_status to a known value (fallback ONGOING).
 *  Legacy AMC values carried in project_status count as Completed. */
function asStatus(v: unknown): ProjectStatus {
  if (v === 'UNDER_AMC' || v === 'NOT_UNDER_AMC') return 'COMPLETED';
  return PROJECT_STATUSES.includes(v as ProjectStatus) ? (v as ProjectStatus) : 'ONGOING';
}

/** ISO date exactly one year after `fromISO` (29 Feb -> 28 Feb). */
function plusOneYearISO(fromISO: string = todayLocalISO()): string {
  const [y, m, d] = fromISO.split('-').map(Number);
  const day = m === 2 && d === 29 ? 28 : d;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${y + 1}-${pad(m)}-${pad(day)}`;
}

/** Effective AMC for a project: only Completed projects carry AMC, and an
 *  Under AMC term past its end date reads as Not under AMC. */
function asAmc(p: any): AmcStatus {
  if (asStatus(p?.project_status) !== 'COMPLETED') return 'NOT_UNDER_AMC';
  const raw = String(p?.amc_status || '').toUpperCase();
  const legacy = String(p?.project_status || '').toUpperCase();
  const stored: AmcStatus = raw === 'UNDER_AMC' || raw === 'NOT_UNDER_AMC'
    ? raw
    : legacy === 'UNDER_AMC' || legacy === 'NOT_UNDER_AMC' ? legacy : 'NOT_UNDER_AMC';
  if (stored === 'UNDER_AMC' && p?.amc_end_date
    && String(p.amc_end_date).slice(0, 10) < todayLocalISO()) {
    return 'NOT_UNDER_AMC';
  }
  return stored;
}

type AmcDraft = { status: AmcStatus; endDate: string };

function amcDraftOf(p: any): AmcDraft {
  const status = asAmc(p);
  const end = String(p?.amc_end_date || '').slice(0, 10);
  return {
    status,
    endDate: status === 'UNDER_AMC'
      ? (end && end >= todayLocalISO() ? end : plusOneYearISO())
      : '',
  };
}

// Project configuration builder options.
const MATRIX_PRESETS = ['2x2', '3x3', '4x4', '5x5', '6x6', '7x7', '8x8'];
const GROUND_OPTIONS = ['Ground', 'Basement'];
const MAX_CONFIG_MAX = 12;

/** Combine the builder's selections into a configuration string, e.g.
 *  "3x3 Ground -5" or "3x3 Ground +6". The Max value is a single signed
 *  number (negative or positive); a null Max omits it. Every part is
 *  optional: blank fields are simply left out of the string. */
function buildConfigurationString(
  matrix: string, ground: string, max: number | null,
): string {
  const parts: string[] = [];
  if (matrix) parts.push(matrix);
  if (ground) parts.push(ground);
  if (max !== null) parts.push(max < 0 ? `${max}` : `+${max}`);
  return parts.join(' ');
}

/** Parse a blank-able Max field into a single signed number, or null when
 *  empty/invalid. A leading "-" makes it negative; no sign (or "+") is positive. */
function parseMaxField(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed || trimmed === '-' || trimmed === '+') return null;
  const negative = trimmed.startsWith('-');
  const digits = trimmed.replace(/\D/g, '');
  if (!digits) return null;
  const n = Number(digits);
  if (!Number.isSafeInteger(n) || n < 1 || n > MAX_CONFIG_MAX) return null;
  return negative ? -n : n;
}

type AddProjectForm = {
  enquiry_number: string;
  enquiry_date: string;
  customer_name: string;
  company_name: string;
  contact_number: string;
  address: string;
  state: string;
  district: string;
  number_of_cars: string;
  product_name: string;
  quotation_value: string;
  project_status: ProjectStatus;
  contact_person: string;
  configurations: string[];
};

const emptyAddForm = (): AddProjectForm => ({
  enquiry_number: '',
  enquiry_date: todayLocalISO(),
  customer_name: '',
  company_name: '',
  contact_number: '',
  address: '',
  state: '',
  district: '',
  number_of_cars: '',
  product_name: '',
  quotation_value: '',
  project_status: 'ONGOING',
  contact_person: '',
  configurations: [],
});

type LocationDraft = { address: string; state: string; district: string };

const locationDraftOf = (p: any): LocationDraft => ({
  address: p?.address || '',
  state: p?.state || '',
  district: p?.district || '',
});

/** Card header line: the picked address, falling back to legacy city/location. */
const projectAddress = (p: any): string =>
  (p.address || '').trim() || p.location || p.city || '';

/** "District, State" line; legacy city/location for projects not yet picked. */
const projectLocationLabel = (p: any): string =>
  [p.district, p.state].filter(Boolean).join(', ') || p.city || p.location || '';

function fmtSize(bytes: any): string {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** Fetches a project file through the authenticated axios client (an
 *  <img>/<audio> tag alone cannot send the Bearer token) and exposes it as a
 *  blob URL for inline preview. Shared by file previews and card covers. */
function useProjectFileUrl(leadId: string, fileId: string | null) {
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    setUrl('');
    setError('');
    if (!leadId || !fileId) return;
    const ctrl = new AbortController();
    let objectUrl = '';
    api.get(`/projects/${leadId}/files/${fileId}/content`, { responseType: 'blob', signal: ctrl.signal })
      .then((r) => {
        objectUrl = URL.createObjectURL(r.data);
        if (!ctrl.signal.aborted) setUrl(objectUrl);
      })
      .catch((e: any) => {
        if (e?.code !== 'ERR_CANCELED') setError(apiErrorMessage(e, 'Could not load this file.'));
      });
    return () => {
      ctrl.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [leadId, fileId]);
  return { url, error };
}

function StatusPill({ status, className = '' }: { status: ProjectStatus; className?: string }) {
  const style = status === 'COMPLETED'
    ? 'bg-green-100 text-green-800 ring-green-200'
    : 'bg-amber-100 text-amber-800 ring-amber-200';
  const dot = status === 'COMPLETED' ? 'bg-green-600' : 'bg-amber-500';
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold shadow-sm ring-1 ${style} ${className}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {PROJECT_STATUS_SHORT[status]}
    </span>
  );
}

function AmcPill({ status, className = '' }: { status: AmcStatus; className?: string }) {
  const style = status === 'UNDER_AMC'
    ? 'bg-cyan-100 text-cyan-800 ring-cyan-200'
    : 'bg-red-100 text-red-800 ring-red-200';
  const dot = status === 'UNDER_AMC' ? 'bg-cyan-600' : 'bg-red-500';
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold shadow-sm ring-1 ${style} ${className}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {AMC_STATUS_LABELS[status]}
    </span>
  );
}

/** Configuration builder controls: matrix (preset or custom), Ground/Basement,
 *  and an optional signed Max (a single negative or positive number).
 *  Every field is optional — only what is filled in ends up in the string.
 *  Clicking Add hands the combined configuration string to onAdd. */
function ConfigurationBuilder({ onAdd, disabled }: { onAdd: (cfg: string) => void; disabled?: boolean }) {
  const [matrix, setMatrix] = useState<string>('');
  const [customMatrix, setCustomMatrix] = useState('');
  const [ground, setGround] = useState('');
  const [max, setMax] = useState('');

  const matrixValue = matrix === 'Custom' ? customMatrix.trim() : matrix;

  const configString = buildConfigurationString(matrixValue, ground, parseMaxField(max));
  const canAdd = configString !== '';

  const onAddClick = () => {
    if (!canAdd || disabled) return;
    onAdd(configString);
    setMatrix('');
    setCustomMatrix('');
    setGround('');
    setMax('');
  };

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-2 items-center">
        <select
          className="input !py-1 w-full"
          value={matrix}
          aria-label="Matrix"
          onChange={(e) => setMatrix(e.target.value)}
        >
          <option value="">Matrix</option>
          {MATRIX_PRESETS.map((m) => <option key={m} value={m}>{m}</option>)}
          <option value="Custom">Custom…</option>
        </select>
        {matrix === 'Custom' ? (
          <input
            className="input !py-1 w-full"
            placeholder="e.g. 3x4"
            aria-label="Custom matrix"
            value={customMatrix}
            onChange={(e) => setCustomMatrix(e.target.value)}
          />
        ) : (
          <div className="min-h-[32px]" />
        )}
      </div>

      <div className="grid grid-cols-2 gap-2 items-center">
        <select
          className="input !py-1 w-full"
          value={ground}
          aria-label="Ground or Basement"
          onChange={(e) => setGround(e.target.value)}
        >
          <option value="">Ground / Basement</option>
          {GROUND_OPTIONS.map((g) => <option key={g} value={g}>{g}</option>)}
        </select>
        <label className="flex items-center gap-2 min-w-0">
          <span className="shrink-0 text-xs text-graphite-600">Max</span>
          <input
            className="input !py-1 w-full"
            type="text"
            inputMode="numeric"
            placeholder="Max"
            aria-label="Maximum number"
            value={max}
            onChange={(e) => {
              const raw = e.target.value.trim();
              const negative = raw.startsWith('-');
              const digits = raw.replace(/\D/g, '');
              if (!digits) {
                setMax(negative ? '-' : '');
              } else {
                const n = Math.min(MAX_CONFIG_MAX, Number(digits));
                setMax(negative ? `-${n}` : `${n}`);
              }
            }}
          />
        </label>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          className="btn-primary !py-1.5"
          disabled={!canAdd || disabled}
          onClick={onAddClick}
        >
          Add
        </button>
        {configString && (
          <span className="min-w-0 truncate text-xs text-graphite-500" title={configString}>{configString}</span>
        )}
      </div>
    </div>
  );
}

/** Configuration section for a project card: admins get the builder plus a
 *  remove (×) per saved config; everyone sees the saved configs. Deleting a
 *  saved config asks for confirmation first. */
function ProjectConfigurationBlock({ project, isAdmin, onAddConfig, onRemoveConfig }: {
  project: any;
  isAdmin: boolean;
  onAddConfig: (config: string) => void;
  onRemoveConfig: (config: string) => void;
}) {
  const configs: string[] = project.configurations || [];
  const [pendingRemove, setPendingRemove] = useState<string | null>(null);
  return (
    <>
      <div className="mt-4 rounded-xl border-2 border-indigo-200 bg-indigo-50/60 p-4">
        <div className="text-sm font-extrabold uppercase tracking-wider text-indigo-800 mb-3">
          ⚙️ Configuration
        </div>
        {isAdmin && <ConfigurationBuilder onAdd={onAddConfig} />}
        {configs.length > 0 ? (
          <ul className="mt-3 space-y-2">
            {configs.map((c) => (
              <li key={c} className="flex items-center justify-between gap-2 rounded-lg border border-indigo-100 bg-white px-3 py-2 text-[15px] font-medium text-indigo-950">
                <span className="break-words">{c}</span>
                {isAdmin && (
                  <button
                    type="button"
                    className="shrink-0 btn-danger !px-2 !py-1 text-xs"
                    aria-label={`Remove configuration ${c}`}
                    onClick={() => setPendingRemove(c)}
                  >
                    ×
                  </button>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-graphite-500">No configuration yet</p>
        )}
      </div>
      <Modal
        open={pendingRemove !== null}
        onClose={() => setPendingRemove(null)}
        title="Delete configuration?"
        size="sm"
      >
        <p className="text-sm text-graphite-700">
          Delete <span className="font-semibold break-words text-graphite-900">{pendingRemove}</span>?
          This cannot be undone.
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={() => setPendingRemove(null)}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-danger"
            onClick={() => {
              const cfg = pendingRemove;
              setPendingRemove(null);
              if (cfg) onRemoveConfig(cfg);
            }}
          >
            Delete
          </button>
        </div>
      </Modal>
    </>
  );
}

/** Card header: always the branded gradient with a circle showing the company
 *  logo (admin-uploadable) or customer initials. Uploaded project photos are
 *  never used as the card cover; they remain in the View files dialog. */
function ProjectCover({ project, isAdmin, onLogoChanged }: {
  project: any;
  isAdmin: boolean;
  onLogoChanged: () => void;
}) {
  const { url: logoUrl } = useProjectFileUrl(project.id, project.logo?.id || null);
  const [logoBusy, setLogoBusy] = useState(false);
  const [logoError, setLogoError] = useState('');
  const [logoPreviewOpen, setLogoPreviewOpen] = useState(false);
  const logoInputRef = useRef<HTMLInputElement | null>(null);
  const status = asStatus(project.project_status);
  const initials = String(project.customer_name || project.company_name || '?')
    .trim().split(/\s+/).map((w: string) => w[0]).slice(0, 2).join('').toUpperCase() || '?';

  const onPickLogo = async (picked: FileList | null) => {
    const file = picked?.[0];
    if (!file || !isAdmin) return;
    setLogoBusy(true);
    setLogoError('');
    try {
      const fd = new FormData();
      fd.append('file', file);
      await api.post(`/projects/${project.id}/logo`, fd, {
        headers: { 'Content-Type': 'multipart/form-data' }, timeout: 600000,
      });
      onLogoChanged();
    } catch (e: any) {
      setLogoError(apiErrorMessage(e, 'Could not upload company logo.'));
    } finally {
      setLogoBusy(false);
      if (logoInputRef.current) logoInputRef.current.value = '';
    }
  };

  const removeLogo = async () => {
    setLogoBusy(true);
    setLogoError('');
    try {
      await api.delete(`/projects/${project.id}/logo`);
      onLogoChanged();
    } catch (e: any) {
      setLogoError(apiErrorMessage(e, 'Could not remove company logo.'));
    } finally {
      setLogoBusy(false);
    }
  };

  return (
    <>
      <div className="relative h-40 shrink-0 overflow-hidden bg-gradient-to-br from-[#0e7490] via-graphite-700 to-graphite-900">
        <div className="flex h-full flex-col items-center justify-center text-white">
          <div className="group relative">
            <input
              ref={logoInputRef}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={(e) => void onPickLogo(e.target.files)}
            />
            {isAdmin && logoUrl ? (
              <button
                type="button"
                onClick={() => setLogoPreviewOpen(true)}
                title="View company logo"
                aria-label="View company logo"
                className="flex h-16 w-16 items-center justify-center overflow-hidden rounded-full bg-white/15 ring-2 ring-white/30 hover:ring-white/70 focus:outline-none focus-visible:ring-4 focus-visible:ring-white/80"
              >
                <img src={logoUrl} alt={`${project.company_name || project.customer_name || 'Company'} logo`} className="h-full w-full bg-white object-cover" />
              </button>
            ) : (
              <div className="flex h-16 w-16 items-center justify-center overflow-hidden rounded-full bg-white/15 text-2xl font-bold ring-2 ring-white/30">
                {logoUrl ? (
                  <img src={logoUrl} alt={`${project.company_name || project.customer_name || 'Company'} logo`} className="h-full w-full bg-white object-cover" />
                ) : (
                  initials
                )}
              </div>
            )}
            {isAdmin && (
              <button
                type="button"
                disabled={logoBusy}
                onClick={() => logoInputRef.current?.click()}
                title="Upload / change company logo — square 256×256 px (JPG/PNG/WEBP/GIF) fills the circle"
                aria-label="Upload / change company logo"
                className="absolute -bottom-0.5 -right-0.5 flex h-6 w-6 items-center justify-center rounded-full bg-white text-xs text-[#1e3a5f] shadow ring-1 ring-black/10 hover:bg-graphite-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-white disabled:opacity-60"
              >
                {logoBusy ? '…' : '📷'}
              </button>
            )}
            {isAdmin && logoUrl && !logoBusy && (
              <button
                type="button"
                onClick={() => void removeLogo()}
                title="Remove company logo"
                aria-label="Remove company logo"
                className="absolute -right-1.5 -top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-red-600 text-white opacity-0 shadow transition-opacity hover:bg-red-500 focus:opacity-100 group-focus-within:opacity-100 group-hover:opacity-100 max-md:opacity-100"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="h-3 w-3" aria-hidden="true">
                  <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v5M14 11v5" />
                </svg>
              </button>
            )}
          </div>
          {isAdmin && (
            <div className="mt-1.5 max-w-[85%] text-center text-[10px] leading-tight text-white/75">
              Square 256×256 px logo fills the circle
            </div>
          )}
          {project.company_name && <div className="mt-1.5 max-w-[80%] truncate text-xs uppercase tracking-widest text-white/70">{project.company_name}</div>}
          {logoError && <div className="mt-1 max-w-[85%] truncate text-[11px] text-red-200" title={logoError}>{logoError}</div>}
        </div>
        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-black/35 to-transparent" />
        {project.enquiry_number && (
          <span className="absolute left-3 top-3 rounded-full bg-black/45 px-2.5 py-1 text-[11px] font-semibold text-white backdrop-blur-sm">{project.enquiry_number}</span>
        )}
        <StatusPill status={status} className="absolute right-3 top-3" />
      </div>
      <Modal
        open={logoPreviewOpen && !!logoUrl}
        onClose={() => setLogoPreviewOpen(false)}
        title={`Company logo — ${project.company_name || project.customer_name || project.enquiry_number || 'Project'}`}
      >
        {logoUrl && (
          <img
            src={logoUrl}
            alt={`${project.company_name || project.customer_name || 'Company'} logo`}
            className="mx-auto max-h-[60vh] w-auto max-w-full rounded-lg bg-white object-contain"
          />
        )}
      </Modal>
    </>
  );
}

function ProjectFileCard({
  leadId, file, isAdmin, onDeleted,
}: {
  leadId: string;
  file: any;
  isAdmin: boolean;
  onDeleted: (fileId: string) => void;
}) {
  const { url, error: fetchError } = useProjectFileUrl(leadId, file.id);
  const [actionError, setActionError] = useState('');
  const loadError = fetchError || actionError;
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const download = async () => {
    setBusy(true);
    try {
      const res = await api.get(`/projects/${leadId}/files/${file.id}/content`, {
        responseType: 'blob', params: { download: '1' }, timeout: 600000,
      });
      const objectUrl = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = objectUrl;
      a.download = file.name || 'download';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
    } catch (e: any) {
      setActionError(apiErrorMessage(e, 'Download failed — please try again.'));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.delete(`/projects/${leadId}/files/${file.id}`);
      onDeleted(file.id);
    } catch (e: any) {
      setActionError(apiErrorMessage(e, 'Could not delete this file.'));
      setBusy(false);
      setConfirmDelete(false);
    }
  };

  return (
    <div className={`rounded-lg border border-graphite-200 p-3 bg-white ${expanded ? 'sm:col-span-2 lg:col-span-3' : ''}`}>
      <div className="flex items-start justify-center min-h-[44px]">
        {loadError ? (
          <p className="text-xs text-red-700 text-center py-4">{loadError}</p>
        ) : !url ? (
          <div className="py-6"><Spinner /></div>
        ) : file.kind === 'image' ? (
          <img
            src={url}
            alt={file.name}
            className={`rounded object-contain cursor-pointer ${expanded ? 'max-h-[60vh] w-full' : 'max-h-36 w-full'}`}
            onClick={() => setExpanded((v) => !v)}
            title={expanded ? 'Click to shrink' : 'Click to enlarge'}
          />
        ) : file.kind === 'audio' ? (
          <div className="w-full py-2">
            <div className="text-2xl text-center mb-1" aria-hidden="true">🎵</div>
            <audio controls preload="metadata" src={url} className="w-full" />
          </div>
        ) : (
          <div className="text-3xl py-4" aria-hidden="true">📄</div>
        )}
      </div>
      <p className="text-xs font-medium text-graphite-800 break-words mt-2" title={file.name}>{file.name}</p>
      <p className="text-[11px] text-graphite-500">{fmtSize(file.size_bytes)}{file.uploaded_at ? ` · ${fmtDMY(file.uploaded_at)}` : ''}</p>
      <div className="flex flex-wrap gap-2 mt-2">
        <button type="button" className="btn-secondary !px-3 !py-1.5 text-xs" disabled={busy || !url} onClick={download}>
          {busy && !confirmDelete ? 'Working…' : 'Download'}
        </button>
        {isAdmin && !confirmDelete && (
          <button type="button" className="btn-danger !px-3 !py-1.5 text-xs" disabled={busy} onClick={() => setConfirmDelete(true)}>
            Delete
          </button>
        )}
        {isAdmin && confirmDelete && (
          <>
            <button type="button" className="btn-danger !px-3 !py-1.5 text-xs" disabled={busy} onClick={remove}>
              {busy ? 'Deleting…' : 'Confirm delete'}
            </button>
            <button type="button" className="btn-secondary !px-3 !py-1.5 text-xs" disabled={busy} onClick={() => setConfirmDelete(false)}>
              Cancel
            </button>
          </>
        )}
      </div>
    </div>
  );
}

export function ProjectList() {
  const role = localStorage.getItem('role') || '';
  const isAdmin = role === 'ADMIN';

  const [items, setItems] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState({
    total: 0, ongoing: 0, completed: 0,
    under_amc: 0, not_under_amc: 0,
    total_value: 0, ongoing_value: 0, completed_value: 0,
    under_amc_value: 0, not_under_amc_value: 0,
  });
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [amcFilter, setAmcFilter] = useState('');
  // Advanced Filters panel (collapsible): state/district/product/configuration/cars.
  const [showFilters, setShowFilters] = useState(false);
  const [stateFilter, setStateFilter] = useState('');
  const [districtFilter, setDistrictFilter] = useState('');
  const [productFilter, setProductFilter] = useState('');
  const [configFilter, setConfigFilter] = useState('');
  const [carsMin, setCarsMin] = useState('');
  const [carsMax, setCarsMax] = useState('');
  const [filterOptions, setFilterOptions] = useState<{
    states: string[]; districts: string[];
    products: { id: string; name: string }[]; configurations: string[];
  }>({ states: [], districts: [], products: [], configurations: [] });
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [statusBusyId, setStatusBusyId] = useState('');
  const [contactBusy, setContactBusy] = useState('');
  // Which project's Contact Person is being edited (admin only), plus the
  // draft text for that project.
  const [editingContactId, setEditingContactId] = useState<string | null>(null);
  const [contactDrafts, setContactDrafts] = useState<Record<string, string>>({});
  // Which project's Address/State/District is being edited (admin only),
  // plus a draft per project, mirroring the Contact Person editor.
  const [editingLocationId, setEditingLocationId] = useState<string | null>(null);
  const [locationDrafts, setLocationDrafts] = useState<Record<string, LocationDraft>>({});
  const [locationBusy, setLocationBusy] = useState('');
  // Which project's AMC is being edited (admin, Completed only), like Contact.
  const [editingAmcId, setEditingAmcId] = useState<string | null>(null);
  const [amcDrafts, setAmcDrafts] = useState<Record<string, AmcDraft>>({});
  const [amcBusy, setAmcBusy] = useState('');
  const [exportingProjectFormat, setExportingProjectFormat] = useState<'' | 'excel' | 'pdf'>('');
  const [confirmDeleteProjectId, setConfirmDeleteProjectId] = useState<string | null>(null);
  const [deletingProjectId, setDeletingProjectId] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);

  const [selected, setSelected] = useState<any>(null);
  const [files, setFiles] = useState<any[]>([]);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState('');
  const [uploading, setUploading] = useState('');
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Admin-only "Add Project" dialog (creates a lead directly in Converted status).
  const [addOpen, setAddOpen] = useState(false);
  const [addForm, setAddForm] = useState<AddProjectForm>(emptyAddForm);
  const [addSaving, setAddSaving] = useState(false);
  const [addErrors, setAddErrors] = useState<string[]>([]);
  const [addErrorTitle, setAddErrorTitle] = useState('You have entered wrong details');
  const [addFiles, setAddFiles] = useState<File[]>([]);
  const addFileInputRef = useRef<HTMLInputElement | null>(null);
  const [addSuccess, setAddSuccess] = useState<{
    enquiry_number: string; customer_name: string; fileError?: string;
  } | null>(null);

  // Filter options come from the projects themselves; districts follow the
  // selected state (picked from the data, not the full india-state-district list).
  useEffect(() => {
    let cancelled = false;
    api.get('/projects/filters', { params: { state: stateFilter } })
      .then((r) => {
        if (cancelled) return;
        setFilterOptions({
          states: r.data.states || [],
          districts: r.data.districts || [],
          products: r.data.products || [],
          configurations: r.data.configurations || [],
        });
      })
      .catch(() => { /* panel just shows empty options */ });
    return () => { cancelled = true; };
  }, [stateFilter]);

  useEffect(() => {
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      setLoading(true);
      setError('');
      api.get('/projects', {
        params: {
          search, project_status: statusFilter, amc_status: amcFilter,
          state: stateFilter, district: districtFilter,
          configuration: configFilter, product: productFilter,
          cars_min: carsMin, cars_max: carsMax,
          page, size: SIZE,
        },
        signal: ctrl.signal,
      })
        .then((r) => {
          setItems(r.data.items || []);
          setTotal(r.data.total ?? 0);
          setSummary({
            total: 0, ongoing: 0, completed: 0,
            under_amc: 0, not_under_amc: 0,
            total_value: 0, ongoing_value: 0, completed_value: 0,
            under_amc_value: 0, not_under_amc_value: 0,
            ...(r.data.summary || {}),
          });
          const pages = Math.max(1, Math.ceil((r.data.total ?? 0) / SIZE));
          if (page > pages) setPage(pages);
        })
        .catch((e: any) => {
          if (e?.code === 'ERR_CANCELED') return;
          setError(apiErrorMessage(e, 'Could not load projects.'));
        })
        .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    }, 300);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [search, statusFilter, amcFilter, stateFilter, districtFilter, configFilter, productFilter, carsMin, carsMax, page, refreshKey]);

  const loadFiles = useCallback(async (leadId: string) => {
    setFilesLoading(true);
    setFilesError('');
    try {
      const r = await api.get(`/projects/${leadId}/files`);
      setFiles(r.data.files || []);
    } catch (e: any) {
      setFilesError(apiErrorMessage(e, 'Could not load project files.'));
    } finally {
      setFilesLoading(false);
    }
  }, []);

  /** Download all projects matching the current search/status as Excel/PDF. */
  const downloadProjects = async (format: 'excel' | 'pdf') => {
    if (exportingProjectFormat) return;
    setExportingProjectFormat(format);
    setError('');
    const fallbackName = `Project_List_${new Date().toISOString().slice(0, 10)}.${format === 'excel' ? 'xlsx' : 'pdf'}`;
    try {
      const res = await api.get('/projects/export', {
        params: {
          format, search, project_status: statusFilter, amc_status: amcFilter,
          state: stateFilter, district: districtFilter,
          configuration: configFilter, product: productFilter,
          cars_min: carsMin, cars_max: carsMax,
        },
        responseType: 'blob',
        timeout: 120000,
      });
      const disposition = String(res.headers?.['content-disposition'] || '');
      const filename = disposition.match(/filename="?([^";]+)"?/)?.[1] || fallbackName;
      const objectUrl = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = objectUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
    } catch (e: any) {
      setError(apiErrorMessage(e, 'Could not download project list.'));
    } finally {
      setExportingProjectFormat('');
    }
  };

  const openFiles = (project: any) => {
    setSelected(project);
    setFiles(project.files || []);
    setFilesError('');
    void loadFiles(project.id);
  };

  const changeProjectStatus = async (project: any, value: string) => {
    const previous = project.project_status || 'ONGOING';
    if (value === previous) return;
    const prevAmc = { amc_status: project.amc_status, amc_end_date: project.amc_end_date };
    setStatusBusyId(project.id);
    setError('');
    if (editingAmcId === project.id) setEditingAmcId(null);
    // Optimistic AMC follows the new progress; the server response wins.
    const optimisticAmc = value === 'COMPLETED'
      && asStatus(previous) !== 'COMPLETED'
      ? { amc_status: 'UNDER_AMC', amc_end_date: plusOneYearISO() }
      : value === 'ONGOING'
        ? { amc_status: 'NOT_UNDER_AMC', amc_end_date: null }
        : prevAmc;
    setItems((current) => current.map((it) => (it.id === project.id
      ? { ...it, project_status: value, ...optimisticAmc } : it)));
    try {
      const r = await api.patch(`/projects/${project.id}/project-status`, { project_status: value });
      setItems((current) => current.map((it) => (it.id === project.id
        ? {
          ...it,
          project_status: r.data.project_status ?? value,
          amc_status: r.data.amc_status ?? it.amc_status,
          amc_end_date: r.data.amc_end_date ?? it.amc_end_date,
        } : it)));
      setRefreshKey((k) => k + 1);
    } catch (e: any) {
      setItems((current) => current.map((it) => (it.id === project.id
        ? { ...it, project_status: previous, ...prevAmc } : it)));
      setError(apiErrorMessage(e, 'Could not update project status.'));
    } finally {
      setStatusBusyId('');
    }
  };

  /** Persist a manual AMC change for a Completed project (admin only). */
  const persistProjectAmc = async (
    project: any, payload: { amc_status: AmcStatus; amc_end_date: string | null },
  ): Promise<boolean> => {
    setAmcBusy(`${project.id}:amc`);
    setError('');
    try {
      const r = await api.patch(`/projects/${project.id}/amc`, payload);
      setItems((current) => current.map((it) => (it.id === project.id
        ? {
          ...it,
          amc_status: r.data.amc_status ?? payload.amc_status,
          amc_end_date: r.data.amc_end_date ?? payload.amc_end_date,
        } : it)));
      return true;
    } catch (e: any) {
      setError(apiErrorMessage(e, 'Could not save AMC details.'));
      return false;
    } finally {
      setAmcBusy('');
    }
  };

  const startEditAmc = (project: any) => {
    setAmcDrafts((cur) => ({ ...cur, [project.id]: amcDraftOf(project) }));
    setEditingAmcId(project.id);
  };

  const cancelEditAmc = () => setEditingAmcId(null);

  /** Save a manual AMC edit (status + optional custom expiry date). */
  const saveAmcEdit = async (project: any) => {
    const draft = amcDrafts[project.id] ?? amcDraftOf(project);
    const today = todayLocalISO();
    let endDate: string | null = null;
    if (draft.status === 'UNDER_AMC') {
      endDate = draft.endDate || plusOneYearISO(today);
      if (endDate < today) {
        setError('You have entered wrong AMC expiry — past dates are not allowed');
        return;
      }
    }
    const current = amcDraftOf(project);
    const unchanged = draft.status === current.status
      && (draft.status !== 'UNDER_AMC' || endDate === current.endDate);
    if (unchanged) {
      setEditingAmcId(null);
      return;
    }
    const ok = await persistProjectAmc(project, {
      amc_status: draft.status,
      amc_end_date: endDate,
    });
    if (ok) setEditingAmcId(null);
  };

  /** Optimistically add a configuration string to a project's list,
   *  then persist via POST /projects/{id}/configuration. */
  const addConfiguration = async (projectId: string, config: string) => {
    setItems((current) => current.map((it) => it.id === projectId ? { ...it, configurations: [...(it.configurations || []), config] } : it));
    try {
      await api.post(`/projects/${projectId}/configuration`, { configuration: config });
    } catch (e: any) {
      setItems((current) => current.map((it) => it.id === projectId ? { ...it, configurations: (it.configurations || []).filter((c: string) => c !== config) } : it));
      setError(apiErrorMessage(e, 'Could not add configuration.'));
    }
  };

  /** Optimistically remove a configuration string from a project's list,
   *  then persist via DELETE /projects/{id}/configuration?configuration=… */
  const removeConfiguration = async (projectId: string, config: string) => {
    setItems((current) => current.map((it) => it.id === projectId ? { ...it, configurations: (it.configurations || []).filter((c: string) => c !== config) } : it));
    try {
      await api.delete(`/projects/${projectId}/configuration`, { params: { configuration: config } });
    } catch (e: any) {
      setItems((current) => current.map((it) => it.id === projectId ? { ...it, configurations: [...(it.configurations || []), config] } : it));
      setError(apiErrorMessage(e, 'Could not remove configuration.'));
    }
  };

  /** Delete an admin-added project after inline confirmation. */
  const deleteAddedProject = async (project: any) => {
    setDeletingProjectId(project.id);
    setError('');
    try {
      await api.delete(`/projects/${project.id}`);
      setItems((current) => current.filter((it) => it.id !== project.id));
      setConfirmDeleteProjectId(null);
      setRefreshKey((k) => k + 1);
    } catch (e: any) {
      setError(apiErrorMessage(e, 'Could not delete this added project.'));
      setConfirmDeleteProjectId(null);
    } finally {
      setDeletingProjectId('');
    }
  };

  const setContactLocal = (projectId: string, value: string) =>
    setItems((current) => current.map((it) => (it.id === projectId ? { ...it, contact_person: value } : it)));

  /** Persist the free-text contact person for a project (admin only).
   *  Returns true when saved; shows the server error on failure. */
  const persistContactPerson = async (project: any, value: string): Promise<boolean> => {
    const key = `${project.id}:contact_person`;
    setContactBusy(key);
    setError('');
    try {
      const r = await api.patch(`/projects/${project.id}/contact-person`, { contact_person: value });
      setContactLocal(project.id, r.data.contact_person ?? value);
      return true;
    } catch (e: any) {
      setError(apiErrorMessage(e, 'Could not save contact person details.'));
      return false;
    } finally {
      setContactBusy('');
    }
  };

  /** Start editing a project's Contact Person: seed the draft from the
   *  stored value and switch that card into edit mode. */
  const startEditContact = (project: any) => {
    setContactDrafts((cur) => ({ ...cur, [project.id]: project.contact_person || '' }));
    setEditingContactId(project.id);
  };

  /** Cancel editing: hide the editor and show the stored value again. */
  const cancelEditContact = () => {
    setEditingContactId(null);
  };

  /** Save a Contact Person edit. Leaves edit mode only when the draft
   *  actually changed and was saved; on failure the editor stays open. */
  const saveContactEdit = async (project: any) => {
    const draft = (contactDrafts[project.id] ?? project.contact_person ?? '').trim();
    if (draft.length > 500) {
      setError('Contact person text is too long (max 500 characters)');
      return;
    }
    if (draft !== (project.contact_person || '').trim()) {
      const ok = await persistContactPerson(project, draft);
      if (ok) setEditingContactId(null);
      return;
    }
    setEditingContactId(null);
  };

  /** Persist Address/State/District for a project (admin only). */
  const persistLocation = async (project: any, draft: LocationDraft): Promise<boolean> => {
    const key = `${project.id}:location`;
    setLocationBusy(key);
    setError('');
    try {
      const r = await api.patch(`/projects/${project.id}/location`, draft);
      setItems((current) => current.map((it) => (it.id === project.id
        ? {
          ...it,
          address: r.data.address ?? draft.address,
          state: r.data.state ?? draft.state,
          district: r.data.district ?? draft.district,
        }
        : it)));
      return true;
    } catch (e: any) {
      setError(apiErrorMessage(e, 'Could not save location details.'));
      return false;
    } finally {
      setLocationBusy('');
    }
  };

  const startEditLocation = (project: any) => {
    setLocationDrafts((cur) => ({ ...cur, [project.id]: locationDraftOf(project) }));
    setEditingLocationId(project.id);
  };

  const cancelEditLocation = () => setEditingLocationId(null);

  /** Save a Location edit; the editor stays open on failure. */
  const saveLocationEdit = async (project: any) => {
    const raw = locationDrafts[project.id] ?? locationDraftOf(project);
    const draft: LocationDraft = {
      address: raw.address.trim(),
      state: raw.state.trim(),
      district: raw.district.trim(),
    };
    if (draft.address.length > 500) {
      setError('You have entered wrong Address — too long (max 500 characters)');
      return;
    }
    if (draft.district && !draft.state) {
      setError('You have entered wrong District — select a State first');
      return;
    }
    const current = locationDraftOf(project);
    const unchanged = draft.address === current.address.trim()
      && draft.state === current.state.trim()
      && draft.district === current.district.trim();
    if (unchanged) {
      setEditingLocationId(null);
      return;
    }
    const ok = await persistLocation(project, draft);
    if (ok) setEditingLocationId(null);
  };

  const onPickFiles = async (picked: FileList | null) => {
    if (!picked || picked.length === 0 || !selected) return;
    const list = Array.from(picked);
    setFilesError('');
    try {
      for (let i = 0; i < list.length; i += 1) {
        const pickedFile = list[i];
        setUploading(`Uploading ${i + 1} of ${list.length}: ${pickedFile.name}`);
        const fd = new FormData();
        fd.append('file', pickedFile);
        await api.post(`/projects/${selected.id}/files`, fd, {
          headers: { 'Content-Type': 'multipart/form-data' },
          timeout: 600000,
        });
      }
      await loadFiles(selected.id);
      setRefreshKey((k) => k + 1);
    } catch (e: any) {
      setFilesError(apiErrorMessage(e, 'Upload failed — please try again.'));
      void loadFiles(selected.id);
    } finally {
      setUploading('');
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const setAdd = (key: keyof AddProjectForm, value: string) => {
    setAddForm((f) => ({ ...f, [key]: value }));
  };

  const setAddConfigs = (cfgs: string[]) => {
    setAddForm((f) => ({ ...f, configurations: cfgs }));
  };

  const collectAddErrors = (f: AddProjectForm): string[] => {
    const errors: string[] = [];
    const phone = f.contact_number.trim();
    const enq = f.enquiry_number.trim();
    const today = todayLocalISO();

    if (f.enquiry_date && f.enquiry_date > today) {
      errors.push('You have entered wrong Date Received — future dates are not allowed');
    }
    if (!phone) {
      errors.push('Enter a valid 10-digit Contact No.');
    } else if (!isValidPhone(phone)) {
      errors.push('You have entered wrong Contact No. — 10-digit Indian mobile starting with 6–9');
    }
    if (enq.length > 64) {
      errors.push('Enquiry number is too long (max 64 characters)');
    }
    if (f.product_name && !(PRODUCTS as readonly string[]).includes(f.product_name)) {
      errors.push('You have entered wrong Product / Type');
    }
    const carErr = validateCars(f.number_of_cars, f.product_name);
    if (carErr) errors.push(carErr);
    const val = f.quotation_value.trim();
    if (val && (!/^\d+$/.test(val) || !Number.isSafeInteger(Number(val)))) {
      errors.push('Project Value must be a whole number ₹0 or more (no decimals)');
    }
    if (f.contact_person.trim().length > 500) {
      errors.push('Contact person text is too long (max 500 characters)');
    }
    if (f.address.trim().length > 500) {
      errors.push('You have entered wrong Address — too long (max 500 characters)');
    }
    if (f.district.trim() && !f.state.trim()) {
      errors.push('You have entered wrong District — select a State first');
    }
    if (!PROJECT_STATUSES.includes(f.project_status)) {
      errors.push('Project status must be one of: ONGOING, COMPLETED');
    }
    return errors;
  };

  const resetAddForm = () => {
    setAddForm(emptyAddForm());
    setAddErrors([]);
    setAddErrorTitle('You have entered wrong details');
    setAddFiles([]);
    if (addFileInputRef.current) addFileInputRef.current.value = '';
  };

  const closeAdd = () => {
    if (addSaving) return;
    setAddOpen(false);
    resetAddForm();
  };

  const submitAdd = async (e: FormEvent) => {
    e.preventDefault();
    const errors = collectAddErrors(addForm);
    if (errors.length) {
      setAddErrorTitle('You have entered wrong details');
      setAddErrors(errors);
      return;
    }
    setAddSaving(true);
    setAddErrorTitle('You have entered wrong details');
    setAddErrors([]);
    try {
      const payload: Record<string, any> = {
        enquiry_number: addForm.enquiry_number.trim(),
        enquiry_date: addForm.enquiry_date || null,
        customer_name: addForm.customer_name.trim(),
        company_name: addForm.company_name.trim(),
        contact_number: addForm.contact_number.trim(),
        address: addForm.address.trim(),
        state: addForm.state.trim(),
        district: addForm.district.trim(),
        number_of_cars: addForm.number_of_cars.trim(),
        product_name: addForm.product_name,
        quotation_value: addForm.quotation_value.trim() === '' ? null : Number(addForm.quotation_value.trim()),
        project_status: addForm.project_status,
        contact_person: addForm.contact_person.trim(),
        configurations: addForm.configurations,
      };
      const { data } = await api.post('/projects', payload);
      let fileError = '';
      for (let i = 0; i < addFiles.length; i += 1) {
        const picked = addFiles[i];
        const fd = new FormData();
        fd.append('file', picked);
        try {
          await api.post(`/projects/${data.id}/files`, fd, {
            headers: { 'Content-Type': 'multipart/form-data' }, timeout: 600000,
          });
        } catch {
          fileError = `Project created, but ${picked.name} could not be uploaded. You can retry from Project files.`;
        }
      }
      setAddSuccess({
        enquiry_number: String(data.enquiry_number || ''),
        customer_name: String(data.customer_name || addForm.customer_name || ''),
        fileError,
      });
      setAddOpen(false);
      resetAddForm();
      setRefreshKey((k) => k + 1);
    } catch (err: any) {
      const status = err?.response?.status;
      if (!status || status >= 500) {
        // A server failure is not the user's typing mistake.
        setAddErrorTitle('Could not add project');
        setAddErrors(['Server error — please try again in a moment. If it keeps failing, contact support.']);
      } else {
        setAddErrorTitle('You have entered wrong details');
        setAddErrors(splitApiErrors(err?.response?.data?.detail, 'Could not add project.'));
      }
    } finally {
      setAddSaving(false);
    }
  };

  const addField = (label: string, children: ReactNode, hint?: string) => (
    <label className="block min-w-0">
      <span className="text-xs font-semibold text-graphite-600 uppercase tracking-wide">{label}</span>
      <div className="mt-1">{children}</div>
      {hint && <div className="text-[11px] text-graphite-400 mt-1">{hint}</div>}
    </label>
  );

  const pages = Math.max(1, Math.ceil(total / SIZE));

  const advCount = [stateFilter, districtFilter, productFilter, configFilter, carsMin, carsMax]
    .filter((v) => v !== '').length;

  const clearAdvancedFilters = () => {
    setStateFilter('');
    setDistrictFilter('');
    setProductFilter('');
    setConfigFilter('');
    setCarsMin('');
    setCarsMax('');
    setAmcFilter('');
    setPage(1);
  };

  // KPI tiles in Dashboard tile colours (solid fills, white text): tall
  // Total Projects (left) and Total Project Value (right) tiles flank two
  // labelled groups in the middle — Progress, then AMC kept separate.
  const kpiTiles = [
    { kind: 'none' as const, key: '', label: 'Total Projects', value: summary.total, sub: 'Converted leads', icon: '📁', bg: 'bg-[#1e3a5f]', text: 'text-white' },
    { kind: 'progress' as const, key: 'ONGOING', label: 'OnGoing', value: summary.ongoing, sub: `₹${moneyCell(summary.ongoing_value)} in progress`, icon: '⏳', bg: 'bg-[#E8890C]', text: 'text-white' },
    { kind: 'progress' as const, key: 'COMPLETED', label: 'Completed', value: summary.completed, sub: `₹${moneyCell(summary.completed_value)} delivered`, icon: '🏆', bg: 'bg-[#16A34A]', text: 'text-white' },
    { kind: 'amc' as const, key: 'UNDER_AMC', label: 'Under AMC', value: summary.under_amc, sub: `₹${moneyCell(summary.under_amc_value)} in AMC term`, icon: '🛡️', bg: 'bg-[#0e7490]', text: 'text-white' },
    { kind: 'amc' as const, key: 'NOT_UNDER_AMC', label: 'Not under AMC', value: summary.not_under_amc, sub: `₹${moneyCell(summary.not_under_amc_value)} not under AMC`, icon: '🚫', bg: 'bg-[#DC2626]', text: 'text-white' },
    { kind: 'none' as const, key: '', label: 'Total Project Value', value: `₹${moneyCell(summary.total_value)}`, sub: 'All converted projects', icon: '₹', bg: 'bg-[#7C3AED]', text: 'text-white' },
  ];

  const renderKpiTile = (kpi: (typeof kpiTiles)[number], tall = false) => {
    const clickable = kpi.kind !== 'none';
    const active = kpi.kind === 'progress'
      ? statusFilter === kpi.key
      : kpi.kind === 'amc' ? amcFilter === kpi.key : false;
    return (
      <button
        key={kpi.label}
        type="button"
        aria-pressed={clickable ? active : undefined}
        onClick={() => {
          if (kpi.kind === 'progress') { setStatusFilter(active ? '' : kpi.key); setPage(1); }
          if (kpi.kind === 'amc') { setAmcFilter(active ? '' : kpi.key); setPage(1); }
        }}
        className={`block h-full w-full min-w-0 rounded-xl text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-graphite-900 ${active ? 'ring-2 ring-offset-2 ring-graphite-900' : ''} ${clickable ? 'cursor-pointer' : 'cursor-default'}`}
      >
        <KpiCard label={kpi.label} value={kpi.value} sub={kpi.sub} icon={kpi.icon} tall={tall} tileBg={kpi.bg} tileText={kpi.text} />
      </button>
    );
  };

  return (
    <div className="min-w-0">
      <PageHeader
        title="Project List"
        subtitle={isAdmin
          ? 'Converted leads showcased as projects. Track progress (OnGoing / Completed) and AMC status (Under AMC / Not under AMC) separately, and attach project photos and audio.'
          : 'All converted leads as projects (view only). Photos and audio uploaded by the admin appear here.'}
        actions={(
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className="btn-secondary"
              disabled={exportingProjectFormat !== ''}
              onClick={() => void downloadProjects('excel')}
            >
              {exportingProjectFormat === 'excel' ? 'Downloading…' : '⬇ Excel'}
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={exportingProjectFormat !== ''}
              onClick={() => void downloadProjects('pdf')}
            >
              {exportingProjectFormat === 'pdf' ? 'Downloading…' : '⬇ PDF'}
            </button>
            {isAdmin && (
              <button
                type="button"
                className="btn-primary"
                disabled={exportingProjectFormat !== ''}
                onClick={() => { setAddErrors([]); setAddOpen(true); }}
              >
                + Add Project
              </button>
            )}
          </div>
        )}
      />

      {addSuccess && (
        <div className="mb-4 rounded-xl border border-emerald-300 bg-emerald-50 px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
          <div className="text-sm text-emerald-900">
            <span className="font-semibold">Project added</span>{addSuccess.enquiry_number ? <> · Enquiry {addSuccess.enquiry_number}</> : null} · {addSuccess.customer_name}
            {addSuccess.fileError && <div className="text-xs text-amber-800 mt-1">{addSuccess.fileError}</div>}
          </div>
          <div className="flex items-center gap-2">
            <button type="button" className="text-sm text-emerald-800 hover:underline" onClick={() => setAddSuccess(null)}>Dismiss</button>
          </div>
        </div>
      )}

      <div className="grid min-w-0 grid-cols-1 items-stretch gap-3 sm:gap-4 lg:grid-cols-[1.15fr_2fr_1.15fr] mb-5">
        {renderKpiTile(kpiTiles[0], true)}
        <div className="flex h-full min-w-0 flex-col gap-3 sm:gap-4">
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <p className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">Progress</p>
            <div className="grid flex-1 grid-cols-2 gap-3 sm:gap-4">
              {kpiTiles.slice(1, 3).map((kpi) => renderKpiTile(kpi))}
            </div>
          </div>
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <p className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">AMC (completed projects)</p>
            <div className="grid flex-1 grid-cols-2 gap-3 sm:gap-4">
              {kpiTiles.slice(3, 5).map((kpi) => renderKpiTile(kpi))}
            </div>
          </div>
        </div>
        {renderKpiTile(kpiTiles[5], true)}
      </div>

      <div className="flex min-w-0 flex-col gap-3 mb-4 lg:flex-row lg:items-center">
        <input
          className="input flex-1 min-w-0 min-h-[44px]"
          placeholder="🔍 Search customer, company, phone, enquiry, location…"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setPage(1); }}
        />
        <div className="flex max-w-full flex-wrap items-center gap-x-3 gap-y-2">
          <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">Progress</span>
          <div className="flex max-w-full overflow-x-auto rounded-full bg-graphite-100 p-1" role="group" aria-label="Filter by progress">
            {([
              { value: '', label: `All (${summary.total})` },
              { value: 'ONGOING', label: `OnGoing (${summary.ongoing})` },
              { value: 'COMPLETED', label: `Completed (${summary.completed})` },
            ]).map((opt) => (
              <button
                key={opt.value || 'ALL'}
                type="button"
                aria-pressed={statusFilter === opt.value}
                onClick={() => { setStatusFilter(opt.value); setPage(1); }}
                className={`min-h-[44px] whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium transition-colors ${statusFilter === opt.value ? 'bg-white text-graphite-900 shadow' : 'text-graphite-600 hover:text-graphite-900'}`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">AMC</span>
          <div className="flex max-w-full overflow-x-auto rounded-full bg-graphite-100 p-1" role="group" aria-label="Filter by AMC status">
            {([
              { value: '', label: `All (${summary.completed})` },
              { value: 'UNDER_AMC', label: `Under AMC (${summary.under_amc})` },
              { value: 'NOT_UNDER_AMC', label: `Not under AMC (${summary.not_under_amc})` },
            ]).map((opt) => (
              <button
                key={opt.value || 'ALL_AMC'}
                type="button"
                aria-pressed={amcFilter === opt.value}
                onClick={() => { setAmcFilter(opt.value); setPage(1); }}
                className={`min-h-[44px] whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium transition-colors ${amcFilter === opt.value ? 'bg-white text-graphite-900 shadow' : 'text-graphite-600 hover:text-graphite-900'}`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="btn-secondary min-h-[44px] whitespace-nowrap"
            aria-expanded={showFilters}
            aria-controls="advanced-filters"
            onClick={() => setShowFilters((v) => !v)}
          >
            ⚙ Filters{advCount > 0 ? ` (${advCount})` : ''} {showFilters ? '▾' : '▸'}
          </button>
        </div>
      </div>

      {showFilters && (
        <div id="advanced-filters" className="card rounded-2xl p-4 mb-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            <label className="block min-w-0">
              <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">State</span>
              <select
                className="input w-full mt-1 min-h-[44px]"
                value={stateFilter}
                aria-label="Filter by state"
                onChange={(e) => { setStateFilter(e.target.value); setDistrictFilter(''); setPage(1); }}
              >
                <option value="">All states</option>
                {filterOptions.states.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </label>
            <label className="block min-w-0">
              <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">District</span>
              <select
                className="input w-full mt-1 min-h-[44px]"
                value={districtFilter}
                aria-label="Filter by district"
                onChange={(e) => { setDistrictFilter(e.target.value); setPage(1); }}
              >
                <option value="">All districts</option>
                {filterOptions.districts.map((d) => (
                  <option key={d} value={d}>{d}</option>
                ))}
              </select>
            </label>
            <label className="block min-w-0">
              <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">Product</span>
              <span className="block mt-1">
                <Select
                  isSearchable
                  isClearable
                  aria-label="Filter by product"
                  placeholder="Search & select product"
                  options={filterOptions.products.map((p) => ({ value: p.id, label: p.name }))}
                  value={filterOptions.products
                    .filter((p) => p.id === productFilter)
                    .map((p) => ({ value: p.id, label: p.name }))[0] || null}
                  onChange={(opt) => { setProductFilter(opt?.value || ''); setPage(1); }}
                  noOptionsMessage={() => 'No match found'}
                  styles={{
                    control: (base) => ({ ...base, minHeight: 44, borderRadius: 8 }),
                    menuPortal: (base) => ({ ...base, zIndex: 200 }),
                    menu: (base) => ({ ...base, zIndex: 200 }),
                  }}
                  menuPortalTarget={typeof document !== 'undefined' ? document.body : null}
                />
              </span>
            </label>
            <label className="block min-w-0">
              <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">Configuration</span>
              <span className="block mt-1">
                <Select
                  isSearchable
                  isClearable
                  aria-label="Filter by configuration"
                  placeholder="Search & select configuration"
                  options={filterOptions.configurations.map((c) => ({ value: c, label: c }))}
                  value={filterOptions.configurations
                    .filter((c) => c === configFilter)
                    .map((c) => ({ value: c, label: c }))[0] || null}
                  onChange={(opt) => { setConfigFilter(opt?.value || ''); setPage(1); }}
                  noOptionsMessage={() => 'No match found'}
                  styles={{
                    control: (base) => ({ ...base, minHeight: 44, borderRadius: 8 }),
                    menuPortal: (base) => ({ ...base, zIndex: 200 }),
                    menu: (base) => ({ ...base, zIndex: 200 }),
                  }}
                  menuPortalTarget={typeof document !== 'undefined' ? document.body : null}
                />
              </span>
            </label>
            <label className="block min-w-0">
              <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">AMC</span>
              <select
                className="input w-full mt-1 min-h-[44px]"
                value={amcFilter}
                aria-label="Filter by AMC in advanced filters"
                onChange={(e) => { setAmcFilter(e.target.value); setPage(1); }}
              >
                <option value="">All (AMC)</option>
                <option value="UNDER_AMC">Under AMC</option>
                <option value="NOT_UNDER_AMC">Not under AMC</option>
              </select>
            </label>
            <div className="block min-w-0">
              <span className="text-[11px] font-bold uppercase tracking-wider text-graphite-500">No. of cars</span>
              <div className="flex items-center gap-2 mt-1">
                <input
                  type="number"
                  min="0"
                  inputMode="numeric"
                  className="input w-full min-h-[44px]"
                  placeholder="Min"
                  value={carsMin}
                  aria-label="Minimum number of cars"
                  onChange={(e) => { setCarsMin(e.target.value); setPage(1); }}
                />
                <span className="text-graphite-400">–</span>
                <input
                  type="number"
                  min="0"
                  inputMode="numeric"
                  className="input w-full min-h-[44px]"
                  placeholder="Max"
                  value={carsMax}
                  aria-label="Maximum number of cars"
                  onChange={(e) => { setCarsMax(e.target.value); setPage(1); }}
                />
              </div>
              <p className="text-[11px] text-graphite-400 mt-1">Leave blank for no limit; Min = Max for an exact count.</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 mt-3">
            <button type="button" className="btn-secondary !px-3 !py-1.5 text-xs" onClick={clearAdvancedFilters}>
              Clear all filters
            </button>
            {advCount > 0 && (
              <span className="text-xs text-graphite-500">{advCount} advanced filter{advCount === 1 ? '' : 's'} active</span>
            )}
          </div>
        </div>
      )}

      {total > 0 && (
        <p className="text-sm text-graphite-500 mb-4">
          Showing <span className="font-medium text-graphite-800">{Math.min((page - 1) * SIZE + items.length, total)}</span> of{' '}
          <span className="font-medium text-graphite-800">{total}</span> projects
          {statusFilter === 'ONGOING' && ' in progress'}
          {statusFilter === 'COMPLETED' && ' completed'}
          {amcFilter === 'UNDER_AMC' && ' under AMC'}
          {amcFilter === 'NOT_UNDER_AMC' && ' not under AMC'}
          {stateFilter && ` · ${stateFilter}`}
          {districtFilter && ` · ${districtFilter}`}
        </p>
      )}

      {error && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800" role="alert">{error}</div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 sm:gap-5" aria-busy="true">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="card animate-pulse overflow-hidden rounded-2xl motion-reduce:animate-none">
              <div className="h-40 bg-graphite-200" />
              <div className="space-y-3 p-4 sm:p-5">
                <div className="h-4 w-2/3 rounded bg-graphite-200" />
                <div className="h-3 w-1/2 rounded bg-graphite-200" />
                <div className="h-16 rounded-xl bg-graphite-100" />
                <div className="h-9 w-full rounded-lg bg-graphite-200" />
              </div>
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="card rounded-2xl px-4 py-12 text-center">
          <div className="text-4xl" aria-hidden="true">🏆</div>
          <p className="mt-3 font-medium text-graphite-700">{error ? 'Could not load projects' : 'No projects yet'}</p>
          <p className="mt-1 text-sm text-graphite-500">{error ? 'Check your connection and retry.' : 'Converted leads will appear here as projects.'}</p>
          {error && (
            <button type="button" className="btn-primary mt-4" onClick={() => setRefreshKey((k) => k + 1)}>Retry</button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 sm:gap-5 items-stretch">
          {items.map((p) => {
            const status = asStatus(p.project_status);
            const cars = p.quantity_num ?? (p.quantity_raw || '—');
            const locDraft = locationDrafts[p.id] ?? locationDraftOf(p);
            const locBusy = locationBusy === `${p.id}:location`;
            const amc = asAmc(p);
            const amcDraft = amcDrafts[p.id] ?? amcDraftOf(p);
            const amcSaving = amcBusy === `${p.id}:amc`;
            return (
              <article key={p.id} className="card group flex h-full min-w-0 flex-col overflow-hidden rounded-2xl transition-shadow hover:shadow-lg">
                <ProjectCover project={p} isAdmin={isAdmin} onLogoChanged={() => setRefreshKey((k) => k + 1)} />
                <div className="flex min-w-0 flex-1 flex-col p-4 sm:p-5">
                  {/* Fixed heading space so the info panels align across cards in a row. */}
                  <div className="min-w-0">
                    <h3 className="min-h-12 break-words text-base font-bold leading-6 text-graphite-900">{p.customer_name || '—'}</h3>
                    {p.company_name
                      ? <p className="min-h-5 break-words text-sm leading-5 text-graphite-600">{p.company_name}</p>
                      : <p className="min-h-5 text-sm leading-5" aria-hidden="true">&nbsp;</p>}
                    {projectAddress(p)
                      ? <p className="min-h-4 break-words text-xs leading-4 text-graphite-500">{projectAddress(p)}</p>
                      : <p className="min-h-4 text-xs leading-4" aria-hidden="true">&nbsp;</p>}
                  </div>

                  <div className="mt-4 space-y-2 rounded-xl bg-graphite-50 px-3 py-3 text-sm">
                    <div>
                      <div className="flex items-start justify-between gap-3">
                        <span className="shrink-0 text-graphite-500">📍 Location</span>
                        <span className="min-w-0 text-right font-medium text-graphite-900 break-words">{projectLocationLabel(p) || '—'}</span>
                      </div>
                      {isAdmin && editingLocationId !== p.id && (
                        <div className="mt-1 text-right">
                          <button
                            type="button"
                            className="btn-secondary !px-2 !py-1 text-xs"
                            onClick={() => startEditLocation(p)}
                          >
                            Edit
                          </button>
                        </div>
                      )}
                      {isAdmin && editingLocationId === p.id && (
                        <div className="mt-2 space-y-2 rounded-lg bg-white p-2 ring-1 ring-graphite-200">
                          <label className="block">
                            <span className="text-[11px] font-semibold uppercase tracking-wide text-graphite-500">Address</span>
                            <input
                              className="input !py-1.5 w-full text-sm"
                              value={locDraft.address}
                              disabled={locBusy}
                              placeholder="Street / area address"
                              onChange={(e) => setLocationDrafts((cur) => ({
                                ...cur,
                                [p.id]: { ...(cur[p.id] ?? locationDraftOf(p)), address: e.target.value },
                              }))}
                            />
                          </label>
                          <div>
                            <span className="text-[11px] font-semibold uppercase tracking-wide text-graphite-500">State</span>
                            <StateSelect
                              id={`loc-state-${p.id}`}
                              value={locDraft.state}
                              disabled={locBusy}
                              onChange={(s) => setLocationDrafts((cur) => ({
                                ...cur,
                                [p.id]: { ...(cur[p.id] ?? locationDraftOf(p)), state: s, district: '' },
                              }))}
                            />
                          </div>
                          <div>
                            <span className="text-[11px] font-semibold uppercase tracking-wide text-graphite-500">District</span>
                            <DistrictSelect
                              id={`loc-district-${p.id}`}
                              state={locDraft.state}
                              value={locDraft.district}
                              disabled={locBusy}
                              onChange={(d) => setLocationDrafts((cur) => ({
                                ...cur,
                                [p.id]: { ...(cur[p.id] ?? locationDraftOf(p)), district: d },
                              }))}
                            />
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              className="btn-primary !px-4 !py-1.5 text-sm"
                              disabled={locBusy}
                              onClick={() => void saveLocationEdit(p)}
                            >
                              {locBusy ? 'Saving…' : 'Save'}
                            </button>
                            <button
                              type="button"
                              className="btn-secondary !px-4 !py-1.5 text-sm"
                              disabled={locBusy}
                              onClick={() => cancelEditLocation()}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                    <div className="flex items-start justify-between gap-3">
                      <span className="shrink-0 text-graphite-500">🏭 Product</span>
                      <span className="min-w-0 text-right font-medium text-graphite-900 break-words">{p.product_name || '—'}</span>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span className="shrink-0 text-graphite-500">🚗 No. of Cars</span>
                      <span className="rounded-full bg-white px-2.5 py-0.5 text-xs font-bold tabular-nums text-graphite-900 ring-1 ring-graphite-200">{cars}</span>
                    </div>
                    <div className="flex items-start justify-between gap-3">
                      <span className="shrink-0 text-graphite-500">📞 Phone</span>
                      {p.contact_number
                        ? <a href={`tel:${p.contact_number}`} className="min-w-0 text-right font-medium text-brand-700 hover:underline break-words">{p.contact_number}</a>
                        : <span className="text-graphite-900">—</span>}
                    </div>
                    {p.email && (
                      <div className="flex items-start justify-between gap-3">
                        <span className="shrink-0 text-graphite-500">✉ Email</span>
                        <a href={`mailto:${p.email}`} className="text-right text-xs text-brand-700 hover:underline break-all">{p.email}</a>
                      </div>
                    )}
                  </div>

                  <div className="mt-4 flex min-w-0 items-end justify-between gap-3">
                    <div className="min-w-0">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-graphite-500">Project Value</div>
                      <div className="break-words text-xl font-bold tabular-nums text-graphite-900">₹{moneyCell(p.quotation_value)}</div>
                    </div>
                    {p.is_added_project ? (
                      <div className="flex shrink-0 items-center gap-2">
                        <span className="rounded-full bg-graphite-100 px-3 py-1 text-xs font-semibold text-graphite-600" title="Added directly as a project — not in Leads">
                          Added project
                        </span>
                        {isAdmin && (
                          confirmDeleteProjectId === p.id ? (
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                className="btn-danger !px-3 !py-1.5 text-xs"
                                disabled={deletingProjectId === p.id}
                                onClick={() => void deleteAddedProject(p)}
                              >
                                {deletingProjectId === p.id ? 'Deleting…' : 'Confirm delete'}
                              </button>
                              <button
                                type="button"
                                className="btn-secondary !px-3 !py-1.5 text-xs"
                                disabled={deletingProjectId === p.id}
                                onClick={() => setConfirmDeleteProjectId(null)}
                              >
                                Cancel
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="btn-danger !px-3 !py-1.5 text-xs"
                              onClick={() => setConfirmDeleteProjectId(p.id)}
                            >
                              Delete
                            </button>
                          )
                        )}
                      </div>
                    ) : (
                      <Link to={`/leads/${p.id}`} className="shrink-0 text-sm font-medium text-brand-700 hover:underline">View lead →</Link>
                    )}
                  </div>

                  <div className="mt-4 rounded-xl border-2 border-emerald-200 bg-emerald-50/60 p-4">
                    <div className="mb-2 flex items-center justify-between gap-3">
                      <label htmlFor={`contact-${p.id}`} className="block text-sm font-extrabold uppercase tracking-wider text-emerald-800">
                        👤 Contact Person
                      </label>
                      {isAdmin && editingContactId !== p.id && (
                        <button
                          type="button"
                          className="btn-secondary !px-3 !py-1.5 text-xs"
                          onClick={() => startEditContact(p)}
                        >
                          Edit
                        </button>
                      )}
                    </div>
                    {editingContactId === p.id ? (
                      <div>
                        <textarea
                          id={`contact-${p.id}`}
                          rows={3}
                          className="input !py-2 w-full bg-white text-[15px]"
                          placeholder="Type contact person name, phone or email…"
                          value={contactDrafts[p.id] ?? p.contact_person ?? ''}
                          disabled={contactBusy === `${p.id}:contact_person`}
                          onChange={(e) => setContactDrafts((cur) => ({ ...cur, [p.id]: e.target.value }))}
                        />
                        <div className="mt-2 flex items-center gap-2">
                          <button
                            type="button"
                            className="btn-primary !px-4 !py-1.5 text-sm"
                            disabled={contactBusy === `${p.id}:contact_person`}
                            onClick={() => void saveContactEdit(p)}
                          >
                            {contactBusy === `${p.id}:contact_person` ? 'Saving…' : 'Save'}
                          </button>
                          <button
                            type="button"
                            className="btn-secondary !px-4 !py-1.5 text-sm"
                            disabled={contactBusy === `${p.id}:contact_person`}
                            onClick={() => cancelEditContact()}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : p.contact_person ? (
                      <p className="whitespace-pre-line break-words text-[15px] font-medium text-emerald-950">{p.contact_person}</p>
                    ) : (
                      <p className="text-sm text-graphite-400">—</p>
                    )}
                  </div>

                  <ProjectConfigurationBlock
                    project={p}
                    isAdmin={isAdmin}
                    onAddConfig={(cfg) => void addConfiguration(p.id, cfg)}
                    onRemoveConfig={(cfg) => void removeConfiguration(p.id, cfg)}
                  />

                  <div className="mt-auto pt-4">
                    <div className="flex flex-col sm:flex-row gap-2">
                      <div className="flex-1">
                        {isAdmin ? (
                          <select
                            className="input !py-2 min-h-[44px] w-full min-w-[150px]"
                            value={status}
                            disabled={statusBusyId === p.id}
                            onChange={(e) => void changeProjectStatus(p, e.target.value)}
                            aria-label={`Progress for ${p.enquiry_number || p.customer_name || 'project'}`}
                          >
                            {PROJECT_STATUSES.map((s) => <option key={s} value={s}>{PROJECT_STATUS_LABELS[s]}</option>)}
                          </select>
                        ) : (
                          <StatusPill status={status} className="w-full justify-center !py-2" />
                        )}
                      </div>
                      <button type="button" className="btn-primary flex-1 whitespace-nowrap" onClick={() => openFiles(p)}>
                        {p.files_count ? `📁 ${p.files_count} file${p.files_count === 1 ? '' : 's'}` : '📁 View files'}
                      </button>
                    </div>
                    <div className="mt-2 rounded-xl bg-graphite-50 px-3 py-2.5">
                      <div className="flex items-center justify-between gap-3">
                        <span className="shrink-0 text-sm text-graphite-500">🛡️ AMC</span>
                        <span className="flex min-w-0 items-center gap-2">
                          {status === 'COMPLETED'
                            ? <AmcPill status={amc} />
                            : <span className="text-sm text-graphite-400">—</span>}
                          {isAdmin && status === 'COMPLETED' && editingAmcId !== p.id && (
                            <button
                              type="button"
                              className="btn-secondary !px-2 !py-1 text-xs"
                              onClick={() => startEditAmc(p)}
                            >
                              Edit
                            </button>
                          )}
                        </span>
                      </div>
                      {status === 'COMPLETED' && amc === 'UNDER_AMC' && editingAmcId !== p.id && p.amc_end_date && (
                        <p className="mt-1 text-right text-[11px] text-graphite-500">
                          AMC until {fmtDMY(p.amc_end_date)}
                        </p>
                      )}
                      {status !== 'COMPLETED' && (
                        <p className="mt-1 text-right text-[11px] text-graphite-400">
                          AMC starts when progress is Completed
                        </p>
                      )}
                      {isAdmin && status === 'COMPLETED' && editingAmcId === p.id && (
                        <div className="mt-2 space-y-2 rounded-lg bg-white p-2 ring-1 ring-graphite-200">
                          <label className="block">
                            <span className="text-[11px] font-semibold uppercase tracking-wide text-graphite-500">AMC status</span>
                            <select
                              className="input !py-1.5 w-full text-sm"
                              value={amcDraft.status}
                              disabled={amcSaving}
                              aria-label={`AMC status for ${p.customer_name || 'project'}`}
                              onChange={(e) => {
                                const next = e.target.value as AmcStatus;
                                setAmcDrafts((cur) => ({
                                  ...cur,
                                  [p.id]: {
                                    status: next,
                                    endDate: next === 'UNDER_AMC'
                                      ? (amcDraft.endDate && amcDraft.endDate >= todayLocalISO()
                                        ? amcDraft.endDate : plusOneYearISO())
                                      : '',
                                  },
                                }));
                              }}
                            >
                              {AMC_STATUSES.map((s) => (
                                <option key={s} value={s}>{AMC_STATUS_LABELS[s]}</option>
                              ))}
                            </select>
                          </label>
                          {amcDraft.status === 'UNDER_AMC' && (
                            <label className="block">
                              <span className="text-[11px] font-semibold uppercase tracking-wide text-graphite-500">AMC expiry date</span>
                              <input
                                type="date"
                                className="input !py-1.5 w-full text-sm"
                                value={amcDraft.endDate}
                                min={todayLocalISO()}
                                disabled={amcSaving}
                                onChange={(e) => setAmcDrafts((cur) => ({
                                  ...cur,
                                  [p.id]: { ...(cur[p.id] ?? amcDraftOf(p)), endDate: e.target.value },
                                }))}
                              />
                              <span className="mt-0.5 block text-[11px] text-graphite-400">
                                Defaults to 1 year from today; pick a custom date if needed.
                              </span>
                            </label>
                          )}
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              className="btn-primary !px-4 !py-1.5 text-sm"
                              disabled={amcSaving}
                              onClick={() => void saveAmcEdit(p)}
                            >
                              {amcSaving ? 'Saving…' : 'Save'}
                            </button>
                            <button
                              type="button"
                              className="btn-secondary !px-4 !py-1.5 text-sm"
                              disabled={amcSaving}
                              onClick={() => cancelEditAmc()}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                    {(p.enquiry_number || p.enquiry_date) && (
                      <p className="mt-2 text-[11px] text-graphite-400">
                        {p.enquiry_number ? `Enquiry ${p.enquiry_number}` : ''}
                        {p.enquiry_number && p.enquiry_date ? ' · ' : ''}
                        {p.enquiry_date ? fmtDMY(p.enquiry_date) : ''}
                      </p>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {total > SIZE && (
        <div className="mt-6 flex flex-col items-center justify-between gap-3 text-sm sm:flex-row">
          <span className="text-graphite-600">Page {page} of {pages} · {total} projects</span>
          <div className="flex gap-2">
            <button type="button" className="btn-secondary !px-4 !py-2" disabled={page <= 1} onClick={() => setPage((v) => Math.max(1, v - 1))}>← Previous</button>
            <button type="button" className="btn-secondary !px-4 !py-2" disabled={page >= pages} onClick={() => setPage((v) => Math.min(pages, v + 1))}>Next →</button>
          </div>
        </div>
      )}

      <Modal
        open={!!selected}
        onClose={() => { setSelected(null); setFiles([]); setFilesError(''); setUploading(''); }}
        title={selected ? `Project files — ${selected.customer_name || selected.enquiry_number || 'Project'}` : 'Project files'}
        size="xl"
        busy={!!uploading}
      >
        {selected && (
          <div>
            <p className="text-sm text-graphite-600 mb-3">
              {[selected.enquiry_number, selected.company_name, selected.product_name].filter(Boolean).join(' · ')}
              {selected.enquiry_number || selected.company_name || selected.product_name ? ' · ' : ''}
              <span className="font-medium">{PROJECT_STATUS_LABELS[asStatus(selected.project_status)]}</span>
              {' · AMC: '}
              <span className="font-medium">
                {AMC_STATUS_LABELS[asAmc(selected)]}
                {asAmc(selected) === 'UNDER_AMC' && selected.amc_end_date
                  ? ` (until ${fmtDMY(selected.amc_end_date)})` : ''}
              </span>
            </p>

            {filesError && <p className="text-sm text-red-700 mb-3">{filesError}</p>}

            {isAdmin && (
              <div className="mb-4 rounded-lg border border-dashed border-graphite-300 p-3">
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept={ACCEPT}
                  className="hidden"
                  onChange={(e) => void onPickFiles(e.target.files)}
                />
                <button
                  type="button"
                  className="btn-primary !py-2"
                  disabled={!!uploading}
                  onClick={() => fileInputRef.current?.click()}
                >
                  {uploading ? 'Uploading…' : '⬆ Upload image / audio files'}
                </button>
                <p className="text-xs text-graphite-500 mt-2">
                  Images and audio (plus PDF/XLSX), up to 100 MB per file. You can select several at once.
                </p>
                {uploading && <p className="text-xs text-graphite-700 mt-1">{uploading}</p>}
              </div>
            )}

            {filesLoading ? (
              <div className="flex justify-center py-10"><Spinner /></div>
            ) : files.length === 0 ? (
              <EmptyState title="No files yet" hint={isAdmin ? 'Upload project photos or audio above.' : 'The admin has not uploaded any files for this project yet.'} />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {files.map((f) => (
                  <ProjectFileCard
                    key={f.id}
                    leadId={selected.id}
                    file={f}
                    isAdmin={isAdmin}
                    onDeleted={(fileId) => {
                      setFiles((current) => current.filter((x) => x.id !== fileId));
                      setRefreshKey((k) => k + 1);
                    }}
                  />
                ))}
              </div>
            )}
          </div>
        )}
      </Modal>

      <Modal
        open={addOpen}
        onClose={closeAdd}
        title="Add Project"
        size="xl"
        busy={addSaving}
        closeOnBackdrop={!addSaving}
      >
        <form onSubmit={(e) => void submitAdd(e)} className="space-y-4" noValidate>
          <p className="text-sm text-graphite-600">
            Create a converted project directly. Leave Enq no blank for no enquiry number; the project appears in this list right away.
          </p>

          {addErrors.length > 0 && (
            <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800" role="alert">
              <p className="font-semibold mb-1">{addErrorTitle}</p>
              <ul className="list-disc pl-5 space-y-0.5">
                {addErrors.map((msg, i) => <li key={`${i}-${msg}`}>{msg}</li>)}
              </ul>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {addField('Enq no (optional)', (
              <input
                className="input w-full"
                placeholder="Optional — leave blank for none"
                value={addForm.enquiry_number}
                onChange={(e) => setAdd('enquiry_number', e.target.value)}
              />
            ), 'Only shown if you type a number here')}
            {addField('Date Received', (
              <input type="date" className="input w-full" value={addForm.enquiry_date} max={todayLocalISO()} onChange={(e) => setAdd('enquiry_date', e.target.value)} />
            ), 'Future dates are not allowed')}
            {addField('Full Name', (
              <input className="input w-full" value={addForm.customer_name} onChange={(e) => setAdd('customer_name', e.target.value)} />
            ))}
            {addField('Company / Organisation', (
              <input className="input w-full" value={addForm.company_name} onChange={(e) => setAdd('company_name', e.target.value)} />
            ))}
            {addField('Contact No.', (
              <input className="input w-full" inputMode="tel" value={addForm.contact_number} onChange={(e) => setAdd('contact_number', e.target.value)} />
            ))}
            {addField('Address', (
              <input
                className="input w-full"
                placeholder="Street / area address"
                value={addForm.address}
                onChange={(e) => setAdd('address', e.target.value)}
              />
            ))}
            {addField('State', (
              <StateSelect
                id="add-project-state"
                value={addForm.state}
                onChange={(s) => setAddForm((f) => ({ ...f, state: s, district: '' }))}
              />
            ), 'Search and select a state')}
            {addField('District', (
              <DistrictSelect
                id="add-project-district"
                state={addForm.state}
                value={addForm.district}
                onChange={(d) => setAdd('district', d)}
              />
            ), 'Search and select a district')}
            {addField('No. of Cars', (
              <>
                <input
                  className="input w-full"
                  inputMode="numeric"
                  value={addForm.number_of_cars}
                  onChange={(e) => setAdd('number_of_cars', e.target.value.replace(/\D/g, ''))}
                />
                {addForm.product_name && validateCars(addForm.number_of_cars, addForm.product_name) && (
                  <p className="text-red-600 text-xs mt-1">{validateCars(addForm.number_of_cars, addForm.product_name)}</p>
                )}
              </>
            ))}
            {addField('Product / Type', (
              <select className="input w-full" value={addForm.product_name} onChange={(e) => setAdd('product_name', e.target.value)}>
                <option value="">Select product</option>
                {PRODUCTS.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            ))}
            {addField('Project Value (₹)', (
              <input
                className="input w-full"
                inputMode="numeric"
                placeholder="e.g. 2500000"
                value={addForm.quotation_value}
                onChange={(e) => setAdd('quotation_value', e.target.value.replace(/\D/g, ''))}
              />
            ))}
            {addField('Project Status', (
              <select className="input w-full" value={addForm.project_status} onChange={(e) => setAdd('project_status', e.target.value)}>
                {PROJECT_STATUSES.map((s) => <option key={s} value={s}>{PROJECT_STATUS_LABELS[s]}</option>)}
              </select>
            ), 'Completed projects start Under AMC for 1 year')}
            {addField('Configuration', (
              <>
                <ConfigurationBuilder
                  onAdd={(cfg) => setAddConfigs([...addForm.configurations, cfg])}
                />
                {addForm.configurations.length > 0 && (
                  <div className="mt-3">
                    <div className="text-sm font-semibold text-graphite-700 mb-2">
                      Added configurations ({addForm.configurations.length})
                    </div>
                    <ul className="space-y-2">
                      {addForm.configurations.map((c, i) => (
                        <li key={`${i}-${c}`} className="flex items-center justify-between gap-2 rounded-lg border border-graphite-200 bg-white px-3 py-2 text-sm text-graphite-800">
                          <span className="break-words">{c}</span>
                          <button
                            type="button"
                            className="shrink-0 btn-danger !px-2 !py-1 text-xs"
                            aria-label={`Remove configuration ${c}`}
                            onClick={() => setAddForm((f) => ({ ...f, configurations: f.configurations.filter((_, j) => j !== i) }))}
                          >
                            ×
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            ), 'Pick matrix, ground/basement and Max, then Add. Added configurations appear above.')}
            {addField('Contact Person', (
              <textarea
                className="input w-full !py-2 text-sm"
                rows={2}
                placeholder="Name, phone or email (one per line)…"
                value={addForm.contact_person}
                onChange={(e) => setAdd('contact_person', e.target.value)}
              />
            ))}
            {addField('Project Photos / Audio (optional)', (
              <div>
                <input
                  ref={addFileInputRef}
                  type="file"
                  multiple
                  accept={ACCEPT}
                  className="hidden"
                  onChange={(e) => setAddFiles(Array.from(e.target.files || []))}
                />
                <button
                  type="button"
                  className="btn-secondary !py-2 w-full"
                  onClick={() => addFileInputRef.current?.click()}
                >
                  {addFiles.length ? `${addFiles.length} file${addFiles.length === 1 ? '' : 's'} selected` : '⬆ Choose files'}
                </button>
                {addFiles.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {addFiles.map((f, i) => (
                      <span key={`${i}-${f.name}`} className="rounded bg-graphite-100 px-2 py-0.5 text-[11px] text-graphite-700">
                        {f.name}
                        <button type="button" className="ml-1 text-red-600" aria-label={`Remove ${f.name}`} onClick={() => setAddFiles((cur) => cur.filter((_, j) => j !== i))}>×</button>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="flex flex-col sm:flex-row gap-2 pt-2">
            <button type="submit" className="btn-primary" disabled={addSaving}>
              {addSaving ? 'Adding project…' : 'Add Project'}
            </button>
            <button type="button" className="btn-secondary" disabled={addSaving} onClick={closeAdd}>
              Cancel
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

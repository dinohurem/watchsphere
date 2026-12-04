import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Download, FlaskConical, Pencil, Plus, Trash2, Upload, X } from 'lucide-react';

import { api } from '@/services/api';

/**
 * Matching rules (Kenan's spec, Dec 2026). Rules run after the AI match and can confirm, change
 * or block its result. Same JSONL shape as the import / export file.
 */

type Action = 'assign' | 'forbid' | 'review' | 'ignore' | 'by_price';

interface Rule {
  id: string;
  name?: string;
  active: boolean;
  priority: number;
  note?: string;
  scope: { ws_code?: string[]; reference?: string; brand?: string };
  when: {
    text_any?: string[];
    text_all?: string[];
    text_none?: string[];
    year_min?: number;
    year_max?: number;
    price_min?: number;
    price_max?: number;
    currency?: string;
    side?: string;
    group?: string;
    dealer_number?: string;
    dealer_country?: string;
  };
  then: { action: Action; ws_code?: string; tolerance?: number };
  hits_7d?: number;
}

interface ImportLine {
  line: number;
  id?: string;
  status: 'new' | 'updated' | 'unchanged' | 'error';
  action?: string;
  errors?: string[];
}

interface ImportResult {
  counts: Record<'new' | 'updated' | 'unchanged' | 'error', number>;
  lines: ImportLine[];
}

interface ImpactOrder {
  order_id: string;
  ws_code: string;
  action: string;
  new_ws_code: string | null;
  reason: string;
  status: string;
  side: string;
  price: number | null;
  currency: string | null;
  year: number | null;
  source_text: string;
}

interface Impact {
  count: number;
  scanned: number;
  orders: ImpactOrder[];
}

interface TestResult {
  text_match: string | null;
  candidates: string[];
  year: number | null;
  result: { action: string; ws_code: string | null; rule_id: string | null; reason: string };
  rule: Rule | null;
}

const ACTIONS: Array<{ value: Action; label: string; help: string }> = [
  { value: 'assign', label: 'assign', help: 'set this WS code' },
  {
    value: 'forbid',
    label: 'forbid',
    help: 'the WS code(s) in scope are not allowed for this line → review',
  },
  { value: 'review', label: 'review', help: 'always send to review' },
  { value: 'ignore', label: 'ignore', help: 'not an offer, create nothing' },
  {
    value: 'by_price',
    label: 'by_price',
    help: 'pick the WS code in scope whose median fits the price',
  },
];

const ACTION_STYLE: Record<Action, string> = {
  assign: 'bg-green-50 text-green-700',
  forbid: 'bg-red-50 text-red-700',
  review: 'bg-amber-50 text-amber-700',
  ignore: 'bg-gray-100 text-gray-600',
  by_price: 'bg-indigo-50 text-indigo-700',
};

function errorText(e: unknown): string {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const d = (e as any)?.response?.data?.detail;
  return typeof d === 'string' ? d : 'Something went wrong';
}

const list = (s: string) =>
  s
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);
const num = (s: string) => (s.trim() === '' ? undefined : Number(s.replace(/[\s,']/g, '')));

function whenSummary(w: Rule['when']): string {
  const parts: string[] = [];
  if (w.text_any?.length) parts.push(`any of: ${w.text_any.join(', ')}`);
  if (w.text_all?.length) parts.push(`all of: ${w.text_all.join(', ')}`);
  if (w.text_none?.length) parts.push(`none of: ${w.text_none.join(', ')}`);
  if (w.year_min != null || w.year_max != null)
    parts.push(`year ${w.year_min ?? '…'}–${w.year_max ?? '…'}`);
  if (w.price_min != null || w.price_max != null)
    parts.push(`price ${w.price_min ?? '…'}–${w.price_max ?? '…'} ${w.currency || 'USD'}`);
  if (w.side) parts.push(w.side);
  if (w.group) parts.push(`group ~ ${w.group}`);
  if (w.dealer_number) parts.push(`dealer ${w.dealer_number}`);
  if (w.dealer_country) parts.push(`country ${w.dealer_country}`);
  return parts.join(' · ') || 'always';
}

function scopeSummary(s: Rule['scope']): string {
  if (s.ws_code?.length) return s.ws_code.join(', ');
  if (s.reference) return `ref ${s.reference}`;
  if (s.brand) return s.brand === '*' ? 'all brands' : s.brand;
  return '–';
}

// ---------------------------------------------------------------------------------------------

interface Form {
  id: string;
  name: string;
  active: boolean;
  priority: string;
  note: string;
  scopeKind: 'ws_code' | 'reference' | 'brand';
  scopeValue: string;
  text_any: string;
  text_all: string;
  text_none: string;
  year_min: string;
  year_max: string;
  price_min: string;
  price_max: string;
  currency: string;
  side: string;
  group: string;
  dealer_number: string;
  dealer_country: string;
  action: Action;
  then_ws_code: string;
  tolerance: string;
}

const EMPTY: Form = {
  id: '',
  name: '',
  active: true,
  priority: '100',
  note: '',
  scopeKind: 'ws_code',
  scopeValue: '',
  text_any: '',
  text_all: '',
  text_none: '',
  year_min: '',
  year_max: '',
  price_min: '',
  price_max: '',
  currency: 'USD',
  side: '',
  group: '',
  dealer_number: '',
  dealer_country: '',
  action: 'assign',
  then_ws_code: '',
  tolerance: '10',
};

function toForm(r: Rule): Form {
  const s = r.scope;
  const scopeKind = s.ws_code?.length ? 'ws_code' : s.reference ? 'reference' : 'brand';
  const w = r.when;
  const j = (a?: string[]) => (a || []).join(', ');
  const t = (n?: number) => (n == null ? '' : String(n));
  return {
    id: r.id,
    name: r.name || '',
    active: r.active,
    priority: String(r.priority),
    note: r.note || '',
    scopeKind,
    scopeValue:
      scopeKind === 'ws_code'
        ? j(s.ws_code)
        : scopeKind === 'reference'
          ? s.reference || ''
          : s.brand || '',
    text_any: j(w.text_any),
    text_all: j(w.text_all),
    text_none: j(w.text_none),
    year_min: t(w.year_min),
    year_max: t(w.year_max),
    price_min: t(w.price_min),
    price_max: t(w.price_max),
    currency: w.currency || 'USD',
    side: w.side || '',
    group: w.group || '',
    dealer_number: w.dealer_number || '',
    dealer_country: w.dealer_country || '',
    action: r.then.action,
    then_ws_code: r.then.ws_code || '',
    tolerance: t(r.then.tolerance ?? 10),
  };
}

function fromForm(f: Form): Rule {
  const when: Rule['when'] = {};
  if (list(f.text_any).length) when.text_any = list(f.text_any);
  if (list(f.text_all).length) when.text_all = list(f.text_all);
  if (list(f.text_none).length) when.text_none = list(f.text_none);
  if (num(f.year_min) != null) when.year_min = num(f.year_min);
  if (num(f.year_max) != null) when.year_max = num(f.year_max);
  if (num(f.price_min) != null) when.price_min = num(f.price_min);
  if (num(f.price_max) != null) when.price_max = num(f.price_max);
  if (when.price_min != null || when.price_max != null) when.currency = f.currency || 'USD';
  if (f.side) when.side = f.side;
  if (f.group.trim()) when.group = f.group.trim();
  if (f.dealer_number.trim()) when.dealer_number = f.dealer_number.trim();
  if (f.dealer_country.trim()) when.dealer_country = f.dealer_country.trim();
  const scope: Rule['scope'] =
    f.scopeKind === 'ws_code'
      ? { ws_code: list(f.scopeValue) }
      : f.scopeKind === 'reference'
        ? { reference: f.scopeValue.trim() }
        : { brand: f.scopeValue.trim() };
  const then: Rule['then'] = { action: f.action };
  if (f.action === 'assign') then.ws_code = f.then_ws_code.trim();
  if (f.action === 'by_price') then.tolerance = num(f.tolerance) ?? 10;
  return {
    id: f.id.trim(),
    name: f.name.trim() || undefined,
    active: f.active,
    priority: Number(f.priority) || 0,
    note: f.note.trim() || undefined,
    scope,
    when,
    then,
  };
}

// ---------------------------------------------------------------------------------------------

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="block text-xs font-medium text-gray-600 mb-1">{label}</span>
      {children}
      {hint && <span className="block text-[11px] text-gray-400 mt-0.5">{hint}</span>}
    </label>
  );
}

const input =
  'w-full rounded-lg border border-gray-300 px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none';

function ImpactList({ impact }: { impact: Impact }) {
  return (
    <div className="mt-3">
      <p className="text-sm text-gray-700">
        This rule would change <strong>{impact.count}</strong> existing order
        {impact.count === 1 ? '' : 's'}{' '}
        <span className="text-gray-400">({impact.scanned.toLocaleString()} in scope checked)</span>
      </p>
      {impact.orders.length > 0 && (
        <div className="mt-2 max-h-64 overflow-auto rounded border border-gray-200">
          <table className="min-w-full text-xs">
            <thead className="bg-gray-50 text-gray-500">
              <tr>
                <th className="px-2 py-1 text-left">Now</th>
                <th className="px-2 py-1 text-left">Becomes</th>
                <th className="px-2 py-1 text-left">Year / price</th>
                <th className="px-2 py-1 text-left">Source line</th>
              </tr>
            </thead>
            <tbody>
              {impact.orders.map((o) => (
                <tr key={o.order_id} className="border-t border-gray-100 align-top">
                  <td className="px-2 py-1 whitespace-nowrap">
                    {o.ws_code} <span className="text-gray-400">{o.side}</span>
                  </td>
                  <td className="px-2 py-1 whitespace-nowrap">
                    {o.action === 'assign' ? (
                      o.new_ws_code
                    ) : (
                      <span className="text-amber-700">held ({o.action})</span>
                    )}
                  </td>
                  <td className="px-2 py-1 whitespace-nowrap">
                    {o.year ?? '–'} ·{' '}
                    {o.price != null ? `${o.price.toLocaleString()} ${o.currency || ''}` : '–'}
                  </td>
                  <td className="px-2 py-1 text-gray-600">{o.source_text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------

export function AdminMatchingRules() {
  const [params, setParams] = useSearchParams();
  const [rules, setRules] = useState<Rule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState(params.get('q') || '');
  const [editing, setEditing] = useState<{ original: string | null; form: Form } | null>(null);
  const [showImport, setShowImport] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get('/admin/matching-rules');
      setRules(res.data.rules || []);
      setError(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rules;
    return rules.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
  }, [rules, search]);

  const toggle = async (r: Rule) => {
    setRules((prev) => prev.map((x) => (x.id === r.id ? { ...x, active: !r.active } : x)));
    try {
      await api.patch(`/admin/matching-rules/${encodeURIComponent(r.id)}/active`, {
        active: !r.active,
      });
    } catch (e) {
      setMessage(errorText(e));
      void load();
    }
  };

  const exportFile = async () => {
    const res = await api.get('/admin/matching-rules/export', { responseType: 'blob' });
    const url = URL.createObjectURL(res.data as Blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `matching-rules-${new Date().toISOString().slice(0, 10)}.jsonl`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Matching rules</h1>
          <p className="text-sm text-gray-500 mt-1 max-w-3xl">
            Rules run after the AI match and can confirm, change or block its result. Order: ignore
            → production years and forbid → assign / review by priority (lower first, first match
            wins) → by_price → price floor / ceiling. Text is compared without case, and space,
            dash, dot and slash count as the same.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => setShowImport(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm hover:bg-gray-50"
          >
            <Upload className="h-4 w-4" /> Import JSONL
          </button>
          <button
            onClick={() => void exportFile()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm hover:bg-gray-50"
          >
            <Download className="h-4 w-4" /> Export
          </button>
          <button
            onClick={() => setEditing({ original: null, form: { ...EMPTY } })}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" /> New rule
          </button>
        </div>
      </div>

      {message && (
        <div className="flex items-center justify-between rounded-lg bg-indigo-50 px-4 py-2 text-sm text-indigo-800">
          {message}
          <button onClick={() => setMessage(null)} aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      <TestBox />

      <div className="rounded-xl border border-gray-200 bg-white">
        <div className="flex items-center justify-between gap-3 border-b border-gray-200 px-4 py-3">
          <input
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setParams(e.target.value ? { q: e.target.value } : {}, { replace: true });
            }}
            placeholder="Search id, WS code, word, note…"
            className={`${input} max-w-sm`}
          />
          <span className="text-sm text-gray-500">
            {shown.length} of {rules.length} rules
          </span>
        </div>
        {loading ? (
          <div className="p-8 text-center text-sm text-gray-500">Loading…</div>
        ) : error ? (
          <div className="p-8 text-center text-sm text-red-600">{error}</div>
        ) : shown.length === 0 ? (
          <div className="p-8 text-center text-sm text-gray-500">
            {rules.length === 0
              ? 'No rules yet. Create one or import a JSONL file.'
              : 'No rule matches the search.'}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="bg-gray-50 text-xs uppercase text-gray-500">
                <tr>
                  <th className="px-3 py-2 text-left">On</th>
                  <th className="px-3 py-2 text-left">Prio</th>
                  <th className="px-3 py-2 text-left">Rule</th>
                  <th className="px-3 py-2 text-left">Scope</th>
                  <th className="px-3 py-2 text-left">When</th>
                  <th className="px-3 py-2 text-left">Then</th>
                  <th
                    className="px-3 py-2 text-right"
                    title="How often the rule decided in the last 7 days"
                  >
                    7 days
                  </th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <RuleRow
                    key={r.id}
                    rule={r}
                    onToggle={() => void toggle(r)}
                    onEdit={() => setEditing({ original: r.id, form: toForm(r) })}
                    onDeleted={() => {
                      setMessage(`Deleted ${r.id}`);
                      void load();
                    }}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {editing && (
        <RuleEditor
          original={editing.original}
          initial={editing.form}
          onClose={() => setEditing(null)}
          onSaved={(msg) => {
            setMessage(msg);
            void load();
          }}
        />
      )}
      {showImport && (
        <ImportModal
          onClose={() => setShowImport(false)}
          onApplied={(msg) => {
            setMessage(msg);
            setShowImport(false);
            void load();
          }}
        />
      )}
    </div>
  );
}

function RuleRow({
  rule,
  onToggle,
  onEdit,
  onDeleted,
}: {
  rule: Rule;
  onToggle: () => void;
  onEdit: () => void;
  onDeleted: () => void;
}) {
  const [confirm, setConfirm] = useState(false);
  const del = async () => {
    await api.delete(`/admin/matching-rules/${encodeURIComponent(rule.id)}`);
    onDeleted();
  };
  return (
    <tr className={`border-t border-gray-100 align-top ${rule.active ? '' : 'opacity-50'}`}>
      <td className="px-3 py-2">
        <button
          role="switch"
          aria-checked={rule.active}
          onClick={onToggle}
          className={`relative h-5 w-9 rounded-full transition ${rule.active ? 'bg-indigo-600' : 'bg-gray-300'}`}
        >
          <span
            className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition ${rule.active ? 'left-4' : 'left-0.5'}`}
          />
        </button>
      </td>
      <td className="px-3 py-2 text-gray-600">{rule.priority}</td>
      <td className="px-3 py-2">
        <div className="font-medium text-gray-900">{rule.id}</div>
        {rule.name && <div className="text-xs text-gray-600">{rule.name}</div>}
        {rule.note && <div className="text-xs text-gray-400">{rule.note}</div>}
      </td>
      <td className="px-3 py-2 text-gray-700">{scopeSummary(rule.scope)}</td>
      <td className="px-3 py-2 text-xs text-gray-600 max-w-xs">{whenSummary(rule.when)}</td>
      <td className="px-3 py-2 whitespace-nowrap">
        <span
          className={`rounded px-2 py-0.5 text-xs font-medium ${ACTION_STYLE[rule.then.action]}`}
        >
          {rule.then.action}
        </span>
        {rule.then.ws_code && <span className="ml-1 text-gray-700">{rule.then.ws_code}</span>}
        {rule.then.action === 'by_price' && (
          <span className="ml-1 text-xs text-gray-500">±{rule.then.tolerance ?? 10}%</span>
        )}
      </td>
      <td className="px-3 py-2 text-right tabular-nums text-gray-700">{rule.hits_7d ?? 0}</td>
      <td className="px-3 py-2 whitespace-nowrap text-right">
        {confirm ? (
          <span className="text-xs">
            Delete?{' '}
            <button onClick={() => void del()} className="font-semibold text-red-600">
              Yes
            </button>{' '}
            <button onClick={() => setConfirm(false)} className="text-gray-500">
              No
            </button>
          </span>
        ) : (
          <>
            <button
              onClick={onEdit}
              className="p-1 text-gray-500 hover:text-indigo-600"
              aria-label="Edit"
            >
              <Pencil className="h-4 w-4" />
            </button>
            <button
              onClick={() => setConfirm(true)}
              className="p-1 text-gray-500 hover:text-red-600"
              aria-label="Delete"
            >
              <Trash2 className="h-4 w-4" />
            </button>
          </>
        )}
      </td>
    </tr>
  );
}

// ---------------------------------------------------------------------------------------------

function RuleEditor({
  original,
  initial,
  onClose,
  onSaved,
}: {
  original: string | null;
  initial: Form;
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const [f, setF] = useState<Form>(initial);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [impactBusy, setImpactBusy] = useState(false);
  const [savedId, setSavedId] = useState<string | null>(original);
  const [applyState, setApplyState] = useState<'idle' | 'confirm' | 'busy'>('idle');
  const [applied, setApplied] = useState<string | null>(null);
  const set = <K extends keyof Form>(k: K, v: Form[K]) => {
    setF((p) => ({ ...p, [k]: v }));
    setImpact(null);
  };

  const previewImpact = async () => {
    setImpactBusy(true);
    setErr(null);
    try {
      const res = await api.post('/admin/matching-rules/impact', { rule: fromForm(f) });
      setImpact(res.data);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setImpactBusy(false);
    }
  };

  const save = async () => {
    setSaving(true);
    setErr(null);
    try {
      const rule = fromForm(f);
      if (original)
        await api.put(`/admin/matching-rules/${encodeURIComponent(original)}`, { rule });
      else await api.post('/admin/matching-rules', { rule });
      setSavedId(original || rule.id);
      onSaved(`Saved ${rule.id}. New offers use it from the next generator run.`);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const applyToOrders = async () => {
    if (!savedId) return;
    setApplyState('busy');
    try {
      const res = await api.post(`/admin/matching-rules/${encodeURIComponent(savedId)}/apply`);
      setApplied(
        `${res.data.changed} order(s) changed: ${res.data.moved} moved, ${res.data.held} held.`
      );
      setImpact(null);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setApplyState('idle');
    }
  };

  const undo = async () => {
    if (!savedId) return;
    try {
      const res = await api.post(`/admin/matching-rules/${encodeURIComponent(savedId)}/undo`);
      setApplied(`${res.data.restored} order(s) restored.`);
    } catch (e) {
      setErr(errorText(e));
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4">
      <div className="my-8 w-full max-w-4xl rounded-xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-gray-200 px-6 py-4">
          <h2 className="text-lg font-semibold">{original ? `Edit ${original}` : 'New rule'}</h2>
          <button onClick={onClose} aria-label="Close">
            <X className="h-5 w-5 text-gray-500" />
          </button>
        </div>
        <div className="space-y-5 px-6 py-5">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
            <Field label="Id" hint="Letters, digits . _ : -">
              <input
                className={input}
                value={f.id}
                disabled={!!original}
                onChange={(e) => set('id', e.target.value)}
              />
            </Field>
            <Field label="Name">
              <input
                className={input}
                value={f.name}
                onChange={(e) => set('name', e.target.value)}
              />
            </Field>
            <Field label="Priority" hint="Lower runs first">
              <input
                className={input}
                value={f.priority}
                onChange={(e) => set('priority', e.target.value)}
              />
            </Field>
            <Field label="Active">
              <select
                className={input}
                value={f.active ? 'yes' : 'no'}
                onChange={(e) => set('active', e.target.value === 'yes')}
              >
                <option value="yes">On</option>
                <option value="no">Off</option>
              </select>
            </Field>
          </div>

          <fieldset className="rounded-lg border border-gray-200 p-4">
            <legend className="px-1 text-sm font-semibold text-gray-700">Scope</legend>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
              <Field label="Kind">
                <select
                  className={input}
                  value={f.scopeKind}
                  onChange={(e) => set('scopeKind', e.target.value as Form['scopeKind'])}
                >
                  <option value="ws_code">WS codes</option>
                  <option value="reference">Base reference</option>
                  <option value="brand">Brand</option>
                </select>
              </Field>
              <div className="md:col-span-3">
                <Field
                  label={
                    f.scopeKind === 'ws_code'
                      ? 'WS codes (comma separated)'
                      : f.scopeKind === 'reference'
                        ? 'Base reference'
                        : 'Brand'
                  }
                  hint={
                    f.scopeKind === 'brand'
                      ? '* = every brand'
                      : f.scopeKind === 'reference'
                        ? 'e.g. 5990/1A: covers every variant'
                        : undefined
                  }
                >
                  <input
                    className={input}
                    value={f.scopeValue}
                    onChange={(e) => set('scopeValue', e.target.value)}
                  />
                </Field>
              </div>
            </div>
          </fieldset>

          <fieldset className="rounded-lg border border-gray-200 p-4">
            <legend className="px-1 text-sm font-semibold text-gray-700">
              When (all filled conditions)
            </legend>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <Field label="Any of these words" hint="comma separated">
                <input
                  className={input}
                  value={f.text_any}
                  onChange={(e) => set('text_any', e.target.value)}
                />
              </Field>
              <Field label="All of these words">
                <input
                  className={input}
                  value={f.text_all}
                  onChange={(e) => set('text_all', e.target.value)}
                />
              </Field>
              <Field label="None of these words">
                <input
                  className={input}
                  value={f.text_none}
                  onChange={(e) => set('text_none', e.target.value)}
                />
              </Field>
              <Field label="Year min / max">
                <div className="flex gap-2">
                  <input
                    className={input}
                    value={f.year_min}
                    onChange={(e) => set('year_min', e.target.value)}
                    placeholder="min"
                  />
                  <input
                    className={input}
                    value={f.year_max}
                    onChange={(e) => set('year_max', e.target.value)}
                    placeholder="max"
                  />
                </div>
              </Field>
              <Field label="Price min / max">
                <div className="flex gap-2">
                  <input
                    className={input}
                    value={f.price_min}
                    onChange={(e) => set('price_min', e.target.value)}
                    placeholder="min"
                  />
                  <input
                    className={input}
                    value={f.price_max}
                    onChange={(e) => set('price_max', e.target.value)}
                    placeholder="max"
                  />
                  <select
                    className={`${input} w-24`}
                    value={f.currency}
                    onChange={(e) => set('currency', e.target.value)}
                  >
                    {['USD', 'EUR', 'HKD', 'CHF', 'GBP', 'AED', 'SGD'].map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </div>
              </Field>
              <Field label="Side">
                <select
                  className={input}
                  value={f.side}
                  onChange={(e) => set('side', e.target.value)}
                >
                  <option value="">Both</option>
                  <option value="WTS">WTS</option>
                  <option value="WTB">WTB</option>
                </select>
              </Field>
              <Field label="Group (contains)">
                <input
                  className={input}
                  value={f.group}
                  onChange={(e) => set('group', e.target.value)}
                />
              </Field>
              <Field label="Dealer number">
                <input
                  className={input}
                  value={f.dealer_number}
                  onChange={(e) => set('dealer_number', e.target.value)}
                />
              </Field>
              <Field label="Dealer country" hint="e.g. HK">
                <input
                  className={input}
                  value={f.dealer_country}
                  onChange={(e) => set('dealer_country', e.target.value)}
                />
              </Field>
            </div>
          </fieldset>

          <fieldset className="rounded-lg border border-gray-200 p-4">
            <legend className="px-1 text-sm font-semibold text-gray-700">Then</legend>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <Field label="Action" hint={ACTIONS.find((a) => a.value === f.action)?.help}>
                <select
                  className={input}
                  value={f.action}
                  onChange={(e) => set('action', e.target.value as Action)}
                >
                  {ACTIONS.map((a) => (
                    <option key={a.value} value={a.value}>
                      {a.label}
                    </option>
                  ))}
                </select>
              </Field>
              {f.action === 'assign' && (
                <Field label="Set WS code">
                  <input
                    className={input}
                    value={f.then_ws_code}
                    onChange={(e) => set('then_ws_code', e.target.value)}
                  />
                </Field>
              )}
              {f.action === 'by_price' && (
                <Field
                  label="Tolerance %"
                  hint="Price within this % of exactly one variant's median"
                >
                  <input
                    className={input}
                    value={f.tolerance}
                    onChange={(e) => set('tolerance', e.target.value)}
                  />
                </Field>
              )}
            </div>
          </fieldset>

          <Field label="Note">
            <input className={input} value={f.note} onChange={(e) => set('note', e.target.value)} />
          </Field>

          {err && <div className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{err}</div>}
          {applied && (
            <div className="rounded-lg bg-green-50 px-3 py-2 text-sm text-green-800">{applied}</div>
          )}
          {impact && <ImpactList impact={impact} />}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-gray-200 px-6 py-4">
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => void previewImpact()}
              disabled={impactBusy}
              className="rounded-lg border border-gray-300 px-3 py-2 text-sm hover:bg-gray-50 disabled:opacity-50"
            >
              {impactBusy ? 'Checking orders…' : 'Preview on existing orders'}
            </button>
            {savedId &&
              impact &&
              impact.count > 0 &&
              (applyState === 'confirm' ? (
                <span className="flex items-center gap-2 text-sm">
                  Change {impact.count} order(s)?
                  <button
                    onClick={() => void applyToOrders()}
                    className="rounded-lg bg-amber-600 px-3 py-2 font-medium text-white"
                  >
                    Yes, apply
                  </button>
                  <button onClick={() => setApplyState('idle')} className="text-gray-500">
                    Cancel
                  </button>
                </span>
              ) : (
                <button
                  onClick={() => setApplyState('confirm')}
                  disabled={applyState === 'busy'}
                  className="rounded-lg border border-amber-500 px-3 py-2 text-sm text-amber-700 hover:bg-amber-50 disabled:opacity-50"
                  title="Uses the saved rule"
                >
                  Apply to existing orders
                </button>
              ))}
            {savedId && (
              <button
                onClick={() => void undo()}
                className="rounded-lg px-3 py-2 text-sm text-gray-500 hover:text-gray-800"
              >
                Undo applied changes
              </button>
            )}
          </div>
          <div className="flex gap-2">
            <button
              onClick={onClose}
              className="rounded-lg px-4 py-2 text-sm text-gray-600 hover:bg-gray-100"
            >
              Close
            </button>
            <button
              onClick={() => void save()}
              disabled={saving}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              {saving ? 'Saving…' : 'Save'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------

function ImportModal({
  onClose,
  onApplied,
}: {
  onClose: () => void;
  onApplied: (msg: string) => void;
}) {
  const [content, setContent] = useState('');
  const [fileName, setFileName] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const runPreview = async (text: string) => {
    setBusy(true);
    setErr(null);
    try {
      const res = await api.post('/admin/matching-rules/import/preview', { content: text });
      setPreview(res.data);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    setBusy(true);
    try {
      const res = await api.post('/admin/matching-rules/import/apply', { content });
      const c = res.data.counts;
      onApplied(
        `Import saved: ${c.new} new, ${c.updated} updated, ${c.unchanged} unchanged, ${c.error} skipped with errors.`
      );
    } catch (e) {
      setErr(errorText(e));
      setBusy(false);
    }
  };

  const c = preview?.counts;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4">
      <div className="my-8 w-full max-w-3xl rounded-xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-gray-200 px-6 py-4">
          <h2 className="text-lg font-semibold">Import matching rules (JSONL)</h2>
          <button onClick={onClose} aria-label="Close">
            <X className="h-5 w-5 text-gray-500" />
          </button>
        </div>
        <div className="space-y-4 px-6 py-5">
          <p className="text-sm text-gray-600">
            One rule per line. A new id creates a rule, an existing id updates it; the same file
            twice changes nothing.
            <code className="mx-1">"active": false</code> switches a rule off. Deleting is only
            possible on the page.
          </p>
          <div className="flex items-center gap-3">
            <input
              ref={fileRef}
              type="file"
              accept=".jsonl,.json,.txt"
              className="hidden"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                const text = await file.text();
                setFileName(file.name);
                setContent(text);
                void runPreview(text);
              }}
            />
            <button
              onClick={() => fileRef.current?.click()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 px-3 py-2 text-sm hover:bg-gray-50"
            >
              <Upload className="h-4 w-4" /> Choose file
            </button>
            <span className="text-sm text-gray-500">{fileName || 'or paste below'}</span>
          </div>
          <textarea
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              setPreview(null);
            }}
            rows={8}
            className={`${input} font-mono text-xs`}
            placeholder='{"id":"ap-15416ce-not-cd","active":true,"priority":10,"scope":{"ws_code":["15416CD"]},"when":{"text_any":["15416ce"]},"then":{"action":"forbid"}}'
          />
          {err && <div className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{err}</div>}
          {c && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-3 text-sm">
                <span className="rounded bg-green-50 px-2 py-1 text-green-700">{c.new} new</span>
                <span className="rounded bg-indigo-50 px-2 py-1 text-indigo-700">
                  {c.updated} updated
                </span>
                <span className="rounded bg-gray-100 px-2 py-1 text-gray-600">
                  {c.unchanged} unchanged
                </span>
                <span className="rounded bg-red-50 px-2 py-1 text-red-700">
                  {c.error} with errors
                </span>
              </div>
              {c.error > 0 && (
                <div className="max-h-56 overflow-auto rounded border border-red-100">
                  <table className="min-w-full text-xs">
                    <tbody>
                      {preview!.lines
                        .filter((l) => l.status === 'error')
                        .map((l) => (
                          <tr key={l.line} className="border-t border-red-50 align-top">
                            <td className="px-2 py-1 whitespace-nowrap text-gray-500">
                              Line {l.line}
                            </td>
                            <td className="px-2 py-1 whitespace-nowrap">{l.id || '–'}</td>
                            <td className="px-2 py-1 text-red-700">
                              {(l.errors || []).join('; ')}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
        <div className="flex justify-end gap-2 border-t border-gray-200 px-6 py-4">
          <button
            onClick={onClose}
            className="rounded-lg px-4 py-2 text-sm text-gray-600 hover:bg-gray-100"
          >
            Cancel
          </button>
          {!preview ? (
            <button
              onClick={() => void runPreview(content)}
              disabled={busy || !content.trim()}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              {busy ? 'Checking…' : 'Preview'}
            </button>
          ) : (
            <button
              onClick={() => void apply()}
              disabled={busy || (c!.new === 0 && c!.updated === 0)}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              {busy ? 'Saving…' : `Save ${c!.new + c!.updated} rule(s)`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------

function TestBox() {
  const [text, setText] = useState('');
  const [year, setYear] = useState('');
  const [price, setPrice] = useState('');
  const [currency, setCurrency] = useState('HKD');
  const [side, setSide] = useState('WTS');
  const [aiCode, setAiCode] = useState('');
  const [result, setResult] = useState<TestResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      const res = await api.post('/admin/matching-rules/test', {
        text,
        year: num(year) ?? null,
        price: num(price) ?? null,
        currency: price.trim() ? currency : null,
        side,
        ws_code: aiCode.trim() || null,
      });
      setResult(res.data);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const r = result?.result;
  return (
    <div className="rounded-xl border border-gray-200 bg-white p-4">
      <div className="mb-3 flex items-center gap-2">
        <FlaskConical className="h-4 w-4 text-indigo-600" />
        <h2 className="text-sm font-semibold text-gray-800">Test a chat line</h2>
      </div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={2}
          placeholder="WTS 5990/1A 2023 full set 1.25M"
          className={`${input} md:col-span-5`}
        />
        <input
          className={`${input} md:col-span-1`}
          value={year}
          onChange={(e) => setYear(e.target.value)}
          placeholder="Year"
        />
        <input
          className={`${input} md:col-span-2`}
          value={price}
          onChange={(e) => setPrice(e.target.value)}
          placeholder="Price"
        />
        <select
          className={`${input} md:col-span-1`}
          value={currency}
          onChange={(e) => setCurrency(e.target.value)}
        >
          {['HKD', 'USD', 'EUR', 'CHF', 'GBP', 'AED', 'SGD'].map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <select
          className={`${input} md:col-span-1`}
          value={side}
          onChange={(e) => setSide(e.target.value)}
        >
          <option>WTS</option>
          <option>WTB</option>
        </select>
        <button
          onClick={() => void run()}
          disabled={busy || !text.trim()}
          className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-50 md:col-span-2"
        >
          {busy ? 'Testing…' : 'Test'}
        </button>
      </div>
      <input
        className={`${input} mt-2 max-w-xs`}
        value={aiCode}
        onChange={(e) => setAiCode(e.target.value)}
        placeholder="Optional: WS code the AI picked"
      />
      {err && <div className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{err}</div>}
      {r && result && (
        <div className="mt-3 rounded-lg bg-gray-50 px-4 py-3 text-sm">
          <div>
            Text match:{' '}
            <strong>{result.text_match || (result.candidates.length ? 'several' : 'none')}</strong>
            {result.candidates.length > 1 && (
              <span className="text-gray-500"> ({result.candidates.join(', ')})</span>
            )}
            {result.year != null && <span className="text-gray-500"> · year {result.year}</span>}
          </div>
          <div className="mt-1">
            Result:{' '}
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium ${ACTION_STYLE[(r.action as Action) || 'review'] || 'bg-gray-100'}`}
            >
              {r.action === 'keep' ? 'matched' : r.action}
            </span>{' '}
            {r.ws_code && <strong>{r.ws_code}</strong>}
            {r.rule_id && <span className="text-gray-600"> · rule {r.rule_id}</span>}
          </div>
          {r.reason && <div className="mt-1 text-gray-600">{r.reason}</div>}
        </div>
      )}
    </div>
  );
}

import { useEffect, useMemo, useState } from 'react';
import { ChevronRight, Plus } from 'lucide-react';

import { PrimaryButton, Segmented, inputClass } from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import { SUPPORTED_CURRENCIES } from '@/lib/market/format';
import { cn } from '@/lib/utils';

import { ALL_COUNTRIES, MAIN_LOCATIONS } from './countries';
import { Modal } from './Modal';
import {
  type AlertCondition,
  type AlertDraft,
  type AlertType,
  type WatchAlert,
  type YearMode,
  alertSubtitle,
  alertTitle,
  defaultDraft,
  deleteAlert,
  draftFromAlert,
  saveAlert,
} from './alertModel';

const MONTH_NAMES = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];
const field = 'h-11 rounded-xl border border-ws-border bg-white px-3 text-[15px] text-ws-text';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="border-t border-ws-border py-4 first:border-t-0">
      <p className="mb-2 text-[14px] font-semibold text-ws-grey">{label}</p>
      {children}
    </div>
  );
}

/** Alerts dialog: list of this watch's alerts (grouped WTS / WTB) and the new / edit form. */
export function AlertsModal({
  open,
  onClose,
  wsCode,
  alerts,
  start,
  onChanged,
}: {
  open: boolean;
  onClose: () => void;
  wsCode: string;
  alerts: WatchAlert[];
  start: 'list' | 'new';
  onChanged: () => Promise<void> | void;
}) {
  const { currency } = useCurrency();
  const [mode, setMode] = useState<'list' | 'form'>('list');
  const [editing, setEditing] = useState<WatchAlert | null>(null);
  const [draft, setDraft] = useState<AlertDraft>(() => defaultDraft(wsCode, 'wts', currency));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [locSearch, setLocSearch] = useState('');

  const openForm = (alert: WatchAlert | null, type: AlertType = 'wts') => {
    setEditing(alert);
    setDraft(alert ? draftFromAlert(alert) : defaultDraft(wsCode, type, currency));
    setBusy(false);
    setError(null);
    setLocSearch('');
    setMode('form');
  };

  useEffect(() => {
    if (!open) return;
    if (start === 'list') {
      setMode('list');
      setEditing(null);
    } else {
      openForm(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const grouped = useMemo(
    () => ({
      wts: alerts.filter((a) => a.alert_type === 'wts'),
      wtb: alerts.filter((a) => a.alert_type === 'wtb'),
    }),
    [alerts]
  );
  const update = (patch: Partial<AlertDraft>) => setDraft((p) => ({ ...p, ...patch }));
  const years = useMemo(() => {
    const y = new Date().getFullYear();
    return Array.from({ length: 14 }, (_, i) => y + 1 - i);
  }, []);

  const toggleLocation = (code: string) =>
    update({
      locations: draft.locations.includes(code)
        ? draft.locations.filter((c) => c !== code)
        : [...draft.locations, code],
    });

  const handleSave = async () => {
    setBusy(true);
    setError(null);
    try {
      await saveAlert(draft, editing?.id);
      await onChanged();
      onClose();
    } catch {
      setBusy(false);
      setError('Could not save the alert. Please try again.');
    }
  };

  const handleDelete = async (alert: WatchAlert) => {
    if (!window.confirm('Delete this alert?')) return;
    setBusy(true);
    setError(null);
    try {
      await deleteAlert(alert.id);
      await onChanged();
      setBusy(false);
      const remaining = alerts.filter((a) => a.id !== alert.id).length;
      if (remaining === 0) onClose();
      else {
        setEditing(null);
        setMode('list');
      }
    } catch {
      setBusy(false);
      setError('Could not delete the alert. Please try again.');
    }
  };

  const countryMatches = locSearch.trim()
    ? ALL_COUNTRIES.filter((c) => c.name.toLowerCase().includes(locSearch.trim().toLowerCase()))
    : [];
  const priceOn = draft.price_mode !== 'any' && draft.price_amount !== null;

  const list = (
    <div>
      {(['wts', 'wtb'] as const).map(
        (type) =>
          grouped[type].length > 0 && (
            <div key={type} className="mb-4">
              <p className="mb-1.5 ml-1 text-[13px] font-semibold text-ws-grey">
                {type.toUpperCase()}
              </p>
              <div className="overflow-hidden rounded-2xl border border-ws-border">
                {grouped[type].map((a, i) => (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => openForm(a)}
                    className={cn(
                      'flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-ws-fill',
                      i > 0 && 'border-t border-ws-border'
                    )}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-semibold text-ws-text">
                        {alertTitle(a)}
                      </span>
                      <span className="block truncate text-[13px] text-ws-grey">
                        {alertSubtitle(a)}
                      </span>
                    </span>
                    <ChevronRight className="h-4 w-4 text-ws-grey-light" />
                  </button>
                ))}
              </div>
            </div>
          )
      )}
    </div>
  );

  const form = (
    <div>
      <Segmented<AlertType>
        className="mb-2 flex w-full"
        size="sm"
        value={draft.alert_type}
        options={[
          { value: 'wts', label: 'WTS' },
          { value: 'wtb', label: 'WTB' },
        ]}
        onChange={(t) => update({ alert_type: t, price_mode: 'any', price_amount: null })}
      />
      <Row label="Year">
        <div className="flex flex-wrap gap-2">
          <select
            aria-label="Year mode"
            className={field}
            value={draft.year_mode}
            onChange={(e) => {
              const m = e.target.value as YearMode;
              update({
                year_mode: m,
                year: m === 'any' ? null : (draft.year ?? years[1]),
                month: m === 'any' ? null : draft.month,
              });
            }}
          >
            <option value="any">Any</option>
            <option value="newer">Newer than (and incl.)</option>
            <option value="exactly">Exactly</option>
            <option value="older">Older than</option>
          </select>
          {draft.year_mode !== 'any' && (
            <>
              <select
                aria-label="Year"
                className={field}
                value={draft.year ?? ''}
                onChange={(e) => update({ year: Number(e.target.value) })}
              >
                {years.map((y) => (
                  <option key={y} value={y}>
                    {y}
                  </option>
                ))}
              </select>
              <select
                aria-label="Month"
                className={field}
                value={draft.month ?? ''}
                onChange={(e) => update({ month: e.target.value ? Number(e.target.value) : null })}
              >
                <option value="">Any month</option>
                {MONTH_NAMES.map((m, i) => (
                  <option key={m} value={i + 1}>
                    {m}
                  </option>
                ))}
              </select>
            </>
          )}
        </div>
      </Row>
      <Row label="Condition">
        <Segmented<AlertCondition>
          className="flex w-full"
          size="sm"
          value={draft.condition}
          options={[
            { value: 'any', label: 'Any' },
            { value: 'unworn', label: 'Only unworn' },
            { value: 'used', label: 'Only used' },
          ]}
          onChange={(condition) => update({ condition })}
        />
      </Row>
      <Row label="Location">
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => update({ locations: [] })}
            className={cn(
              'h-9 rounded-full border px-3.5 text-[14px] font-semibold',
              draft.locations.length === 0
                ? 'border-ws-text bg-ws-text text-white'
                : 'border-ws-border bg-white text-ws-text'
            )}
          >
            Worldwide
          </button>
          {[
            ...MAIN_LOCATIONS,
            ...draft.locations
              .filter((c) => !MAIN_LOCATIONS.some((m) => m.code === c))
              .map((c) => ({ code: c, name: ALL_COUNTRIES.find((x) => x.code === c)?.name ?? c })),
          ].map((loc) => {
            const on = draft.locations.includes(loc.code);
            return (
              <button
                key={loc.code}
                type="button"
                onClick={() => toggleLocation(loc.code)}
                className={cn(
                  'h-9 rounded-full border px-3.5 text-[14px] font-semibold',
                  on
                    ? 'border-ws-text bg-ws-text text-white'
                    : 'border-ws-border bg-white text-ws-text'
                )}
              >
                {loc.name}
              </button>
            );
          })}
        </div>
        <input
          className={cn(inputClass, 'mt-3 h-11 text-[15px]')}
          placeholder="Search country…"
          value={locSearch}
          onChange={(e) => setLocSearch(e.target.value)}
        />
        {countryMatches.length > 0 && (
          <div className="mt-2 max-h-40 overflow-y-auto rounded-xl border border-ws-border">
            {countryMatches.map((c) => (
              <button
                key={c.code}
                type="button"
                onClick={() => {
                  toggleLocation(c.code);
                  setLocSearch('');
                }}
                className="flex w-full items-center justify-between px-3 py-2 text-left text-[15px] hover:bg-ws-fill"
              >
                {c.name}
                {draft.locations.includes(c.code) && <span className="text-ws-blue">Selected</span>}
              </button>
            ))}
          </div>
        )}
      </Row>
      <Row label={draft.alert_type === 'wts' ? 'Target price (max)' : 'Target price (min)'}>
        <label className="mb-3 flex cursor-pointer items-center gap-2 text-[15px] text-ws-text">
          <input
            type="checkbox"
            checked={priceOn}
            onChange={(e) =>
              update({
                price_mode: e.target.checked ? (draft.alert_type === 'wts' ? 'max' : 'min') : 'any',
                price_amount: e.target.checked ? (draft.price_amount ?? 0) : null,
              })
            }
          />
          {draft.alert_type === 'wts' ? 'Only up to a price' : 'Only from a price'}
        </label>
        {priceOn && (
          <div className="flex gap-2">
            <input
              inputMode="numeric"
              aria-label="Amount"
              className={cn(field, 'min-w-0 flex-1')}
              value={draft.price_amount ? String(draft.price_amount) : ''}
              onChange={(e) => {
                const n = parseInt(e.target.value.replace(/[^0-9]/g, ''), 10);
                update({ price_amount: Number.isFinite(n) ? n : 0 });
              }}
            />
            <select
              aria-label="Currency"
              className={field}
              value={draft.currency}
              onChange={(e) => update({ currency: e.target.value })}
            >
              {SUPPORTED_CURRENCIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        )}
      </Row>
      {error && <p className="mt-2 text-[14px] text-ws-red-text">{error}</p>}
    </div>
  );

  const footer =
    mode === 'list' ? (
      <PrimaryButton className="w-full" onClick={() => openForm(null)}>
        <Plus className="h-4 w-4" /> New alert
      </PrimaryButton>
    ) : (
      <div>
        <PrimaryButton className="w-full" disabled={busy} onClick={handleSave}>
          {editing ? 'Save changes' : 'Save alert'}
        </PrimaryButton>
        {editing && (
          <button
            type="button"
            disabled={busy}
            onClick={() => handleDelete(editing)}
            className="mt-3 w-full text-center text-[15px] font-semibold text-ws-red-text"
          >
            Delete alert
          </button>
        )}
      </div>
    );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={mode === 'list' ? 'Alerts' : editing ? 'Edit alert' : 'New alert'}
      footer={footer}
    >
      {mode === 'list' ? list : form}
    </Modal>
  );
}

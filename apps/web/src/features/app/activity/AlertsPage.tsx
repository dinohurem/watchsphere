import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Bell, ChevronRight, Plus, X } from 'lucide-react';

import {
  Card,
  CURRENCY_OPTIONS,
  EmptyState,
  inputClass,
  PageHeader,
  Pill,
  PrimaryButton,
  Segmented,
  SelectChip,
  Skeleton,
} from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import { cn } from '@/lib/utils';

import {
  MAIN_LOCATIONS,
  OTHER_COUNTRIES,
  alertSubtitle,
  alertTitle,
  countryNameFor,
  defaultDraft,
  deleteAlert,
  draftFromAlert,
  fetchAllAlerts,
  saveAlert,
  type AlertCondition,
  type AlertDraft,
  type AlertType,
  type WatchAlert,
  type YearMode,
} from './alertModel';

const YEAR_MODES: { value: YearMode; label: string }[] = [
  { value: 'any', label: 'Any' },
  { value: 'newer', label: 'Newer than' },
  { value: 'exactly', label: 'Exactly' },
  { value: 'older', label: 'Older than' },
];

const CONDITIONS: { value: AlertCondition; label: string }[] = [
  { value: 'any', label: 'Any' },
  { value: 'unworn', label: 'Only unworn' },
  { value: 'used', label: 'Only used' },
];

const CURRENT_YEAR = new Date().getFullYear();
const YEARS = Array.from({ length: CURRENT_YEAR + 1 - 1990 }, (_, i) => CURRENT_YEAR + 1 - i);

const selectClass = cn(inputClass, 'h-11 bg-white');

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="mb-5">
      <p className="mb-2 text-[14px] font-semibold text-ws-text">{label}</p>
      {children}
    </div>
  );
}

function AlertEditor({
  alert,
  onClose,
  onChanged,
}: {
  /** null = new alert (asks for the WS code). */
  alert: WatchAlert | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { currency } = useCurrency();
  const [draft, setDraft] = useState<AlertDraft>(() =>
    alert ? draftFromAlert(alert) : defaultDraft('', 'wts', currency)
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [priceText, setPriceText] = useState(
    alert?.price_amount != null && alert.price_mode !== 'any' ? String(alert.price_amount) : ''
  );

  const update = (patch: Partial<AlertDraft>) => setDraft((prev) => ({ ...prev, ...patch }));

  const toggleLocation = (code: string) =>
    update({
      locations: draft.locations.includes(code)
        ? draft.locations.filter((c) => c !== code)
        : [...draft.locations, code],
    });

  const setPrice = (text: string) => {
    setPriceText(text);
    const n = parseFloat(text.replace(',', '.'));
    const ok = Number.isFinite(n) && n > 0;
    update({
      price_mode: ok ? (draft.alert_type === 'wts' ? 'max' : 'min') : 'any',
      price_amount: ok ? n : null,
    });
  };

  const save = async () => {
    if (!alert && !draft.ws_code.trim()) {
      setError('Enter the WS code of the watch.');
      return;
    }
    if (draft.year_mode !== 'any' && draft.year === null) {
      setError('Pick a year.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await saveAlert({ ...draft, ws_code: draft.ws_code.trim() }, alert?.id);
      await onChanged();
      onClose();
    } catch (e) {
      const status = (e as { response?: { status?: number } })?.response?.status;
      setError(
        status === 404
          ? 'No watch found with that WS code.'
          : 'Could not save the alert. Please try again.'
      );
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!alert) return;
    setBusy(true);
    try {
      await deleteAlert(alert.id);
      await onChanged();
      onClose();
    } catch {
      setError('Could not delete the alert. Please try again.');
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-0 sm:items-center sm:p-6"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={alert ? 'Edit alert' : 'New alert'}
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-[92vh] w-full max-w-[520px] flex-col rounded-t-3xl bg-white sm:rounded-3xl"
      >
        <div className="flex items-center justify-between px-6 pb-2 pt-5">
          <h2 className="text-[20px] font-bold text-ws-text">
            {alert ? 'Edit alert' : 'New alert'}
          </h2>
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="flex h-9 w-9 items-center justify-center rounded-full hover:bg-ws-fill"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="overflow-y-auto px-6 pb-2 pt-3">
          {alert ? (
            <p className="mb-4 text-[14px] text-ws-grey">
              {[alert.brand, alert.ws_code || alert.reference].filter(Boolean).join(' ')}
            </p>
          ) : (
            <Field label="WS code">
              <input
                className={inputClass}
                placeholder="e.g. WS-12345"
                value={draft.ws_code}
                onChange={(e) => update({ ws_code: e.target.value })}
                autoFocus
              />
            </Field>
          )}

          <Segmented<AlertType>
            className="mb-5 w-full"
            value={draft.alert_type}
            onChange={(type) => {
              if (type === draft.alert_type) return;
              // The price rule means something different per type; start from its default.
              setPriceText('');
              update({ alert_type: type, price_mode: 'any', price_amount: null });
            }}
            options={[
              { value: 'wts', label: 'WTS' },
              { value: 'wtb', label: 'WTB' },
            ]}
          />

          <Field label="Year">
            <div className="flex flex-wrap gap-2">
              <select
                aria-label="Year rule"
                className={cn(selectClass, 'w-auto min-w-[140px] flex-1')}
                value={draft.year_mode}
                onChange={(e) => {
                  const mode = e.target.value as YearMode;
                  update(
                    mode === 'any'
                      ? { year_mode: mode, year: null, month: null }
                      : { year_mode: mode, year: draft.year ?? CURRENT_YEAR }
                  );
                }}
              >
                {YEAR_MODES.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
              {draft.year_mode !== 'any' && (
                <>
                  <select
                    aria-label="Year"
                    className={cn(selectClass, 'w-auto flex-1')}
                    value={draft.year ?? CURRENT_YEAR}
                    onChange={(e) => update({ year: Number(e.target.value) })}
                  >
                    {YEARS.map((y) => (
                      <option key={y} value={y}>
                        {y}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="Month"
                    className={cn(selectClass, 'w-auto flex-1')}
                    value={draft.month ?? 0}
                    onChange={(e) => update({ month: Number(e.target.value) || null })}
                  >
                    <option value={0}>Any month</option>
                    {Array.from({ length: 12 }, (_, i) => (
                      <option key={i} value={i + 1}>
                        {String(i + 1).padStart(2, '0')}
                      </option>
                    ))}
                  </select>
                </>
              )}
            </div>
          </Field>

          <Field label="Condition">
            <Segmented<AlertCondition>
              size="sm"
              className="w-full"
              value={draft.condition}
              onChange={(condition) => update({ condition })}
              options={CONDITIONS}
            />
          </Field>

          <Field label={draft.locations.length ? 'Location' : 'Location (worldwide)'}>
            <div className="flex flex-wrap gap-2">
              {MAIN_LOCATIONS.map((code) => {
                const on = draft.locations.includes(code);
                return (
                  <button
                    key={code}
                    type="button"
                    onClick={() => toggleLocation(code)}
                    className={cn(
                      'rounded-full border px-3.5 py-1.5 text-[14px] font-semibold transition',
                      on
                        ? 'border-ws-black bg-ws-black text-white'
                        : 'border-ws-border bg-white text-ws-text hover:bg-ws-fill'
                    )}
                  >
                    {countryNameFor(code)}
                  </button>
                );
              })}
              {draft.locations
                .filter((c) => !MAIN_LOCATIONS.includes(c))
                .map((code) => (
                  <button
                    key={code}
                    type="button"
                    onClick={() => toggleLocation(code)}
                    className="inline-flex items-center gap-1 rounded-full border border-ws-black bg-ws-black px-3.5 py-1.5 text-[14px] font-semibold text-white"
                  >
                    {countryNameFor(code)}
                    <X className="h-3.5 w-3.5" />
                  </button>
                ))}
            </div>
            <select
              aria-label="Add country"
              className={cn(selectClass, 'mt-3')}
              value=""
              onChange={(e) => {
                const code = e.target.value;
                if (code && !draft.locations.includes(code)) toggleLocation(code);
              }}
            >
              <option value="">Add another country…</option>
              {OTHER_COUNTRIES.filter((c) => !draft.locations.includes(c.code)).map((c) => (
                <option key={c.code} value={c.code}>
                  {c.name}
                </option>
              ))}
            </select>
          </Field>

          <Field
            label={
              draft.alert_type === 'wts'
                ? 'Maximum price (optional)'
                : 'Target price from (optional)'
            }
          >
            <div className="flex items-center gap-2">
              <input
                className={cn(inputClass, 'h-11 flex-1')}
                inputMode="decimal"
                placeholder={draft.alert_type === 'wts' ? 'Any price' : 'Every WTB'}
                value={priceText}
                onChange={(e) => setPrice(e.target.value)}
              />
              <SelectChip
                variant="outlined"
                value={draft.currency as (typeof CURRENCY_OPTIONS)[number]['value']}
                options={CURRENCY_OPTIONS}
                onChange={(c) => update({ currency: c })}
                ariaLabel="Currency"
              />
            </div>
          </Field>

          {error && <p className="mb-3 text-[14px] text-ws-red-text">{error}</p>}
        </div>

        <div className="border-t border-ws-border px-6 pb-5 pt-4">
          <PrimaryButton className="w-full" onClick={save} disabled={busy}>
            {busy ? 'Saving…' : alert ? 'Save changes' : 'Save alert'}
          </PrimaryButton>
          {alert &&
            (confirmDelete ? (
              <div className="mt-3 flex items-center justify-center gap-4 text-[15px]">
                <span className="text-ws-grey">Delete this alert?</span>
                <button
                  type="button"
                  onClick={remove}
                  disabled={busy}
                  className="font-semibold text-ws-red-text"
                >
                  Delete
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDelete(false)}
                  className="font-semibold"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                disabled={busy}
                className="mt-3 w-full text-center text-[16px] font-semibold text-ws-red-text"
              >
                Delete alert
              </button>
            ))}
        </div>
      </div>
    </div>
  );
}

export function AlertsPage() {
  const [alerts, setAlerts] = useState<WatchAlert[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(false);
  const [editor, setEditor] = useState<{ alert: WatchAlert | null } | null>(null);

  const load = useCallback(async () => {
    try {
      setAlerts(await fetchAllAlerts());
      setError(false);
    } catch {
      setError(true);
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const groups = useMemo(() => {
    const map = new Map<string, { header: string; items: WatchAlert[] }>();
    alerts.forEach((alert) => {
      if (!map.has(alert.ws_code)) {
        const name = [alert.brand, alert.ws_code || alert.reference].filter(Boolean).join(' ');
        map.set(alert.ws_code, { header: name.toUpperCase(), items: [] });
      }
      map.get(alert.ws_code)!.items.push(alert);
    });
    return Array.from(map.entries()).map(([wsCode, g]) => ({ wsCode, ...g }));
  }, [alerts]);

  return (
    <div className="mx-auto w-full max-w-[900px]">
      <PageHeader
        title="My alerts"
        back="/app/activity"
        subtitle="Get notified about new WTS or WTB listings"
        actions={
          <PrimaryButton
            className="h-11 px-4 text-[15px]"
            onClick={() => setEditor({ alert: null })}
          >
            <Plus className="h-4 w-4" />
            <span className="hidden sm:inline">New alert</span>
          </PrimaryButton>
        }
      />

      {!loaded ? (
        <div className="space-y-5">
          {[0, 1].map((i) => (
            <div key={i}>
              <Skeleton className="mb-2 h-3 w-40" />
              <Skeleton className="h-28 rounded-2xl" />
            </div>
          ))}
        </div>
      ) : error && alerts.length === 0 ? (
        <Card>
          <EmptyState title="Could not load alerts" text="Check your connection and try again." />
        </Card>
      ) : groups.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Bell className="h-6 w-6" />}
            title="No alerts yet"
            text="Tap the bell on a watch, or create an alert with its WS code."
            action={
              <PrimaryButton onClick={() => setEditor({ alert: null })}>New alert</PrimaryButton>
            }
          />
        </Card>
      ) : (
        groups.map((group) => (
          <section key={group.wsCode} className="mb-5">
            <h2 className="mb-2 px-1 text-[12px] font-semibold tracking-wide text-ws-grey">
              <Link
                to={`/app/market/${encodeURIComponent(group.wsCode)}`}
                className="hover:underline"
              >
                {group.header}
              </Link>
            </h2>
            <Card className="overflow-hidden">
              {group.items.map((alert) => (
                <button
                  key={alert.id}
                  type="button"
                  onClick={() => setEditor({ alert })}
                  className="flex w-full items-center gap-3 border-b border-ws-border px-4 py-3.5 text-left last:border-b-0 hover:bg-ws-fill/50"
                >
                  <Pill tone={alert.alert_type} size="xs">
                    {alert.alert_type.toUpperCase()}
                  </Pill>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[15px] font-semibold text-ws-text">
                      {alertTitle(alert)}
                    </p>
                    <p className="truncate text-[13px] text-ws-grey">{alertSubtitle(alert)}</p>
                  </div>
                  <ChevronRight className="h-4 w-4 shrink-0 text-ws-grey" />
                </button>
              ))}
            </Card>
          </section>
        ))
      )}

      {editor && (
        <AlertEditor alert={editor.alert} onClose={() => setEditor(null)} onChanged={load} />
      )}
    </div>
  );
}

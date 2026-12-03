/** Watch alerts: model, labels and API calls (port of mobile components/alerts/alertModel.ts). */
import { formatPrice } from '@/lib/market/format';
import { api } from '@/services/api';

import { ALL_COUNTRIES } from './countries';

export type AlertType = 'wts' | 'wtb';
export type YearMode = 'any' | 'newer' | 'exactly' | 'older';
export type AlertCondition = 'any' | 'unworn' | 'used';
export type PriceMode = 'any' | 'max' | 'min';

export interface WatchAlert {
  id: string;
  ws_code: string;
  alert_type: AlertType;
  year_mode: YearMode;
  year: number | null;
  month: number | null;
  condition: AlertCondition;
  /** ISO country codes; "EU" allowed; empty = worldwide. */
  locations: string[];
  price_mode: PriceMode;
  price_amount: number | null;
  currency: string;
}

export type AlertDraft = Omit<WatchAlert, 'id'>;

export function defaultDraft(wsCode: string, type: AlertType, currency: string): AlertDraft {
  return {
    ws_code: wsCode,
    alert_type: type,
    year_mode: 'any',
    year: null,
    month: null,
    condition: 'any',
    locations: [],
    price_mode: 'any',
    price_amount: null,
    currency,
  };
}

export function draftFromAlert(a: WatchAlert): AlertDraft {
  return {
    ws_code: a.ws_code,
    alert_type: a.alert_type,
    year_mode: a.year_mode || 'any',
    year: a.year ?? null,
    month: a.month ?? null,
    condition: a.condition || 'any',
    locations: a.locations || [],
    price_mode: a.price_mode || 'any',
    price_amount: a.price_amount ?? null,
    currency: a.currency || 'EUR',
  };
}

/** Drops values that do not apply to the chosen modes before saving. */
export function payloadFromDraft(draft: AlertDraft): AlertDraft {
  const yearSet = draft.year_mode !== 'any' && draft.year !== null;
  const priceMode: PriceMode =
    draft.price_mode === 'any' || draft.price_amount === null || !(draft.price_amount > 0)
      ? 'any'
      : draft.alert_type === 'wts'
        ? 'max'
        : 'min';
  return {
    ...draft,
    year_mode: yearSet ? draft.year_mode : 'any',
    year: yearSet ? draft.year : null,
    month: yearSet ? draft.month : null,
    price_mode: priceMode,
    price_amount: priceMode === 'any' ? null : draft.price_amount,
  };
}

function yearText(year: number, month: number | null): string {
  return month ? `${String(month).padStart(2, '0')}/${year}` : String(year);
}

export function yearValueLabel(d: Pick<AlertDraft, 'year_mode' | 'year' | 'month'>): string {
  if (d.year_mode === 'any' || d.year === null) return 'Any';
  const text = yearText(d.year, d.month);
  if (d.year_mode === 'newer') return `${text}+`;
  if (d.year_mode === 'older') return `Older than ${text}`;
  return text;
}

export function conditionValueLabel(c: AlertCondition): string {
  return c === 'unworn' ? 'Only unworn' : c === 'used' ? 'Only used' : 'Any';
}

const LOCATION_NAMES: Record<string, string> = {
  EU: 'EU',
  HK: 'Hong Kong',
  AE: 'UAE',
  GB: 'UK',
  US: 'US',
  CH: 'Switzerland',
  CN: 'China',
};

export function locationValueLabel(locations: string[]): string {
  if (!locations || locations.length === 0) return 'Worldwide';
  return locations
    .map((c) => LOCATION_NAMES[c] || ALL_COUNTRIES.find((x) => x.code === c)?.name || c)
    .join(', ');
}

export function priceValueLabel(
  d: Pick<AlertDraft, 'alert_type' | 'price_mode' | 'price_amount' | 'currency'>
): string {
  const set = d.price_mode !== 'any' && d.price_amount !== null && d.price_amount > 0;
  if (d.alert_type === 'wtb') {
    return set ? `Target ≥ ${formatPrice(d.price_amount, d.currency)}` : 'Every WTB';
  }
  return set ? `Up to ${formatPrice(d.price_amount, d.currency)}` : 'Any price';
}

export function alertTitle(a: AlertDraft): string {
  const year = yearValueLabel(a);
  const cond = conditionValueLabel(a.condition);
  return `${year === 'Any' ? 'Any year' : year} · ${cond === 'Any' ? 'Any condition' : cond}`;
}

export function alertSubtitle(a: AlertDraft): string {
  return `${locationValueLabel(a.locations)} · ${priceValueLabel(a)}`;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function normalise(raw: any): WatchAlert | null {
  const id = raw?.id || raw?._id;
  if (!id || !raw?.ws_code) return null;
  return {
    id,
    ws_code: raw.ws_code,
    alert_type: raw.alert_type === 'wtb' ? 'wtb' : 'wts',
    year_mode: raw.year_mode || 'any',
    year: raw.year ?? null,
    month: raw.month ?? null,
    condition: raw.condition || 'any',
    // The server stores the UK as "UK"; the pickers use ISO "GB".
    locations: Array.isArray(raw.locations)
      ? raw.locations.map((c: string) => (String(c).toUpperCase() === 'UK' ? 'GB' : c))
      : [],
    price_mode: raw.price_mode || 'any',
    price_amount: raw.price_amount ?? null,
    currency: raw.currency || 'EUR',
  };
}

/** GET /watch-alerts/{ws_code} */
export async function fetchAlertsForWatch(wsCode: string): Promise<WatchAlert[]> {
  const res = await api.get(`/watch-alerts/${encodeURIComponent(wsCode)}`);
  const list = Array.isArray(res.data)
    ? res.data
    : res.data && typeof res.data === 'object'
      ? [res.data]
      : [];
  return list.map(normalise).filter((a: WatchAlert | null): a is WatchAlert => a !== null);
}

/** POST /watch-alerts or PUT /watch-alerts/{id} */
export async function saveAlert(draft: AlertDraft, id?: string | null): Promise<void> {
  const payload = payloadFromDraft(draft);
  if (id) await api.put(`/watch-alerts/${encodeURIComponent(id)}`, payload);
  else await api.post('/watch-alerts', payload);
}

/** DELETE /watch-alerts/{id} */
export async function deleteAlert(id: string): Promise<void> {
  await api.delete(`/watch-alerts/${encodeURIComponent(id)}`);
}

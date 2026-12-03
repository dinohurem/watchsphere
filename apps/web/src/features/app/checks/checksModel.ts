/**
 * Checks data layer for the web app. Mirrors apps/mobile/src/components/checks/checksModel.ts
 * (same endpoints, params and result-state logic).
 */
import { api } from '@/services/api';
import { DIAL_COUNTRIES, type DialCountry } from '@/features/admin/components/checks/countries';

export type SerialReportType = 'stolen' | 'counterfeit' | 'frankenstein' | 'fake_papers';

export interface SerialMatch {
  id: string;
  type: SerialReportType;
  brand: string | null;
  model: string | null;
  reference: string | null;
  reported_at: string | null;
  location: string | null;
}

export interface SerialCheckResult {
  serial: string;
  serial_normalized: string;
  checked_at: string;
  matches: SerialMatch[];
}

export interface SerialReportDetail {
  id: string;
  type: SerialReportType;
  brand: string | null;
  model: string | null;
  reference: string | null;
  serial: string;
  how_stolen: string | null;
  how_stolen_label: string | null;
  date_of_incident: string | null;
  location: string | null;
  details: string | null;
  reported_at: string | null;
}

export type PhoneState = 'verified' | 'scammer' | 'none';

export interface PhoneCheckResult {
  e164: string;
  state: PhoneState;
  report_id: string | null;
  checked_at: string;
}

export interface DealerNumberDetail {
  id: string;
  e164: string;
  country_code: string;
  phone: string;
  country: string | null;
  details: string | null;
  reported_at: string | null;
}

export interface Bracelet {
  id: string;
  name: string;
  full_links: number | null;
  notes: string | null;
  photo_url: string | null;
  photo_thumb_url: string | null;
  sort_order: number;
}

export interface BraceletResult {
  query: string;
  reference: string;
  brand: string | null;
  model: string | null;
  in_catalogue: boolean;
  bracelets: Bracelet[];
}

export type ReportKind = 'stolen' | 'scammer' | 'counterfeit';

export interface SubmittedReport {
  id: string;
  kind: 'serial' | 'dealer_number';
  status: string;
  summary: string;
  subtitle: string;
}

// ---------------------------------------------------------------------------------------------
// Result state logic
// ---------------------------------------------------------------------------------------------

export type SerialState =
  'clear' | 'stolen-single' | 'stolen-multi' | 'counterfeit' | 'fake-papers';

/**
 * Which CK2 card a serial response gets: any stolen match wins (single → CK2c, several → CK2b),
 * then counterfeit / Frankenstein (CK2e), then fake papers (CK2f), otherwise "No reports" (CK2).
 */
export function serialState(matches: SerialMatch[] | undefined | null): SerialState {
  const list = matches ?? [];
  if (list.length === 0) return 'clear';
  const stolen = list.filter((m) => m.type === 'stolen');
  if (stolen.length > 1) return 'stolen-multi';
  if (stolen.length === 1) return 'stolen-single';
  if (list.some((m) => m.type === 'counterfeit' || m.type === 'frankenstein')) return 'counterfeit';
  return 'fake-papers';
}

/** Matches listed under the CK2b card (the stolen ones). */
export function stolenMatches(matches: SerialMatch[]): SerialMatch[] {
  return matches.filter((m) => m.type === 'stolen');
}

/** The match the "View report" link of CK2c / CK2e / CK2f opens. */
export function primaryMatch(matches: SerialMatch[]): SerialMatch | undefined {
  return (
    matches.find((m) => m.type === 'stolen') ??
    matches.find((m) => m.type === 'counterfeit' || m.type === 'frankenstein') ??
    matches[0]
  );
}

/** What the bracelet screen shows for a response. */
export type BraceletState = 'cards' | 'no-data';
export function braceletState(result: BraceletResult | undefined | null): BraceletState {
  return result && result.bracelets.length > 0 ? 'cards' : 'no-data';
}

// ---------------------------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------------------------

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function parseDate(value: string): Date | null {
  // Plain dates are local days; datetimes without a zone are UTC (backend sends naive UTC).
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (m) return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/.test(value);
  const d = new Date(hasZone ? value : `${value}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** "2026-11-08" or an ISO datetime → "8 Nov 2026". */
export function formatDay(value: string | null | undefined): string {
  const d = value ? parseDate(value) : null;
  return d ? `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}` : '';
}

/** ISO datetime → "8 Nov 2026, 10:42". */
export function formatDayTime(value: string | null | undefined): string {
  const d = value ? parseDate(value) : null;
  if (!d) return '';
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${formatDay(value)}, ${hh}:${mm}`;
}

/** Date → "YYYY-MM-DD" (local). */
export function toIsoDay(d: Date): string {
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${mm}-${dd}`;
}

/** "Richard Mille RM 035 · 605" style row title. */
export function matchTitle(m: Pick<SerialMatch, 'brand' | 'model' | 'reference'>): string {
  const name = [m.brand, m.model].filter(Boolean).join(' ');
  return [name, m.reference].filter(Boolean).join(' · ') || 'Reported watch';
}

/** "+852", "61234567" → "+852 6123 4567". */
export function displayNumber(countryCode: string, phone: string): string {
  const national = phone.replace(/\D/g, '');
  const grouped = national.replace(/(\d{4})(?=\d)/g, '$1 ');
  return `${countryCode} ${grouped}`.trim();
}

export const HOME_DIAL: DialCountry =
  DIAL_COUNTRIES.find((c) => c.iso === 'HK') ?? DIAL_COUNTRIES[0];

/** Preset the country-code picker: dial code of the saved WhatsApp number, else Hong Kong. */
export function defaultDialCountry(whatsapp?: string | null): DialCountry {
  const raw = (whatsapp || '').replace(/[^\d+]/g, '');
  if (raw.startsWith('+') || raw.startsWith('00')) {
    const normalised = raw.startsWith('00') ? `+${raw.slice(2)}` : raw;
    const hit = [...DIAL_COUNTRIES]
      .sort((a, b) => b.code.length - a.code.length)
      .find((c) => normalised.startsWith(c.code));
    if (hit) return hit;
  }
  return HOME_DIAL;
}

export function errorMessage(e: unknown, fallback: string): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  return fallback;
}

export function errorStatus(e: unknown): number | undefined {
  return (e as { response?: { status?: number } })?.response?.status;
}

export async function checkSerial(serial: string): Promise<SerialCheckResult> {
  const res = await api.get('/checks/serial', { params: { serial } });
  return res.data;
}

export async function fetchSerialReport(id: string): Promise<SerialReportDetail> {
  const res = await api.get(`/checks/serial-reports/${id}`);
  return res.data;
}

export async function checkPhone(countryCode: string, number: string): Promise<PhoneCheckResult> {
  const res = await api.get('/checks/phone', { params: { country_code: countryCode, number } });
  return res.data;
}

export async function fetchDealerNumber(id: string): Promise<DealerNumberDetail> {
  const res = await api.get(`/checks/dealer-numbers/${id}`);
  return res.data;
}

export async function checkBracelets(reference: string): Promise<BraceletResult> {
  const res = await api.get('/checks/bracelets', { params: { reference } });
  return res.data;
}

export async function fetchChecksConfig(): Promise<{ support_whatsapp?: string }> {
  const res = await api.get('/checks/config');
  return res.data;
}

export async function uploadReportPhoto(file: File): Promise<string | null> {
  const body = new FormData();
  body.append('file', file);
  const res = await api.post('/upload/watch', body, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return res.data?.url ?? null;
}

export async function submitReport(
  kind: ReportKind,
  payload: Record<string, unknown>
): Promise<SubmittedReport> {
  const res = await api.post(`/checks/reports/${kind}`, payload);
  return res.data;
}

export const DB_NOTE =
  "Checks use WatchSphere's internal database only. Other databases are not included. Use this as an extra safety step, not as proof.";

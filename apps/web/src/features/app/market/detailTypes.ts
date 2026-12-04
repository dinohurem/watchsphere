/** Shared types for the watch detail pages (port of mobile components/detail/detailTypes.ts). */

export type DetailPeriod = '1W' | '1M' | '3M' | '1Y' | 'ALL';

export const DETAIL_PERIODS: Array<{ value: DetailPeriod; label: string }> = [
  { value: '1W', label: '1W' },
  { value: '1M', label: '1M' },
  { value: '3M', label: '3M' },
  { value: '1Y', label: '1Y' },
  { value: 'ALL', label: 'All' },
];

/** Order-book table period (listing age). Defaults to 10D. */
export type TablePeriod = '10D' | '1M' | '3M' | '1Y' | 'ALL';
export const DEFAULT_TABLE_PERIOD: TablePeriod = '10D';

export const TABLE_PERIODS: Array<{ value: TablePeriod; label: string; long: string }> = [
  { value: '10D', label: '10D', long: '10 days' },
  { value: '1M', label: '1M', long: '1 month' },
  { value: '3M', label: '3M', long: '3 months' },
  { value: '1Y', label: '1Y', long: '1 year' },
  { value: 'ALL', label: 'All', long: 'All time' },
];

export const TABLE_PERIOD_DAYS: Record<TablePeriod, number | null> = {
  '10D': 10,
  '1M': 30,
  '3M': 90,
  '1Y': 365,
  ALL: null,
};

/** The trend stats are precomputed per DetailPeriod (no 10D): the table's 10D shows the 1W trend. */
export function toTrendPeriod(period: TablePeriod): DetailPeriod {
  return period === '10D' ? '1W' : period;
}

export type SortMode = 'cheapest' | 'newest';

export interface TrendPoint {
  date: string;
  median: number;
}

export interface TrendSeries {
  median: number | null;
  change_pct: number | null;
  count: number;
  series: TrendPoint[];
}

/** GET /market/detail/{ws_code}/trend?period=&currency= */
export interface PriceTrend {
  period: string;
  currency: string;
  enough_data: boolean;
  wts_change_pct: number | null;
  fresh: TrendSeries;
  used: TrendSeries;
}

export interface RetailCountry {
  code: string;
  name: string;
  tax_label: string;
  list_currency: string;
  list_price: number | null;
  list_price_converted: number | null;
  vs_retail_pct: number | null;
  status: 'ok' | 'no_data' | 'discontinued';
}

/** GET /market/detail/{ws_code}/retail?currency= */
export interface RetailComparison {
  status: 'ok' | 'discontinued' | 'no_data';
  currency: string;
  fresh_median: number | null;
  avg_vs_retail_pct: number | null;
  countries: RetailCountry[];
}

export function isUnavailableError(error: unknown): boolean {
  const status = (error as { response?: { status?: number } })?.response?.status;
  return status === 404 || status === 501;
}

export interface OrderBookItem {
  id: string;
  country_code: string;
  country_name?: string;
  /** Display date: MM/YY, bare year, range or "-". */
  date: string;
  condition: string;
  price: number | null;
  currency?: string;
  firm_order?: boolean;
  has_box?: boolean;
  has_papers?: boolean;
  user_id?: string;
  user_name?: string;
  whatsapp_phone?: string;
  ws_code?: string | null;
  year?: number | null;
  year_raw?: string | null;
  remarks?: string;
  created_at?: string;
  usd_price?: number | null;
  expired?: boolean;
}

export interface WatchDetails {
  id: string;
  brand: string;
  model: string;
  reference: string;
  ws_code?: string;
  image?: string;
  imageThumbnail?: string;
  currency: string;
  wtsCount?: number;
  wtbCount?: number;
}

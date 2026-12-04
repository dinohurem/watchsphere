/**
 * Market requests shared by the Market tab and the prefetching around it (Home, idle time after
 * the first grid). A prefetched grid lands in the same cache entry the Market tab reads, so
 * switching "Show" options or brand tabs shows cards in the same frame.
 */
import { prefetchResource } from '@/hooks/useCachedResource';
import { api } from '@/services/api';

import { MarketCardData, toCards } from './types';

export const MARKET_PAGE_SIZE = 40;

export type Signal =
  | 'top_movers'
  | 'most_requested'
  | 'rising'
  | 'falling'
  | 'above_retail'
  | 'below_retail';
export type Direction = 'most' | 'least';

export const SIGNAL_VALUES: Signal[] = [
  'top_movers',
  'most_requested',
  'rising',
  'falling',
  'above_retail',
  'below_retail',
];

export interface CardsPage {
  items: MarketCardData[];
  total: number;
}

export type CardsParams = Record<string, string | number>;

export function cardsParams(opts: {
  brand?: string | null;
  collection?: string | null;
  model?: string | null;
  reference?: string | null;
  signal?: Signal;
  direction?: Direction;
}): CardsParams {
  // Key order matters: it is part of the stored cache key.
  const p: CardsParams = { limit: MARKET_PAGE_SIZE };
  if (opts.brand) {
    p.brand = opts.brand;
    if (opts.collection) p.collection = opts.collection;
    if (opts.model) p.model = opts.model;
    if (opts.reference) p.reference = opts.reference;
  } else {
    const signal = opts.signal ?? 'top_movers';
    p.signal = signal;
    if (signal === 'above_retail' || signal === 'below_retail') p.direction = opts.direction ?? 'most';
  }
  return p;
}

export const cardsCacheKey = (params: CardsParams) => `market:cards:${JSON.stringify(params)}`;
export const BRAND_TABS_KEY = 'market:brand-tabs';

export async function fetchCardsPage(params: CardsParams, offset = 0): Promise<CardsPage> {
  const res = await api.get('/market/cards', { params: { ...params, offset } });
  return { items: toCards(res.data), total: Number(res.data?.total ?? 0) };
}

export async function fetchBrandTabs(): Promise<string[]> {
  const res = await api.get('/market/brand-tabs');
  const list = Array.isArray(res.data) ? res.data : res.data?.items;
  return Array.isArray(list) ? list.map(String) : [];
}

/** Warm the grids a user is likely to open next, two requests at a time. */
export async function prefetchMarket({
  signals = SIGNAL_VALUES,
  brands = [] as string[],
}: { signals?: Signal[]; brands?: string[] } = {}) {
  const all = [
    ...signals.map((signal) => cardsParams({ signal })),
    // The Most / Least toggle of the retail options switches instantly too.
    ...signals
      .filter((signal) => signal === 'above_retail' || signal === 'below_retail')
      .map((signal) => cardsParams({ signal, direction: 'least' })),
    ...brands.map((brand) => cardsParams({ brand })),
  ];
  const queue = [...all];
  const worker = async () => {
    while (queue.length) {
      const params = queue.shift()!;
      await prefetchResource(cardsCacheKey(params), () => fetchCardsPage(params));
    }
  };
  await Promise.all([worker(), worker()]);
}

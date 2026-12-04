/**
 * Market queries shared by the Market page and the prefetching around it (app start, Home,
 * idle time after the first grid), so a prefetched grid is the same cache entry the page reads.
 */
import { type InfiniteData, type QueryClient } from '@tanstack/react-query';

import { api } from '@/services/api';
import { persistedInitial, readPersisted, writePersisted } from '@/lib/queryPersist';

import { type MarketCardData, toCards } from './types';

export const MARKET_PAGE_SIZE = 40;

export type Signal =
  'top_movers' | 'most_requested' | 'rising' | 'falling' | 'above_retail' | 'below_retail';
export type Direction = 'most' | 'least';

export const SIGNAL_VALUES: Signal[] = [
  'top_movers',
  'most_requested',
  'rising',
  'falling',
  'above_retail',
  'below_retail',
];

export type CardsParams = Record<string, string | number>;

export interface CardsPage {
  items: MarketCardData[];
  total: number;
}

export function signalParams(signal: Signal, direction: Direction = 'most'): CardsParams {
  const p: CardsParams = { limit: MARKET_PAGE_SIZE, signal };
  if (signal === 'above_retail' || signal === 'below_retail') p.direction = direction;
  return p;
}

export function brandParams(
  brand: string,
  collection?: string | null,
  model?: string | null,
  reference?: string | null
): CardsParams {
  const p: CardsParams = { limit: MARKET_PAGE_SIZE, brand };
  if (collection) p.collection = collection;
  if (model) p.model = model;
  if (reference) p.reference = reference;
  return p;
}

export const brandTabsKey = ['market', 'brand-tabs'] as const;

async function fetchBrandTabs(): Promise<string[]> {
  const res = await api.get('/market/brand-tabs');
  const list = Array.isArray(res.data) ? res.data : res.data?.items;
  const tabs = Array.isArray(list) ? list.map(String) : [];
  writePersisted(brandTabsKey, tabs);
  return tabs;
}

export function brandTabsQuery() {
  return {
    queryKey: brandTabsKey,
    staleTime: 10 * 60_000,
    queryFn: fetchBrandTabs,
    ...persistedInitial<string[]>(brandTabsKey),
  };
}

export const cardsKey = (params: CardsParams) => ['market', 'cards', params] as const;

async function fetchCards(params: CardsParams, offset: number): Promise<CardsPage> {
  const res = await api.get('/market/cards', { params: { ...params, offset } });
  const page = { items: toCards(res.data), total: Number(res.data?.total ?? 0) };
  // Only the first page is kept: it is what a returning visit shows before the refresh.
  if (offset === 0) writePersisted(cardsKey(params), page);
  return page;
}

export function cardsQuery(params: CardsParams) {
  const stored = () => readPersisted<CardsPage>(cardsKey(params));
  return {
    queryKey: cardsKey(params),
    initialPageParam: 0,
    queryFn: ({ pageParam }: { pageParam: number }) => fetchCards(params, pageParam),
    getNextPageParam: (last: CardsPage, pages: CardsPage[]) => {
      const loaded = pages.reduce((n, p) => n + p.items.length, 0);
      return last.items.length > 0 && loaded < last.total ? loaded : undefined;
    },
    initialData: (): InfiniteData<CardsPage, number> | undefined => {
      const entry = stored();
      return entry ? { pages: [entry.data], pageParams: [0] } : undefined;
    },
    initialDataUpdatedAt: () => stored()?.at,
  };
}

/** Warm the grids a user is likely to open next, three requests at a time (each one is a
 * cached ranking on the server). */
export async function prefetchMarket(
  queryClient: QueryClient,
  { signals = SIGNAL_VALUES, brands = [] as string[] } = {}
) {
  const queue = [
    ...signals.map((s) => signalParams(s)),
    // The Most / Least toggle of the retail options switches instantly too.
    ...signals
      .filter((s) => s === 'above_retail' || s === 'below_retail')
      .map((s) => signalParams(s, 'least')),
    ...brands.map((b) => brandParams(b)),
  ];
  const worker = async () => {
    while (queue.length) {
      const params = queue.shift()!;
      await queryClient.prefetchInfiniteQuery(cardsQuery(params));
    }
  };
  await Promise.all([worker(), worker(), worker()]);
}

/** Run when the browser is idle (or soon, where requestIdleCallback is missing). */
export function whenIdle(fn: () => void, timeout = 2000): () => void {
  const w = window as Window & {
    requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number;
    cancelIdleCallback?: (id: number) => void;
  };
  if (w.requestIdleCallback) {
    const id = w.requestIdleCallback(fn, { timeout });
    return () => w.cancelIdleCallback?.(id);
  }
  const id = window.setTimeout(fn, 300);
  return () => window.clearTimeout(id);
}

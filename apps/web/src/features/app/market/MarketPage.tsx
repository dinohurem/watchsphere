import { useEffect, useMemo, useState } from 'react';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { Search, X } from 'lucide-react';

import { Segmented, SelectChip, CURRENCY_OPTIONS, EmptyState, Skeleton } from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import { cn } from '@/lib/utils';
import { type MarketCardData, toCards } from '@/lib/market/types';
import { api } from '@/services/api';

import { WatchCard } from './WatchCard';

const PAGE_SIZE = 40;
const ALL = '__all__';
const RECENT_KEY = 'recent_searches';
const MAX_RECENT = 10;

type Signal =
  'top_movers' | 'most_requested' | 'rising' | 'falling' | 'above_retail' | 'below_retail';
type Direction = 'most' | 'least';

const SIGNALS: Array<{ value: Signal; label: string; subtitle: string }> = [
  { value: 'top_movers', label: 'Top movers', subtitle: 'Hot this month' },
  { value: 'most_requested', label: 'Most requested', subtitle: 'Highest demand' },
  { value: 'rising', label: 'Rising', subtitle: 'Biggest price increase' },
  { value: 'falling', label: 'Falling', subtitle: 'Biggest price drop' },
  { value: 'above_retail', label: 'Above retail', subtitle: 'Premium over retail' },
  { value: 'below_retail', label: 'Below retail', subtitle: 'Discount to retail' },
];

interface CollectionFacet {
  collection: string;
  model_count: number;
}

/** "Day-Date 40" inside collection "Day-Date" -> "40". */
function shortModel(model: string, collection: string | null): string {
  if (collection && model.toLowerCase().startsWith(collection.toLowerCase())) {
    const rest = model.slice(collection.length).trim();
    if (rest) return rest;
  }
  return model;
}

function readRecent(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_KEY);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.map(String) : [];
  } catch {
    return [];
  }
}

function CardGrid({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-3 xl:grid-cols-4">{children}</div>
  );
}

function CardSkeletons({ count = 8 }: { count?: number }) {
  return (
    <CardGrid>
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="overflow-hidden rounded-2xl border border-ws-border bg-ws-card">
          <Skeleton className="aspect-[4/3] rounded-none" />
          <div className="space-y-2 p-4">
            <Skeleton className="h-3.5 w-2/5" />
            <Skeleton className="h-3.5 w-3/5" />
            <Skeleton className="h-3.5 w-1/2" />
            <Skeleton className="mt-3 h-6 w-24" />
          </div>
        </div>
      ))}
    </CardGrid>
  );
}

/** Search box (GET /market/search?q=) with recent searches, same behaviour as mobile search. */
function SearchBar({
  query,
  onQuery,
  onCommit,
}: {
  query: string;
  onQuery: (q: string) => void;
  onCommit: (q: string) => void;
}) {
  const [focused, setFocused] = useState(false);
  const [recent, setRecent] = useState<string[]>(readRecent);

  const save = (value: string) => {
    const q = value.trim();
    if (!q) return;
    const next = [q, ...recent.filter((s) => s.toLowerCase() !== q.toLowerCase())].slice(
      0,
      MAX_RECENT
    );
    setRecent(next);
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(next));
    } catch {
      /* ignore */
    }
    onCommit(q);
  };
  const clearRecent = () => {
    setRecent([]);
    try {
      localStorage.removeItem(RECENT_KEY);
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="relative min-w-0 flex-1">
      <div className="flex h-[52px] items-center gap-3 rounded-2xl border border-ws-border bg-white px-4 focus-within:border-ws-blue">
        <Search className="h-[18px] w-[18px] shrink-0 text-ws-grey" />
        <input
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => setTimeout(() => setFocused(false), 150)}
          onKeyDown={(e) => e.key === 'Enter' && save(query)}
          placeholder="Search reference, model or brand"
          autoCorrect="off"
          autoCapitalize="none"
          className="min-w-0 flex-1 bg-transparent text-[16px] text-ws-text outline-none placeholder:text-ws-grey"
        />
        {query && (
          <button type="button" aria-label="Clear" onClick={() => onQuery('')}>
            <X className="h-4 w-4 text-ws-grey" />
          </button>
        )}
      </div>
      {focused && !query.trim() && recent.length > 0 && (
        <div className="absolute inset-x-0 top-[58px] z-20 rounded-2xl border border-ws-border bg-white p-2 shadow-lg">
          <div className="flex items-center justify-between px-3 py-1.5">
            <span className="text-[13px] font-semibold text-ws-grey">Recent searches</span>
            <button
              type="button"
              onMouseDown={clearRecent}
              className="text-[13px] font-semibold text-ws-blue"
            >
              Clear
            </button>
          </div>
          {recent.map((s) => (
            <button
              key={s}
              type="button"
              onMouseDown={() => onQuery(s)}
              className="block w-full rounded-lg px-3 py-2 text-left text-[15px] text-ws-text hover:bg-ws-fill"
            >
              {s}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function MarketPage() {
  const { currency, setCurrency } = useCurrency();
  // Home's search box opens /app/market?q=…
  const [searchParams] = useSearchParams();
  const initialQuery = searchParams.get('q') ?? '';
  const [query, setQuery] = useState(initialQuery);
  const [debounced, setDebounced] = useState(initialQuery.trim());
  const [brand, setBrand] = useState<string | null>(null);
  const [signal, setSignal] = useState<Signal>('top_movers');
  const [direction, setDirection] = useState<Direction>('most');
  const [collection, setCollection] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [reference, setReference] = useState<string | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(t);
  }, [query]);
  const searching = debounced.length > 0;

  const brandTabs = useQuery({
    queryKey: ['market', 'brand-tabs'],
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const res = await api.get('/market/brand-tabs');
      const list = Array.isArray(res.data) ? res.data : res.data?.items;
      return Array.isArray(list) ? list.map(String) : [];
    },
  });

  const params = useMemo(() => {
    const p: Record<string, string | number> = { limit: PAGE_SIZE };
    if (brand) {
      p.brand = brand;
      if (collection) p.collection = collection;
      if (model) p.model = model;
      if (reference) p.reference = reference;
    } else {
      p.signal = signal;
      if (signal === 'above_retail' || signal === 'below_retail') p.direction = direction;
    }
    return p;
  }, [brand, collection, model, reference, signal, direction]);

  const cards = useInfiniteQuery({
    queryKey: ['market', 'cards', params],
    initialPageParam: 0,
    queryFn: async ({ pageParam }) => {
      const res = await api.get('/market/cards', { params: { ...params, offset: pageParam } });
      return { items: toCards(res.data), total: Number(res.data?.total ?? 0) };
    },
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.items.length, 0);
      return last.items.length > 0 && loaded < last.total ? loaded : undefined;
    },
    enabled: !searching,
  });
  const items: MarketCardData[] = cards.data?.pages.flatMap((p) => p.items) ?? [];

  const search = useQuery({
    queryKey: ['market', 'search', debounced],
    enabled: searching,
    queryFn: async () => {
      const res = await api.get('/market/search', { params: { q: debounced } });
      return toCards(res.data);
    },
  });

  const collections = useQuery({
    queryKey: ['market', 'collections', brand],
    enabled: !!brand,
    queryFn: async () => {
      const res = await api.get('/market/facets/collections', { params: { brand } });
      return (Array.isArray(res.data) ? res.data : []) as CollectionFacet[];
    },
  });
  const models = useQuery({
    queryKey: ['market', 'models', brand, collection],
    enabled: !!brand && !!collection,
    queryFn: async () => {
      const res = await api.get('/market/facets/models', { params: { brand, collection } });
      return Array.isArray(res.data) ? res.data.map(String) : [];
    },
  });
  const references = useQuery({
    queryKey: ['market', 'references', brand, collection, model],
    enabled: !!brand && !!collection,
    queryFn: async () => {
      const p: Record<string, string> = { brand: brand ?? '', collection: collection ?? '' };
      if (model) p.model = model;
      const res = await api.get('/market/facets/references', { params: p });
      return Array.isArray(res.data) ? res.data.map(String) : [];
    },
  });

  const selectBrand = (next: string | null) => {
    setBrand(next);
    setCollection(null);
    setModel(null);
    setReference(null);
  };

  const modelList = models.data ?? [];
  const showModelButton = !!collection && modelList.length > 1;
  const isRetailSignal = signal === 'above_retail' || signal === 'below_retail';
  const signalMeta = SIGNALS.find((s) => s.value === signal) ?? SIGNALS[0];
  const word = signal === 'above_retail' ? 'above' : 'below';

  const caption = brand
    ? [brand, collection].filter(Boolean).join(' · ')
    : `${signalMeta.label} · ${signalMeta.subtitle}`;

  const optAll = (label: string) => [{ value: ALL, label }];

  const brandFilters = brand && (
    <div className="flex flex-wrap items-center gap-2">
      <SelectChip
        ariaLabel="Collection"
        value={collection ?? ALL}
        options={[
          ...optAll('All collections'),
          ...(collections.data ?? []).map((c) => ({ value: c.collection, label: c.collection })),
        ]}
        onChange={(v) => {
          const next = v === ALL ? null : v;
          if (next !== collection) {
            setCollection(next);
            setModel(null);
            setReference(null);
          }
        }}
      />
      {showModelButton && (
        <SelectChip
          ariaLabel="Model"
          value={model ?? ALL}
          options={[
            ...optAll('All models'),
            ...modelList.map((m) => ({ value: m, label: shortModel(m, collection) })),
          ]}
          onChange={(v) => {
            setModel(v === ALL ? null : v);
            setReference(null);
          }}
        />
      )}
      {collection && (
        <SelectChip
          ariaLabel="Reference"
          value={reference ?? ALL}
          options={[
            ...optAll('All refs'),
            ...(references.data ?? []).map((r) => ({ value: r, label: r })),
          ]}
          onChange={(v) => setReference(v === ALL ? null : v)}
        />
      )}
    </div>
  );

  const list = searching ? (search.data ?? []) : items;
  const loading = searching ? search.isLoading : cards.isLoading;
  const failed = searching ? search.isError : cards.isError;

  return (
    <div>
      <div className="mb-6 flex items-center gap-3">
        <SearchBar query={query} onQuery={setQuery} onCommit={setDebounced} />
        <SelectChip
          ariaLabel="Currency"
          variant="outlined"
          className="h-[52px] rounded-2xl"
          value={currency}
          options={CURRENCY_OPTIONS}
          onChange={(c) => void setCurrency(c)}
        />
      </div>

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[28px] font-bold leading-tight tracking-tight text-ws-text sm:text-[32px]">
          {searching ? 'Search' : 'Market'}
        </h1>
        {!searching && !brand && (
          <div className="flex flex-wrap items-center gap-3">
            {isRetailSignal && (
              <Segmented<Direction>
                size="sm"
                value={direction}
                onChange={setDirection}
                options={[
                  { value: 'most', label: `Most ${word}` },
                  { value: 'least', label: `Least ${word}` },
                ]}
              />
            )}
            <SelectChip
              ariaLabel="Show"
              prefix="Show"
              value={signal}
              options={SIGNALS}
              onChange={(v) => {
                setSignal(v);
                setDirection('most');
              }}
            />
          </div>
        )}
        {!searching && brandFilters}
      </div>

      {!searching && (
        <div className="-mx-4 mb-4 overflow-x-auto border-b border-ws-line px-4 sm:mx-0 sm:px-0">
          <div className="flex min-w-max gap-7">
            {[null, ...(brandTabs.data ?? [])].map((b) => {
              const active = b === brand;
              return (
                <button
                  key={b ?? ALL}
                  type="button"
                  onClick={() => selectBrand(b)}
                  className={cn(
                    '-mb-px border-b-2 pb-3 text-[16px] transition',
                    active
                      ? 'border-ws-text font-semibold text-ws-text'
                      : 'border-transparent text-ws-grey hover:text-ws-text'
                  )}
                >
                  {b ?? 'All'}
                </button>
              );
            })}
          </div>
        </div>
      )}

      <p className="mb-4 text-[15px] text-ws-grey">
        {searching ? `Results for "${debounced}"` : caption}
      </p>

      {loading ? (
        <CardSkeletons />
      ) : failed ? (
        <EmptyState
          title="Could not load watches"
          text="Please try again."
          action={
            <button
              type="button"
              className="text-[15px] font-semibold text-ws-blue"
              onClick={() => (searching ? search.refetch() : cards.refetch())}
            >
              Try again
            </button>
          }
        />
      ) : list.length === 0 ? (
        <EmptyState title="No watches found" />
      ) : (
        <>
          <CardGrid>
            {list.map((card, i) => (
              <WatchCard key={`${card.id}-${i}`} card={card} />
            ))}
          </CardGrid>
          {!searching && cards.hasNextPage && (
            <div className="mt-6 flex justify-center">
              <button
                type="button"
                disabled={cards.isFetchingNextPage}
                onClick={() => cards.fetchNextPage()}
                className="h-11 rounded-xl border border-ws-border bg-white px-6 text-[15px] font-semibold text-ws-text hover:bg-ws-fill disabled:opacity-50"
              >
                {cards.isFetchingNextPage ? 'Loading…' : 'Show more'}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

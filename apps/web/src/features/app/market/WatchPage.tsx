import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Bell, ChevronRight, MessageCircle, Search, Star, X } from 'lucide-react';
import {
  buildWhatsAppOrderMessage,
  buildWhatsAppUrl,
} from '@watchsphere/shared/utils/whatsappMessage';

import {
  Card,
  Chip,
  CountryCode,
  CURRENCY_OPTIONS,
  IconButton,
  PageHeader,
  Pill,
  Segmented,
  SelectChip,
  Skeleton,
} from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import {
  AGE_TONE_COLORS,
  ageTone,
  convertAmount,
  formatAge,
  formatApprox,
  formatCount,
  formatPercent,
  formatPercentWhole,
  formatPrice,
  signedRemark,
  trendOf,
} from '@/lib/market/format';
import { cn } from '@/lib/utils';
import { api } from '@/services/api';

import { AlertsModal } from './AlertsModal';
import { ALL_COUNTRIES, MAIN_LOCATIONS } from './countries';
import { fetchAlertsForWatch, type WatchAlert } from './alertModel';
import {
  DEFAULT_TABLE_PERIOD,
  TABLE_PERIODS,
  type OrderBookItem,
  type PriceTrend,
  type RetailComparison,
  type SortMode,
  type TablePeriod,
  type WatchDetails,
  toTrendPeriod,
} from './detailTypes';
import { Modal } from './Modal';
import { MiniTrendLine, PriceTrendCard } from './PriceTrendCard';

const ROW_PAGE = 30;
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

// Remarks arrive joined by commas, semicolons or pipes. Location remarks ("Need in HK, US") carry
// their own commas, so they are kept whole.
const LOCATION_REMARK_RE = /^(?:watch|need)\s+in\b/i;
function splitRemarks(raw: string): string[] {
  return raw
    .split(/\s*[;|]\s*/)
    .flatMap((part) => (LOCATION_REMARK_RE.test(part.trim()) ? [part] : part.split(/\s*,\s*/)))
    .map((part) => signedRemark(part.trim()))
    .filter(Boolean);
}

/** MM/YY for display; bare years and ranges stay as they are. */
function formatOrderDate(dateStr: string | undefined): string {
  if (!dateStr) return '-';
  if (/^\d{4}\+?$/.test(dateStr)) return dateStr;
  if (/^\d{4}\s*[-–/]\s*\d{4}\+?$/.test(dateStr)) return dateStr.replace('-', '–');
  const parts = dateStr.split('.');
  if (parts.length === 3) return `${parts[0]}/${parts[2]}`;
  const date = new Date(dateStr);
  if (Number.isNaN(date.getTime())) return dateStr;
  return `${String(date.getMonth() + 1).padStart(2, '0')}/${String(date.getFullYear()).slice(-2)}`;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function toOrder(o: any): OrderBookItem {
  return {
    id: o.id,
    country_code: o.country_code || 'us',
    country_name: o.country_name,
    date: formatOrderDate(o.date),
    condition: o.condition || '',
    price: o.price ?? null,
    currency: o.price != null ? o.currency || 'EUR' : undefined,
    firm_order: !!o.firm_order,
    has_box: o.has_box,
    has_papers: o.has_papers,
    user_id: o.user_id,
    user_name: o.user_name,
    whatsapp_phone: o.whatsapp_phone,
    ws_code: o.ws_code,
    year: o.year ?? null,
    year_raw: o.year_raw ?? null,
    remarks: o.remarks,
    created_at: o.created_at,
    usd_price: o.usd_price ?? null,
    expired: !!o.expired,
  };
}

type BookSide = 'wts' | 'wtb';
/** Opening sort per side: WTS shows the cheapest offers, WTB the newest requests. */
const DEFAULT_SORT_BY_SIDE: Record<BookSide, SortMode> = { wts: 'cheapest', wtb: 'newest' };

interface BookSummary {
  wts_count_all_time: number;
  wtb_count_all_time: number;
}

interface BookPage {
  items: OrderBookItem[];
  offset: number;
  total: number;
  has_more: boolean;
  side_total: number;
  highlight_index: number | null;
  highlight_side: BookSide | null;
  summary: BookSummary | null;
}

const nextBookOffset = (last: BookPage): number | undefined =>
  last.has_more ? last.offset + last.items.length : undefined;

/** One page (30 rows) of one side of the order book, filtered and sorted by the server. */
async function fetchBookPage(
  key: string,
  side: BookSide,
  filters: Record<string, string | undefined>,
  offset: number
): Promise<BookPage> {
  const { data } = await api.get(`/orders/book-page/${encodeURIComponent(key)}`, {
    params: { ...filters, side, offset, limit: ROW_PAGE },
  });
  return { ...data, items: ((data?.items || []) as unknown[]).map(toOrder) };
}

interface WatchLookup {
  id: string;
  wsCode: string;
  reference: string;
  brand: string;
  model: string;
}

async function loadWatch({
  id,
  wsCode,
  reference,
  brand,
  model,
}: WatchLookup): Promise<WatchDetails> {
  try {
    const identifier = wsCode || reference;
    if (identifier) {
      const { data } = await api.get(`/market/aggregated/${encodeURIComponent(identifier)}`);
      if (data) {
        return {
          id: data.reference,
          brand: data.brand,
          model: data.model,
          reference: data.reference || '',
          ws_code: data.ws_code,
          image: data.cover_image,
          imageThumbnail: data.cover_image_thumbnail || undefined,
          currency: data.currency || 'EUR',
          wtsCount: data.wts_count || 0,
          wtbCount: data.wtb_count || 0,
        };
      }
    }
    if (id) {
      const { data } = await api.get(`/market/watches/${encodeURIComponent(id)}`);
      if (data) {
        return {
          id: data.id,
          brand: data.brand,
          model: data.model,
          reference: data.reference || '',
          ws_code: data.ws_code,
          image: data.cover_image,
          imageThumbnail: data.cover_image_thumbnail || undefined,
          currency: data.currency || 'EUR',
        };
      }
    }
  } catch {
    // fall through to the link parameters
  }
  if (brand && model) {
    return { id, brand, model, reference, ws_code: wsCode || undefined, currency: 'EUR' };
  }
  throw new Error('Watch not found');
}

/** "03/26", "2025", "2025+" -> month / year for the Year filter. */
function FilterChip({
  active,
  label,
  onOpen,
  onClear,
}: {
  active: boolean;
  label: string;
  onOpen: () => void;
  onClear: () => void;
}) {
  return (
    <Chip filled={active} onClick={onOpen}>
      {label}
      {active && (
        <span
          role="button"
          aria-label="Clear"
          onClick={(e) => {
            e.stopPropagation();
            onClear();
          }}
        >
          <X className="h-3.5 w-3.5" />
        </span>
      )}
    </Chip>
  );
}

function OptionRow({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left text-[16px] hover:bg-ws-fill',
        selected ? 'font-semibold text-ws-text' : 'text-ws-text'
      )}
    >
      <span className="flex items-center gap-3">{children}</span>
      {selected && <span className="text-ws-blue">✓</span>}
    </button>
  );
}

function OrderRow({
  order,
  highlighted,
  fading,
  rowRef,
  displayCurrency,
  converted,
  onChat,
}: {
  order: OrderBookItem;
  highlighted: boolean;
  fading: boolean;
  rowRef?: (el: HTMLDivElement | null) => void;
  displayCurrency: string;
  converted: number | null;
  onChat: (order: OrderBookItem) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const parts = order.remarks ? splitRemarks(order.remarks) : [];
  const shown = expanded ? parts : parts.slice(0, 1);
  const tone = ageTone(order.created_at);
  const age = formatAge(order.created_at);
  const orderCurrency = (order.currency || 'EUR').replace('USDT', 'USD');

  return (
    <div
      ref={rowRef}
      className={cn(
        'grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-lg border-l-4 px-3 py-3.5 transition-colors duration-1000 md:grid-cols-[1.3fr_1fr_1.2fr_1.2fr_64px] md:gap-x-4',
        // "!": the table's divide-* colour would otherwise paint over the left bar.
        highlighted && !fading ? '!border-l-ws-blue bg-ws-blue-light' : '!border-l-transparent',
        order.expired && 'opacity-55'
      )}
    >
      <div className="flex min-w-0 flex-col gap-1 md:contents">
        <div className="flex min-w-0 items-center gap-2.5">
          <CountryCode code={order.country_code} />
          <span className="truncate text-[16px] text-ws-text">
            {order.country_name || order.country_code?.toUpperCase()}
          </span>
        </div>
        <div className="text-[15px] leading-tight">
          {order.condition && <p className="text-ws-text">{order.condition}</p>}
          <p className="text-ws-grey">{order.date}</p>
          {order.firm_order && (
            <span className="mt-1 inline-block rounded-md bg-[#D4AF37]/15 px-1.5 py-0.5 text-[11px] font-semibold text-[#8A6D00]">
              Sold order
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {parts.length === 0 ? (
            <span className="text-ws-grey-light">-</span>
          ) : (
            <>
              {shown.map((p, i) => (
                <Pill
                  key={`${p}-${i}`}
                  tone="neutral"
                  size="sm"
                  className="font-medium text-ws-text/70"
                >
                  {p}
                </Pill>
              ))}
              {parts.length > 1 && (
                <button
                  type="button"
                  onClick={() => setExpanded((v) => !v)}
                  className="text-[13px] font-semibold text-ws-blue"
                >
                  {expanded ? 'Show less' : `See all (+${parts.length - 1})`}
                </button>
              )}
            </>
          )}
        </div>
      </div>
      <div className="flex items-center gap-3 md:contents">
        <div className="text-right">
          {order.price == null ? (
            <span className="text-ws-grey-light">-</span>
          ) : (
            <>
              <p className="whitespace-nowrap text-[16px] font-bold text-ws-text">
                {formatPrice(order.price, order.currency || 'EUR')}
              </p>
              {orderCurrency !== displayCurrency && converted !== null && (
                <p className="whitespace-nowrap text-[13px] text-ws-grey">
                  {formatApprox(converted, displayCurrency)}
                </p>
              )}
            </>
          )}
        </div>
        <div className="flex flex-col items-center">
          <button
            type="button"
            onClick={() => onChat(order)}
            disabled={!order.whatsapp_phone}
            aria-label="Chat with dealer"
            title={order.whatsapp_phone ? 'Chat on WhatsApp' : 'No chat available'}
            className="text-ws-text disabled:opacity-30"
          >
            <MessageCircle className="h-7 w-7" strokeWidth={1.8} />
          </button>
          {age && (
            <span
              className="mt-0.5 flex items-center gap-1 text-[12px] font-semibold"
              style={{ color: AGE_TONE_COLORS[tone].text }}
            >
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: AGE_TONE_COLORS[tone].dot }}
              />
              {age}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

export function WatchPage() {
  const { id: rawId } = useParams<{ id: string }>();
  const [sp] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { currency, setCurrency, rates } = useCurrency();

  const id = rawId ? decodeURIComponent(rawId) : '';
  const wsCodeParam = sp.get('ws_code') || '';
  const reference = sp.get('reference') || '';
  const brandParam = sp.get('brand') || '';
  const modelParam = sp.get('model') || '';
  const sideParam = sp.get('side');
  const highlightIds = useMemo(
    () =>
      (sp.get('highlight') || '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    [sp]
  );

  const [tab, setTab] = useState<'Buy' | 'Sell'>(sideParam === 'wtb' ? 'Buy' : 'Sell');
  const [tablePeriod, setTablePeriod] = useState<TablePeriod>(DEFAULT_TABLE_PERIOD);
  // Each side keeps its own sort: WTS opens on the cheapest offers, WTB on the newest requests.
  const [sortBySide, setSortBySide] = useState<Record<BookSide, SortMode>>(DEFAULT_SORT_BY_SIDE);
  const [selectedLocations, setSelectedLocations] = useState<string[]>([]);
  const [selectedMonths, setSelectedMonths] = useState<number[]>([]);
  const [selectedYears, setSelectedYears] = useState<number[]>([]);
  const [showLocation, setShowLocation] = useState(false);
  const [showYear, setShowYear] = useState(false);
  const [locSearch, setLocSearch] = useState('');
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [alertsStart, setAlertsStart] = useState<'list' | 'new'>('new');

  // ---- data ----------------------------------------------------------------------------------

  const watchQuery = useQuery({
    queryKey: ['market', 'watch', id, wsCodeParam, reference],
    retry: false,
    queryFn: () =>
      loadWatch({ id, wsCode: wsCodeParam, reference, brand: brandParam, model: modelParam }),
  });
  const watch = watchQuery.data;
  const detailWsCode = watch?.ws_code || wsCodeParam || null;

  const bookKey = wsCodeParam || reference || id;
  const side: BookSide = tab === 'Buy' ? 'wtb' : 'wts';
  const sortMode = sortBySide[side];
  const setSortMode = useCallback(
    (mode: SortMode) => setSortBySide((prev) => ({ ...prev, [side]: mode })),
    [side]
  );
  const filtersFor = useCallback(
    (forSide: BookSide) => ({
      range: tablePeriod,
      sort: sortBySide[forSide],
      locations: selectedLocations.join(',') || undefined,
      years: selectedYears.join(',') || undefined,
      months: selectedMonths.join(',') || undefined,
      highlight: highlightIds.join(',') || undefined,
    }),
    [tablePeriod, sortBySide, selectedLocations, selectedYears, selectedMonths, highlightIds]
  );
  const bookFilters = useMemo(() => filtersFor(side), [filtersFor, side]);
  // One page of 30 rows per request, filtered and sorted on the server; more load on scroll.
  const bookQuery = useInfiniteQuery({
    queryKey: ['market', 'book-page', bookKey, side, bookFilters],
    enabled: !!bookKey,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchBookPage(bookKey, side, bookFilters, pageParam),
    getNextPageParam: nextBookOffset,
  });
  const bookPages = bookQuery.data?.pages;
  const rows = useMemo(() => bookPages?.flatMap((p) => p.items) ?? [], [bookPages]);
  const firstPage = bookPages?.[0];

  // Counts and best prices come with every first page; keep the last ones while a tab or filter
  // change loads, so the header does not flicker.
  const [summary, setSummary] = useState<BookSummary | null>(null);
  useEffect(() => {
    if (firstPage?.summary) setSummary(firstPage.summary);
  }, [firstPage]);

  // The other tab's first page, so switching WTS / WTB shows rows at once.
  useEffect(() => {
    if (!bookKey || !firstPage) return;
    const other: BookSide = side === 'wts' ? 'wtb' : 'wts';
    const otherFilters = filtersFor(other);
    void queryClient.prefetchInfiniteQuery({
      queryKey: ['market', 'book-page', bookKey, other, otherFilters],
      initialPageParam: 0,
      queryFn: ({ pageParam }) => fetchBookPage(bookKey, other, otherFilters, pageParam as number),
      // Required by newer @tanstack/react-query for prefetchInfiniteQuery.
      getNextPageParam: nextBookOffset,
    });
  }, [bookKey, side, filtersFor, firstPage, queryClient]);

  // Opened from Activity without a side: show the tab that holds the highlighted listing.
  const tabPicked = useRef(false);
  useEffect(() => {
    if (tabPicked.current || sideParam || highlightIds.length === 0 || !firstPage) return;
    tabPicked.current = true;
    if (firstPage.highlight_side === 'wtb') setTab('Buy');
    else if (firstPage.highlight_side === 'wts') setTab('Sell');
  }, [firstPage, highlightIds, sideParam]);

  // Next page when the end of the table scrolls into view.
  const loadMoreRef = useRef<HTMLDivElement | null>(null);
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = bookQuery;
  useEffect(() => {
    const el = loadMoreRef.current;
    if (!el || !hasNextPage) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && !isFetchingNextPage) void fetchNextPage();
      },
      { rootMargin: '600px 0px' }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, rows.length]);

  const trendQuery = useQuery({
    queryKey: ['market', 'trend-chip', detailWsCode, toTrendPeriod(tablePeriod), currency],
    enabled: !!detailWsCode,
    retry: false,
    queryFn: async () =>
      (
        await api.get(`/market/detail/${encodeURIComponent(detailWsCode ?? '')}/trend`, {
          params: { period: toTrendPeriod(tablePeriod), currency },
        })
      ).data as PriceTrend,
  });
  const retailQuery = useQuery({
    queryKey: ['market', 'retail', detailWsCode, currency],
    enabled: !!detailWsCode,
    retry: false,
    queryFn: async () =>
      (
        await api.get(`/market/detail/${encodeURIComponent(detailWsCode ?? '')}/retail`, {
          params: { currency },
        })
      ).data as RetailComparison,
  });

  const watchlistQuery = useQuery({
    queryKey: ['profile', 'watchlist'],
    retry: false,
    queryFn: async () => {
      const { data } = await api.get('/profile/watchlist');
      return Array.isArray(data) ? (data as Array<{ ws_code?: string }>) : [];
    },
  });
  const [starOverride, setStarOverride] = useState<boolean | null>(null);
  const inWatchlist =
    starOverride ??
    (!!detailWsCode && (watchlistQuery.data ?? []).some((i) => i.ws_code === detailWsCode));
  const [starBusy, setStarBusy] = useState(false);

  const alertsQuery = useQuery({
    queryKey: ['market', 'alerts', detailWsCode],
    enabled: !!detailWsCode,
    retry: false,
    queryFn: () => fetchAlertsForWatch(detailWsCode ?? ''),
  });
  const alerts: WatchAlert[] = alertsQuery.data ?? [];

  // Home "Recently viewed"
  useEffect(() => {
    if (!detailWsCode) return;
    api.post('/profile/recently-viewed', { ws_code: detailWsCode }).catch(() => {});
  }, [detailWsCode]);

  // ---- actions -------------------------------------------------------------------------------

  const toggleWatchlist = async () => {
    const wsCode = wsCodeParam || watch?.ws_code || '';
    const ref = reference || watch?.reference || id;
    const was = inWatchlist;
    setStarOverride(!was);
    setStarBusy(true);
    try {
      if (was) {
        try {
          await api.delete(`/profile/watchlist/${encodeURIComponent(wsCode)}`);
        } catch {
          await api.delete(`/profile/watchlist/${encodeURIComponent(ref)}`);
        }
      } else {
        await api.post('/profile/watchlist', {
          brand: watch?.brand || brandParam,
          model: watch?.model || modelParam,
          reference: ref,
          ws_code: wsCode,
          watch_id: id,
        });
      }
      void queryClient.invalidateQueries({ queryKey: ['profile', 'watchlist'] });
      void queryClient.invalidateQueries({ queryKey: ['home', 'watchlist'] });
    } catch {
      setStarOverride(was);
    } finally {
      setStarBusy(false);
    }
  };

  const openAlerts = () => {
    if (!detailWsCode) return;
    setAlertsStart(alerts.length > 0 ? 'list' : 'new');
    setAlertsOpen(true);
  };

  const handleChat = useCallback(
    (order: OrderBookItem) => {
      if (!order.whatsapp_phone) return;
      const message = buildWhatsAppOrderMessage({
        orderType: tab === 'Buy' ? 'buy' : 'sell',
        wsCode: order.ws_code || watch?.ws_code || wsCodeParam,
        reference: watch?.reference,
        year: order.year ?? order.year_raw,
        price: order.price,
        currency: order.currency || watch?.currency || 'EUR',
      });
      window.open(buildWhatsAppUrl(order.whatsapp_phone, message), '_blank', 'noopener,noreferrer');
    },
    [tab, watch, wsCodeParam]
  );

  // ---- filtering and sorting -----------------------------------------------------------------

  const convertedPrice = useCallback(
    (o: OrderBookItem): number | null => {
      if (o.price == null) return null;
      const direct = convertAmount(o.price, o.currency || 'EUR', currency, rates);
      if (direct !== null) return direct;
      if (o.usd_price != null) return convertAmount(o.usd_price, 'USD', currency, rates);
      return null;
    },
    [currency, rates]
  );

  const highlightIndex = rows.findIndex((o) => highlightIds.includes(o.id));

  // ---- highlight: scroll to the first marked row, fade on first interaction ---------------------

  const [highlightActive, setHighlightActive] = useState(highlightIds.length > 0);
  const [fading, setFading] = useState(false);
  const firstHighlightId = highlightIndex >= 0 ? rows[highlightIndex].id : null;
  const firstHighlightEl = useRef<HTMLDivElement | null>(null);
  const scrolled = useRef(false);
  const armed = useRef(false);

  useEffect(() => {
    if (!highlightActive || scrolled.current || !firstHighlightId) return;
    const t = setTimeout(() => {
      if (!firstHighlightEl.current) return;
      scrolled.current = true;
      firstHighlightEl.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setTimeout(() => {
        armed.current = true;
      }, 800);
    }, 80);
    return () => clearTimeout(t);
  }, [highlightActive, firstHighlightId, firstPage]);

  useEffect(() => {
    if (!highlightActive) return;
    const dismiss = () => {
      if (!armed.current) return;
      armed.current = false;
      setFading(true);
      setTimeout(() => setHighlightActive(false), 1000);
    };
    window.addEventListener('wheel', dismiss, { passive: true });
    window.addEventListener('touchmove', dismiss, { passive: true });
    window.addEventListener('pointerdown', dismiss);
    return () => {
      window.removeEventListener('wheel', dismiss);
      window.removeEventListener('touchmove', dismiss);
      window.removeEventListener('pointerdown', dismiss);
    };
  }, [highlightActive]);

  // ---- render --------------------------------------------------------------------------------

  const title =
    watch || brandParam
      ? `${watch?.brand ?? brandParam} ${watch?.model ?? modelParam}`.trim()
      : watchQuery.isError
        ? 'Watch'
        : '';
  const subtitle = watch?.ws_code || wsCodeParam || watch?.reference || reference;
  const trend = trendQuery.data;
  const trendChange = trend?.enough_data === false ? null : (trend?.wts_change_pct ?? null);
  const trendSeries =
    trend && (trend.fresh?.series?.length ?? 0) >= 2
      ? trend.fresh.series
      : (trend?.used?.series ?? null);
  const retail = retailQuery.data;
  const retailPct = retail && retail.status === 'ok' ? retail.avg_vs_retail_pct : null;
  const retailTrend = trendOf(retailPct, 0);

  const wtsCount = summary?.wts_count_all_time ?? watch?.wtsCount ?? 0;
  const wtbCount = summary?.wtb_count_all_time ?? watch?.wtbCount ?? 0;

  const retailLink = `/app/market/${encodeURIComponent(id)}/retail?${new URLSearchParams({
    ...(detailWsCode ? { ws_code: detailWsCode } : {}),
    ...(watch?.brand ? { brand: watch.brand } : {}),
    ...(watch?.model ? { model: watch.model } : {}),
    ...(watch?.reference ? { reference: watch.reference } : {}),
  }).toString()}`;

  const locationLabel =
    selectedLocations.length > 0
      ? selectedLocations
          .map((c) => ({ EU: 'EU', AE: 'UAE', US: 'US', HK: 'HK', GB: 'UK' })[c] || c)
          .join(', ')
      : 'Location';
  const yearActive = selectedYears.length > 0 || selectedMonths.length > 0;
  const yearLabel = yearActive
    ? `${selectedMonths.length > 0 ? selectedMonths.map((m) => String(m).padStart(2, '0')).join(',') + '/' : ''}${selectedYears.length > 0 ? selectedYears.join(',') : 'All'}`
    : 'Year';

  const currentYear = new Date().getFullYear();
  const yearOptions = Array.from({ length: 12 }, (_, i) => currentYear - i);
  const otherCountries = locSearch.trim()
    ? ALL_COUNTRIES.filter((c) => c.name.toLowerCase().includes(locSearch.trim().toLowerCase()))
    : [];
  const toggle = <T,>(list: T[], v: T) =>
    list.includes(v) ? list.filter((x) => x !== v) : [...list, v];

  return (
    <div>
      <PageHeader
        back
        title={title || <Skeleton className="h-8 w-64" />}
        subtitle={subtitle}
        actions={
          <>
            <IconButton
              aria-label="Alerts"
              active={alerts.length > 0}
              disabled={!detailWsCode}
              onClick={openAlerts}
            >
              <Bell className="h-5 w-5" fill={alerts.length > 0 ? 'currentColor' : 'none'} />
            </IconButton>
            <IconButton
              aria-label={inWatchlist ? 'Remove from watchlist' : 'Add to watchlist'}
              active={inWatchlist}
              disabled={starBusy}
              onClick={toggleWatchlist}
              className={inWatchlist ? 'text-ws-amber' : undefined}
            >
              <Star className="h-5 w-5" fill={inWatchlist ? 'currentColor' : 'none'} />
            </IconButton>
          </>
        }
      />

      {watchQuery.isError && !watch ? (
        <Card className="p-10 text-center">
          <p className="text-[17px] font-semibold text-ws-text">Watch not found</p>
          <button
            type="button"
            onClick={() => navigate('/app/market')}
            className="mt-3 text-[15px] font-semibold text-ws-blue"
          >
            Back to the market
          </button>
        </Card>
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[340px_minmax(0,1fr)]">
          <div className="space-y-6">
            <Card className="p-5">
              <div className="flex aspect-square items-center justify-center overflow-hidden rounded-2xl bg-ws-bg">
                {watch?.image || watch?.imageThumbnail ? (
                  <img
                    src={watch.image || watch.imageThumbnail}
                    alt={title}
                    className="h-[92%] w-[92%] object-contain"
                  />
                ) : watchQuery.isLoading ? (
                  <Skeleton className="h-full w-full rounded-none" />
                ) : (
                  <span className="text-[13px] font-semibold uppercase tracking-widest text-ws-grey-light">
                    {watch?.brand}
                  </span>
                )}
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Pill tone="wts" size="md">
                  WTS {formatCount(wtsCount)}
                </Pill>
                <Pill tone="wtb" size="md">
                  WTB {formatCount(wtbCount)}
                </Pill>
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() =>
                    document.getElementById('price-trend')?.scrollIntoView({ behavior: 'smooth' })
                  }
                  className="inline-flex h-11 items-center gap-2 rounded-full bg-ws-fill px-4 text-[16px] font-semibold hover:bg-ws-line"
                >
                  <MiniTrendLine
                    points={trendSeries ? trendSeries.map((p) => p.median) : null}
                    change={trendChange}
                  />
                  {trendOf(trendChange) !== 'none' && (
                    <span
                      className={
                        trendOf(trendChange) === 'up'
                          ? 'text-ws-green-text'
                          : trendOf(trendChange) === 'down'
                            ? 'text-ws-red-text'
                            : 'text-ws-grey'
                      }
                    >
                      {formatPercent(trendChange)}
                    </span>
                  )}
                  <ChevronRight className="h-3.5 w-3.5 text-ws-grey-light" />
                </button>
                <button
                  type="button"
                  disabled={!detailWsCode}
                  onClick={() => navigate(retailLink)}
                  className="inline-flex h-11 items-center gap-2 rounded-full bg-ws-fill px-4 text-[16px] font-semibold hover:bg-ws-line disabled:opacity-50"
                >
                  Retail
                  {retailPct !== null && Number.isFinite(retailPct) && (
                    <span
                      className={
                        retailTrend === 'up'
                          ? 'text-ws-green-text'
                          : retailTrend === 'down'
                            ? 'text-ws-red-text'
                            : 'text-ws-grey'
                      }
                    >
                      {formatPercentWhole(retailPct)}
                    </span>
                  )}
                  <ChevronRight className="h-3.5 w-3.5 text-ws-grey-light" />
                </button>
              </div>
            </Card>

            <div id="price-trend">
              <PriceTrendCard wsCode={detailWsCode} initialPeriod={toTrendPeriod(tablePeriod)} />
            </div>
          </div>

          <Card className="p-4 sm:p-5">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <Segmented<'Sell' | 'Buy'>
                value={tab}
                onChange={setTab}
                options={[
                  { value: 'Sell', label: 'WTS' },
                  { value: 'Buy', label: 'WTB' },
                ]}
              />
              <div className="flex flex-wrap items-center gap-2">
                <FilterChip
                  active={selectedLocations.length > 0}
                  label={locationLabel}
                  onOpen={() => setShowLocation(true)}
                  onClear={() => setSelectedLocations([])}
                />
                <FilterChip
                  active={yearActive}
                  label={yearLabel}
                  onOpen={() => setShowYear(true)}
                  onClear={() => {
                    setSelectedYears([]);
                    setSelectedMonths([]);
                  }}
                />
                <SelectChip<SortMode>
                  ariaLabel="Sort"
                  className="rounded-full"
                  value={sortMode}
                  onChange={setSortMode}
                  options={[
                    { value: 'cheapest', label: 'Cheapest' },
                    { value: 'newest', label: 'Newest' },
                  ]}
                />
                <SelectChip<TablePeriod>
                  ariaLabel="Period"
                  className="rounded-full"
                  value={tablePeriod}
                  onChange={setTablePeriod}
                  options={TABLE_PERIODS.map((p) => ({ value: p.value, label: p.label }))}
                />
                <SelectChip
                  ariaLabel="Currency"
                  className="rounded-full"
                  value={currency}
                  options={CURRENCY_OPTIONS}
                  onChange={(c) => void setCurrency(c)}
                />
              </div>
            </div>

            <div className="hidden grid-cols-[1.3fr_1fr_1.2fr_1.2fr_64px] gap-x-4 border-l-4 border-transparent px-3 pb-2 pt-1 text-[14px] font-semibold text-ws-grey md:grid">
              <span>Location</span>
              <span>Details</span>
              <span>Remarks</span>
              <span className="text-right">{tab === 'Buy' ? 'Target' : 'Price'}</span>
              <span className="text-center">Chat</span>
            </div>

            {bookQuery.isLoading ? (
              <div className="space-y-3 py-2">
                {Array.from({ length: 5 }).map((_, i) => (
                  <Skeleton key={i} className="h-14" />
                ))}
              </div>
            ) : bookQuery.isError ? (
              <p className="py-12 text-center text-[15px] text-ws-grey">
                Could not load the listings.{' '}
                <button
                  type="button"
                  className="font-semibold text-ws-blue"
                  onClick={() => bookQuery.refetch()}
                >
                  Try again
                </button>
              </p>
            ) : rows.length === 0 ? (
              <p className="py-12 text-center text-[15px] text-ws-grey">
                {(firstPage?.side_total ?? 0) > 0
                  ? 'No listings match these filters'
                  : `No ${tab === 'Buy' ? 'WTB' : 'WTS'} listings for this watch yet`}
              </p>
            ) : (
              <div className="divide-y divide-ws-border/60">
                {rows.map((order, i) => {
                  const isHighlight = highlightActive && highlightIds.includes(order.id);
                  return (
                    <OrderRow
                      key={order.id || i}
                      order={order}
                      highlighted={isHighlight}
                      fading={fading}
                      rowRef={
                        order.id === firstHighlightId
                          ? (el) => (firstHighlightEl.current = el)
                          : undefined
                      }
                      displayCurrency={currency}
                      converted={convertedPrice(order)}
                      onChat={handleChat}
                    />
                  );
                })}
              </div>
            )}
            {hasNextPage && (
              <div ref={loadMoreRef} className="mt-4 flex justify-center">
                <button
                  type="button"
                  disabled={isFetchingNextPage}
                  onClick={() => void fetchNextPage()}
                  className="h-11 rounded-xl border border-ws-border bg-white px-6 text-[15px] font-semibold text-ws-text hover:bg-ws-fill disabled:opacity-50"
                >
                  {isFetchingNextPage
                    ? 'Loading…'
                    : `Show more (${(firstPage?.total ?? rows.length) - rows.length})`}
                </button>
              </div>
            )}
          </Card>
        </div>
      )}

      <Modal
        open={showLocation}
        title="Location"
        onClose={() => setShowLocation(false)}
        footer={
          <button
            type="button"
            onClick={() => setShowLocation(false)}
            className="h-12 w-full rounded-xl bg-ws-black text-[16px] font-semibold text-white"
          >
            Apply
          </button>
        }
      >
        {selectedLocations.length > 0 && (
          <div className="mb-3 flex flex-wrap gap-2">
            {selectedLocations.map((code) => (
              <button
                key={code}
                type="button"
                onClick={() => setSelectedLocations((p) => p.filter((c) => c !== code))}
                className="inline-flex items-center gap-1.5 rounded-full bg-ws-fill px-3 py-1.5 text-[13px] font-medium"
              >
                {code === 'EU' ? 'EU' : (ALL_COUNTRIES.find((c) => c.code === code)?.name ?? code)}
                <X className="h-3 w-3" />
              </button>
            ))}
          </div>
        )}
        <div className="mb-3 flex h-11 items-center gap-2 rounded-xl bg-ws-fill px-3">
          <Search className="h-4 w-4 text-ws-grey" />
          <input
            value={locSearch}
            onChange={(e) => setLocSearch(e.target.value)}
            placeholder="Search country..."
            className="min-w-0 flex-1 bg-transparent text-[15px] outline-none placeholder:text-ws-grey"
          />
        </div>
        {locSearch.trim() ? (
          otherCountries.map((c) => (
            <OptionRow
              key={c.code}
              selected={selectedLocations.includes(c.code)}
              onClick={() => setSelectedLocations((p) => toggle(p, c.code))}
            >
              <CountryCode code={c.code} />
              {c.name}
            </OptionRow>
          ))
        ) : (
          <>
            <OptionRow
              selected={selectedLocations.length === 0}
              onClick={() => setSelectedLocations([])}
            >
              Worldwide
            </OptionRow>
            {MAIN_LOCATIONS.map((c) => (
              <OptionRow
                key={c.code}
                selected={selectedLocations.includes(c.code)}
                onClick={() => setSelectedLocations((p) => toggle(p, c.code))}
              >
                <CountryCode code={c.code} />
                {c.name}
              </OptionRow>
            ))}
          </>
        )}
      </Modal>

      <Modal
        open={showYear}
        title="Month / Year"
        onClose={() => setShowYear(false)}
        footer={
          <button
            type="button"
            onClick={() => setShowYear(false)}
            className="h-12 w-full rounded-xl bg-ws-black text-[16px] font-semibold text-white"
          >
            Apply
          </button>
        }
      >
        <div className="grid grid-cols-2 gap-4">
          <div>
            <p className="mb-1 text-[13px] font-semibold text-ws-grey">Month</p>
            <OptionRow selected={selectedMonths.length === 0} onClick={() => setSelectedMonths([])}>
              All
            </OptionRow>
            {MONTH_NAMES.map((m, i) => (
              <OptionRow
                key={m}
                selected={selectedMonths.includes(i + 1)}
                onClick={() => setSelectedMonths((p) => toggle(p, i + 1))}
              >
                {m}
              </OptionRow>
            ))}
          </div>
          <div>
            <p className="mb-1 text-[13px] font-semibold text-ws-grey">Year</p>
            <OptionRow selected={selectedYears.length === 0} onClick={() => setSelectedYears([])}>
              All
            </OptionRow>
            {yearOptions.map((y) => (
              <OptionRow
                key={y}
                selected={selectedYears.includes(y)}
                onClick={() => setSelectedYears((p) => toggle(p, y))}
              >
                {y}
              </OptionRow>
            ))}
          </div>
        </div>
      </Modal>

      {detailWsCode && (
        <AlertsModal
          open={alertsOpen}
          onClose={() => setAlertsOpen(false)}
          wsCode={detailWsCode}
          alerts={alerts}
          start={alertsStart}
          onChanged={async () => {
            await alertsQuery.refetch();
          }}
        />
      )}
    </div>
  );
}

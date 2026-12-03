import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { Card, Segmented, Skeleton } from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import { formatPercent, formatPrice, trendOf } from '@/lib/market/format';
import { cn } from '@/lib/utils';
import { api } from '@/services/api';

import {
  DETAIL_PERIODS,
  type DetailPeriod,
  type PriceTrend,
  type TrendPoint,
  type TrendSeries,
  isUnavailableError,
} from './detailTypes';

const W = 560;
const H = 150;
const PAD_Y = 10;
const FRESH = '#3478F6';
const USED = '#AEAEB2';
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function shortDate(iso: string): string {
  const [y, m, d] = iso.split('-').map((part) => parseInt(part, 10));
  if (!y || !m) return iso;
  return d ? `${d} ${MONTHS[m - 1]}` : `${MONTHS[m - 1]} ${y}`;
}

/** Inline SVG line chart: Fresh in blue, Used in grey (no green / red for the lines). */
function TrendChart({ fresh, used }: { fresh: TrendPoint[]; used: TrendPoint[] }) {
  const geo = useMemo(() => {
    const dates = Array.from(new Set([...fresh, ...used].map((p) => p.date))).sort();
    const values = [...fresh, ...used].map((p) => p.median).filter((v) => Number.isFinite(v));
    if (dates.length === 0 || values.length === 0) return null;
    let min = Math.min(...values);
    let max = Math.max(...values);
    const pad = (max - min || max * 0.05 || 1) * 0.15;
    min -= pad;
    max += pad;
    const xFor = (date: string) =>
      dates.length === 1 ? W / 2 : (dates.indexOf(date) / (dates.length - 1)) * W;
    const yFor = (v: number) => PAD_Y + (1 - (v - min) / (max - min)) * (H - PAD_Y * 2);
    const toPts = (series: TrendPoint[]) =>
      series
        .filter((p) => Number.isFinite(p.median))
        .sort((a, b) => (a.date < b.date ? -1 : 1))
        .map((p) => ({ x: xFor(p.date), y: yFor(p.median) }));
    const toPath = (pts: Array<{ x: number; y: number }>) =>
      pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
    const f = toPts(fresh);
    const u = toPts(used);
    return {
      freshPath: toPath(f),
      usedPath: toPath(u),
      freshLast: f[f.length - 1],
      usedLast: u[u.length - 1],
      freshArea: f.length > 1 ? `${toPath(f)} L${f[f.length - 1].x} ${H} L${f[0].x} ${H} Z` : null,
      first: dates[0],
      last: dates[dates.length - 1],
      ticks: [0, 1, 2].map((i) => PAD_Y + (i / 2) * (H - PAD_Y * 2)),
    };
  }, [fresh, used]);

  if (!geo) return <div className="h-[150px]" />;
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="block h-[150px] w-full" preserveAspectRatio="none">
        <defs>
          <linearGradient id="ws-fresh-area" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={FRESH} stopOpacity="0.12" />
            <stop offset="1" stopColor={FRESH} stopOpacity="0" />
          </linearGradient>
        </defs>
        {geo.ticks.map((y) => (
          <line
            key={y}
            x1="0"
            x2={W}
            y1={y}
            y2={y}
            stroke="#E9E9EB"
            strokeDasharray="3 4"
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {geo.freshArea && <path d={geo.freshArea} fill="url(#ws-fresh-area)" />}
        {geo.usedPath && (
          <path
            d={geo.usedPath}
            fill="none"
            stroke={USED}
            strokeWidth="2"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        )}
        {geo.freshPath && (
          <path
            d={geo.freshPath}
            fill="none"
            stroke={FRESH}
            strokeWidth="2.5"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        )}
      </svg>
      <div className="mt-1 flex justify-between text-[12px] text-ws-grey">
        <span>{shortDate(geo.first)}</span>
        <span>{shortDate(geo.last)}</span>
      </div>
    </div>
  );
}

function changeClass(value: number | null | undefined): string {
  const t = trendOf(value);
  return t === 'up' ? 'text-ws-green-text' : t === 'down' ? 'text-ws-red-text' : 'text-ws-grey';
}

function ValueBox({
  label,
  color,
  series,
  currency,
}: {
  label: string;
  color: string;
  series: TrendSeries | undefined;
  currency: string;
}) {
  const change = series?.change_pct;
  return (
    <div className="min-w-0 flex-1 rounded-xl bg-ws-bg px-3.5 py-2.5">
      <div className="flex items-center gap-1.5 text-[13px] text-ws-grey">
        <span className="h-0.5 w-3.5 rounded-full" style={{ backgroundColor: color }} />
        {label}
      </div>
      <p className="truncate text-[17px] font-bold text-ws-text">
        {formatPrice(series?.median ?? null, currency)}
      </p>
      {typeof change === 'number' && Number.isFinite(change) && (
        <p className={cn('text-[13px] font-semibold', changeClass(change))}>
          {trendOf(change) === 'flat' ? '0,0%' : formatPercent(change)}
        </p>
      )}
    </div>
  );
}

/** "Price trend / Median" card: period switch, Fresh + Used medians, line chart. */
export function PriceTrendCard({
  wsCode,
  initialPeriod,
}: {
  wsCode: string | null | undefined;
  initialPeriod: DetailPeriod;
}) {
  const { currency } = useCurrency();
  const [period, setPeriod] = useState<DetailPeriod>(initialPeriod);

  const q = useQuery({
    queryKey: ['market', 'trend', wsCode, period, currency],
    enabled: !!wsCode,
    retry: (count, error) => !isUnavailableError(error) && count < 1,
    queryFn: async () =>
      (
        await api.get(`/market/detail/${encodeURIComponent(wsCode ?? '')}/trend`, {
          params: { period, currency },
        })
      ).data as PriceTrend,
  });
  const data = q.data;
  const enough =
    !!data &&
    data.enough_data &&
    (data.fresh?.series?.length ?? 0) + (data.used?.series?.length ?? 0) > 0;
  const cur = data?.currency || currency;

  return (
    <Card className="p-5">
      <div className="mb-3 flex items-baseline justify-between">
        <h2 className="text-[19px] font-bold text-ws-text">Price trend</h2>
        <span className="text-[14px] text-ws-grey">Median</span>
      </div>
      <Segmented<DetailPeriod>
        size="sm"
        className="mb-3 flex w-full"
        options={DETAIL_PERIODS}
        value={period}
        onChange={setPeriod}
      />
      {q.isLoading ? (
        <div className="space-y-3">
          <div className="flex gap-3">
            <Skeleton className="h-[72px] flex-1" />
            <Skeleton className="h-[72px] flex-1" />
          </div>
          <Skeleton className="h-[150px]" />
        </div>
      ) : q.isError && isUnavailableError(q.error) ? (
        <p className="py-8 text-center text-[14px] text-ws-grey">
          Price trend is on its way. Median prices for Fresh and Used watches will appear here soon.
        </p>
      ) : q.isError ? (
        <p className="py-8 text-center text-[14px] text-ws-grey">Could not load the price trend.</p>
      ) : !enough ? (
        <p className="py-8 text-center text-[14px] text-ws-grey">
          Not enough data yet. There are not enough listings in this period to show a price trend.
        </p>
      ) : (
        <>
          <div className="mb-3 flex gap-3">
            <ValueBox label="Fresh" color={FRESH} series={data?.fresh} currency={cur} />
            <ValueBox label="Used" color={USED} series={data?.used} currency={cur} />
          </div>
          <TrendChart fresh={data?.fresh?.series ?? []} used={data?.used?.series ?? []} />
        </>
      )}
    </Card>
  );
}

/** Mini line for the trend chip in the hero card. */
export function MiniTrendLine({
  points,
  change,
}: {
  points: number[] | null;
  change: number | null | undefined;
}) {
  const trend = trendOf(change);
  const color = trend === 'up' ? '#34C759' : trend === 'down' ? '#FF3B30' : '#AEAEB2';
  let values = (points ?? []).filter((v) => Number.isFinite(v));
  if (values.length < 2) {
    values = trend === 'down' ? [1, 0.6, 0.7, 0] : trend === 'flat' ? [0.5, 0.5] : [0, 0.4, 0.3, 1];
  }
  const min = Math.min(...values);
  const range = Math.max(...values) - min || 1;
  const w = 34;
  const h = 16;
  const d = values
    .map((v, i) => {
      const x = 1.5 + (i / (values.length - 1)) * (w - 3);
      const y = 1.5 + (1 - (v - min) / range) * (h - 3);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(' ');
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden>
      <path
        d={d}
        fill="none"
        stroke={color}
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

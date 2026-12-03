import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Bell, MessageCircle, Watch } from 'lucide-react';

import { Card, CountryCode, EmptyState, PageHeader, Pill, Skeleton } from '@/components/ws/ui';
import { useRefreshActivityBadge } from '@/hooks/useActivityUnread';
import { cn } from '@/lib/utils';
import { watchPath } from '@/lib/market/navigation';
import { formatAge, formatPrice } from '@/lib/market/format';
import { api } from '@/services/api';

import { groupByDay, toActivityEntries, type ActivityEntry } from './activityModel';

const PAGE_SIZE = 50;

function detailParts(entry: ActivityEntry): string {
  const d = entry.data;
  const parts: string[] = [];
  if (d.year) parts.push(`${d.year}${d.kind === 'wtb' || d.year_plus ? '+' : ''}`);
  if (d.condition) parts.push(d.condition);
  return parts.join(' · ');
}

function openWhatsApp(phone: string | null | undefined) {
  const digits = (phone || '').replace(/[^0-9]/g, '');
  if (!digits) return;
  window.open(`https://wa.me/${digits}`, '_blank', 'noopener,noreferrer');
}

function ActivityRow({
  entry,
  onOpen,
}: {
  entry: ActivityEntry;
  onOpen: (entry: ActivityEntry) => void;
}) {
  const d = entry.data;
  const unread = !entry.read;
  const priceValue =
    d.price !== null && d.currency
      ? formatPrice(d.price, d.currency)
      : d.kind === 'wtb'
        ? '/'
        : '–';
  const line2 = detailParts(entry);
  const country = d.country_code ? null : d.country_name;

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onOpen(entry)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onOpen(entry);
        }
      }}
      className="flex cursor-pointer items-start gap-3 border-b border-ws-border px-4 py-4 last:border-b-0 hover:bg-ws-fill/50 sm:px-5"
    >
      <div className="flex w-3 shrink-0 justify-center pt-5">
        {unread && <span className="h-2 w-2 rounded-full bg-ws-blue" aria-label="Unread" />}
      </div>
      <div className="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-ws-fill">
        {d.thumbnail ? (
          <img src={d.thumbnail} alt="" className="h-[86%] w-[86%] object-contain" loading="lazy" />
        ) : (
          <Watch className="h-6 w-6 text-ws-grey/50" />
        )}
      </div>
      <div className="min-w-0 flex-1">
        <p
          className={cn(
            'truncate text-[16px] text-ws-text',
            unread ? 'font-bold' : 'font-semibold'
          )}
        >
          {d.ws_code || d.reference}
          {d.brand || d.model ? (
            <span className="ml-2 font-normal text-ws-grey">
              {[d.brand, d.model].filter(Boolean).join(' ')}
            </span>
          ) : null}
        </p>
        {(d.country_code || country || line2) && (
          <p className="mt-0.5 flex items-center gap-1.5 truncate text-[13px] text-ws-grey">
            {d.country_code && <CountryCode code={d.country_code} />}
            <span className="truncate">{[country, line2].filter(Boolean).join(' · ')}</span>
          </p>
        )}
        <p className="mt-0.5 truncate text-[13px] text-ws-grey">
          {d.kind === 'wts' ? 'Price: ' : 'Target: '}
          <span className="font-bold text-ws-text">{priceValue}</span>
          {d.count > 1 && <span className="text-ws-grey/70"> · +{d.count - 1} more</span>}
        </p>
        <div className="mt-2">
          <Pill tone={d.kind} size="xs">
            {d.kind.toUpperCase()}
          </Pill>
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-center pt-1">
        <button
          type="button"
          aria-label="Chat with dealer"
          title={d.dealer_phone ? 'Chat with dealer on WhatsApp' : 'No dealer contact'}
          disabled={!d.dealer_phone}
          onClick={(e) => {
            e.stopPropagation();
            openWhatsApp(d.dealer_phone);
          }}
          className="flex h-10 w-10 items-center justify-center rounded-full bg-ws-fill text-ws-text transition hover:bg-ws-line disabled:opacity-40"
        >
          <MessageCircle className="h-5 w-5" />
        </button>
        <span className="mt-1.5 text-[11px] text-ws-grey">{formatAge(entry.created_at)}</span>
      </div>
    </div>
  );
}

function RowSkeleton() {
  return (
    <div className="flex items-start gap-3 border-b border-ws-border px-5 py-4 last:border-b-0">
      <div className="w-3" />
      <Skeleton className="h-14 w-14 rounded-xl" />
      <div className="flex-1 space-y-2">
        <Skeleton className="h-4 w-2/5" />
        <Skeleton className="h-3 w-3/5" />
        <Skeleton className="h-3 w-1/2" />
        <Skeleton className="h-4 w-10" />
      </div>
      <Skeleton className="h-10 w-10 rounded-full" />
    </div>
  );
}

export function ActivityPage() {
  const navigate = useNavigate();
  const refreshBadge = useRefreshActivityBadge();
  const [entries, setEntries] = useState<ActivityEntry[] | null>(null);
  const [error, setError] = useState(false);
  const [hasMore, setHasMore] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const entriesRef = useRef<ActivityEntry[] | null>(null);
  entriesRef.current = entries;

  const load = useCallback(async () => {
    try {
      const res = await api.get('/notifications', {
        params: { type: 'alert_match', limit: PAGE_SIZE, offset: 0 },
      });
      const list = toActivityEntries(res.data);
      setEntries(list);
      setHasMore(list.length >= PAGE_SIZE);
      setError(false);
    } catch {
      if (!entriesRef.current) setError(true);
    }
  }, []);

  useEffect(() => {
    load();
    refreshBadge();
    const onFocus = () => {
      load();
      refreshBadge();
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [load, refreshBadge]);

  const updateRead = (predicate: (e: ActivityEntry) => boolean) =>
    setEntries((prev) => prev?.map((e) => (predicate(e) ? { ...e, read: true } : e)) ?? prev);

  const openEntry = (entry: ActivityEntry) => {
    if (!entry.read) {
      updateRead((e) => e.id === entry.id);
      api
        .post(`/notifications/${entry.id}/read`)
        .catch(() => {})
        .finally(refreshBadge);
    }
    const d = entry.data;
    const path = watchPath({
      id: d.watch_id || d.ws_code || d.reference,
      wsCode: d.ws_code,
      reference: d.reference,
      brand: d.brand,
      model: d.model,
      highlight: d.order_ids,
      side: d.kind,
    });
    if (path) navigate(path);
  };

  const markAllRead = () => {
    updateRead(() => true);
    api
      .post('/notifications/read-all', null, { params: { type: 'alert_match' } })
      .catch(() => {})
      .finally(refreshBadge);
  };

  const loadMore = async () => {
    if (!hasMore || loadingMore || !entries) return;
    setLoadingMore(true);
    try {
      const res = await api.get('/notifications', {
        params: { type: 'alert_match', limit: PAGE_SIZE, offset: entries.length },
      });
      const next = toActivityEntries(res.data);
      setEntries((prev) => [...(prev ?? []), ...next]);
      setHasMore(next.length >= PAGE_SIZE);
    } catch {
      setHasMore(false);
    } finally {
      setLoadingMore(false);
    }
  };

  const hasUnread = !!entries?.some((e) => !e.read);
  const sections = groupByDay(entries ?? []);

  return (
    <div className="mx-auto w-full max-w-[900px]">
      <PageHeader
        title="Activity"
        actions={
          <>
            <Link
              to="/app/alerts"
              className="inline-flex items-center gap-1.5 text-[15px] font-medium text-ws-blue hover:underline"
            >
              <Bell className="h-4 w-4" />
              <span className="hidden sm:inline">Manage alerts</span>
              <span className="sm:hidden">Alerts</span>
            </Link>
            <button
              type="button"
              onClick={markAllRead}
              disabled={!hasUnread}
              className="text-[15px] font-medium text-ws-blue hover:underline disabled:opacity-40 disabled:hover:no-underline"
            >
              Mark all read
            </button>
          </>
        }
      />

      {entries === null && !error ? (
        <Card>
          {Array.from({ length: 5 }).map((_, i) => (
            <RowSkeleton key={i} />
          ))}
        </Card>
      ) : error ? (
        <Card>
          <EmptyState
            title="Could not load activity"
            text="Check your connection and try again."
            action={
              <button
                type="button"
                onClick={() => {
                  setError(false);
                  load();
                }}
                className="text-[15px] font-semibold text-ws-blue"
              >
                Retry
              </button>
            }
          />
        </Card>
      ) : sections.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Bell className="h-6 w-6" />}
            title="No activity yet"
            text="New listings that match your alerts show up here."
          />
        </Card>
      ) : (
        <>
          {sections.map((section) => (
            <section key={section.title} className="mb-5">
              <h2 className="mb-2 px-1 text-[13px] font-medium text-ws-grey">{section.title}</h2>
              <Card className="overflow-hidden">
                {section.data.map((entry) => (
                  <ActivityRow key={entry.id} entry={entry} onOpen={openEntry} />
                ))}
              </Card>
            </section>
          ))}
          {hasMore && (
            <div className="flex justify-center pb-8">
              <button
                type="button"
                onClick={loadMore}
                disabled={loadingMore}
                className="rounded-xl border border-ws-border bg-white px-5 py-2.5 text-[15px] font-semibold text-ws-text hover:bg-ws-fill disabled:opacity-50"
              >
                {loadingMore ? 'Loading…' : 'Load more'}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

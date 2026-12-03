import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';

import { Skeleton } from '@/components/ws/ui';
import { WatchCard } from '@/features/app/market/WatchCard';
import { toCards, watchlistToCards, type MarketCardData } from '@/lib/market/types';
import { api } from '@/services/api';

import { RecentlyViewed } from './RecentlyViewed';
import { SubscriptionGate } from './SubscriptionGate';
import { WatchlistEmpty } from './WatchlistEmpty';

const WATCHLIST_PREVIEW = 4;
const GRID = 'grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4';

export function HomePage() {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');

  const watchlist = useQuery<MarketCardData[]>({
    queryKey: ['home', 'watchlist'],
    queryFn: async () => watchlistToCards((await api.get('/profile/watchlist')).data),
  });
  const recent = useQuery<MarketCardData[]>({
    queryKey: ['home', 'recently-viewed'],
    queryFn: async () => toCards((await api.get('/profile/recently-viewed')).data).slice(0, 5),
  });

  const watchItems = watchlist.data ?? [];
  const recentItems = recent.data ?? [];

  const onSearch = (e: FormEvent) => {
    e.preventDefault();
    const q = query.trim();
    navigate(q ? `/app/market?q=${encodeURIComponent(q)}` : '/app/market');
  };

  return (
    <SubscriptionGate feature="home">
      <form onSubmit={onSearch} className="mb-6">
        <label className="flex h-[52px] items-center gap-3 rounded-2xl border border-ws-border bg-white px-4">
          <Search className="h-5 w-5 text-ws-grey" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search reference, model or brand"
            className="min-w-0 flex-1 bg-transparent text-[16px] text-ws-text placeholder:text-ws-grey focus:outline-none"
          />
        </label>
      </form>

      <section>
        <div className="mb-3 flex items-center justify-between">
          <h1 className="text-[28px] font-bold tracking-tight text-ws-text sm:text-[32px]">
            Watchlist
          </h1>
          {watchItems.length > 0 && (
            <Link
              to="/app/account/favorites"
              className="text-[15px] font-medium text-ws-blue-text hover:underline"
            >
              See all
            </Link>
          )}
        </div>

        {watchlist.isLoading ? (
          <div className={GRID}>
            {Array.from({ length: WATCHLIST_PREVIEW }).map((_, i) => (
              <Skeleton key={i} className="h-72 rounded-2xl" />
            ))}
          </div>
        ) : watchItems.length > 0 ? (
          <div className={GRID}>
            {watchItems.slice(0, WATCHLIST_PREVIEW).map((card, index) => (
              <WatchCard key={`${card.id}-${index}`} card={card} />
            ))}
          </div>
        ) : (
          <WatchlistEmpty />
        )}
      </section>

      {recentItems.length > 0 && (
        <section className="mt-9">
          <h2 className="mb-3 text-[22px] font-bold text-ws-text">Recently viewed</h2>
          <RecentlyViewed items={recentItems} />
        </section>
      )}
    </SubscriptionGate>
  );
}

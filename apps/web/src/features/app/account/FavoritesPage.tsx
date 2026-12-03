import { useQuery } from '@tanstack/react-query';

import { PageHeader, Skeleton } from '@/components/ws/ui';
import { WatchCard } from '@/features/app/market/WatchCard';
import { WatchlistEmpty } from '@/features/app/home/WatchlistEmpty';
import { watchlistToCards, type MarketCardData } from '@/lib/market/types';
import { api } from '@/services/api';

const GRID = 'grid grid-cols-2 gap-3 sm:gap-4 md:grid-cols-3 xl:grid-cols-4';

/** Watchlist, every entry as a Market card ("See all" on Home; mobile profile/favorites.tsx). */
export function FavoritesPage() {
  const watchlist = useQuery<MarketCardData[]>({
    queryKey: ['home', 'watchlist'],
    queryFn: async () => watchlistToCards((await api.get('/profile/watchlist')).data),
  });

  return (
    <>
      <PageHeader title="Watchlist" back="/app" />
      {watchlist.isLoading ? (
        <div className={GRID}>
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-72 rounded-2xl" />
          ))}
        </div>
      ) : (watchlist.data ?? []).length > 0 ? (
        <div className={GRID}>
          {(watchlist.data ?? []).map((card, i) => (
            <WatchCard key={`${card.id}-${i}`} card={card} />
          ))}
        </div>
      ) : (
        <WatchlistEmpty />
      )}
    </>
  );
}

import { Link } from 'react-router-dom';
import { Star } from 'lucide-react';

import { Card, EmptyState } from '@/components/ws/ui';

/** Empty watchlist (mobile H2): short hint and a "Browse market" button. */
export function WatchlistEmpty() {
  return (
    <Card>
      <EmptyState
        icon={<Star className="h-6 w-6" />}
        title="Your watchlist is empty"
        text="Start following a reference to see its market here."
        action={
          <Link
            to="/app/market"
            className="inline-flex h-12 items-center justify-center rounded-xl bg-ws-black px-6 text-[16px] font-semibold text-white transition hover:bg-black"
          >
            Browse market
          </Link>
        }
      />
    </Card>
  );
}

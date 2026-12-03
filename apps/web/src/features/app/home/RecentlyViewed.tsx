import { Link } from 'react-router-dom';
import { ChevronRight, Watch } from 'lucide-react';

import { Card, Pill } from '@/components/ws/ui';
import { formatPercent, trendOf } from '@/lib/market/format';
import { type MarketCardData } from '@/lib/market/types';
import { watchPath } from '@/lib/market/navigation';

function ChangeChip({ value }: { value: number | null }) {
  const trend = trendOf(value);
  return (
    <Pill tone={trend === 'up' ? 'up' : trend === 'down' ? 'down' : 'neutral'} size="xs">
      {formatPercent(value)}
    </Pill>
  );
}

/** One white box with the last 5 opened watches, newest on top (mobile H1). */
export function RecentlyViewed({ items }: { items: MarketCardData[] }) {
  return (
    <Card className="overflow-hidden">
      {items.slice(0, 5).map((card, index) => {
        const uri = card.thumbnail || card.image;
        const to = watchPath({
          id: card.id,
          wsCode: card.ws_code,
          reference: card.reference,
          brand: card.brand,
          model: card.model,
        });
        return (
          <Link
            key={`${card.id}-${index}`}
            to={to ?? '/app/market'}
            className={`flex items-center gap-3 px-3 py-2.5 transition hover:bg-ws-fill/50 ${
              index > 0 ? 'border-t border-ws-border' : ''
            }`}
          >
            <div className="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-[10px] bg-ws-fill">
              {uri ? (
                <img src={uri} alt="" className="h-[86%] w-[86%] object-contain" loading="lazy" />
              ) : (
                <Watch className="h-6 w-6 text-ws-grey/40" />
              )}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-[15px] font-semibold text-ws-text">
                {card.ws_code || card.reference}
              </p>
              <p className="truncate text-[13px] text-ws-grey">
                {[card.brand, card.model].filter(Boolean).join(' ')}
              </p>
            </div>
            <ChangeChip value={card.change_1m_pct} />
            <ChevronRight className="h-4 w-4 text-ws-grey/60" />
          </Link>
        );
      })}
    </Card>
  );
}

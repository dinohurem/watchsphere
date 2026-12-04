import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { Pill } from '@/components/ws/ui';
import { formatCount, formatPercent, trendOf } from '@/lib/market/format';
import { watchPath } from '@/lib/market/navigation';
import type { MarketCardData } from '@/lib/market/types';

/** 1M change badge: green up, red down, grey dash for 0 / no data. */
function ChangeBadge({ value }: { value: number | null }) {
  const trend = trendOf(value);
  return (
    <Pill tone={trend === 'up' ? 'up' : trend === 'down' ? 'down' : 'neutral'} size="xs">
      {formatPercent(value)}
    </Pill>
  );
}

/** Market grid card (design page 3): image, change badge, brand / model / reference, counts. */
export function WatchCard({ card }: { card: MarketCardData }) {
  // 400 px thumbnail in the grid; the full image only if the thumbnail cannot be loaded.
  const [thumbFailed, setThumbFailed] = useState(false);
  const uri = (!thumbFailed && card.thumbnail) || card.image;
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setThumbFailed(false);
    setFailed(false);
  }, [card.thumbnail, card.image]);

  const to = watchPath({
    id: card.ws_code || card.id,
    wsCode: card.ws_code,
    reference: card.reference,
    brand: card.brand,
    model: card.model,
  });

  const body = (
    <>
      <div className="relative flex aspect-[4/3] items-center justify-center bg-ws-bg">
        {uri && !failed ? (
          <img
            src={uri}
            alt={`${card.brand} ${card.model}`}
            loading="lazy"
            onError={() =>
              uri === card.thumbnail && card.image ? setThumbFailed(true) : setFailed(true)
            }
            className="h-[92%] w-[82%] object-contain"
          />
        ) : (
          <span className="text-[13px] font-semibold uppercase tracking-widest text-ws-grey-light">
            {card.brand}
          </span>
        )}
        <div className="absolute right-3 top-3">
          <ChangeBadge value={card.change_1m_pct} />
        </div>
      </div>
      <div className="px-4 pb-4 pt-3.5">
        <p className="truncate text-[15px] font-semibold text-ws-text">{card.brand}</p>
        <p className="mt-0.5 truncate text-[15px] text-ws-text">{card.model || ' '}</p>
        <p className="mt-0.5 truncate text-[15px] text-ws-grey">{card.ws_code || card.reference}</p>
        <div className="mt-3 flex gap-1.5">
          <Pill tone="wts">WTS {formatCount(card.wts_count)}</Pill>
          <Pill tone="wtb">WTB {formatCount(card.wtb_count)}</Pill>
        </div>
      </div>
    </>
  );

  const cls =
    'block overflow-hidden rounded-2xl border border-ws-border bg-ws-card transition hover:shadow-md';
  return to ? (
    <Link to={to} className={cls}>
      {body}
    </Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

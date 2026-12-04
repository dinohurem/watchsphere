import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { api } from '@/services/api';

interface LimitValues {
  produced_from: string;
  produced_until: string;
  price_floor: string;
  price_ceiling: string;
}

interface RuleRef {
  id: string;
  name?: string;
  active: boolean;
  then: { action: string; ws_code?: string };
}

const input =
  'w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-primary focus:border-transparent';

/**
 * Matching limits of a watch (production years, USD floor / ceiling) and the matching rules that
 * have it in scope or as target. An offer outside the limits goes to review.
 */
export function MatchingLimitFields({
  value,
  onChange,
  wsCode,
}: {
  value: LimitValues;
  onChange: (patch: Partial<LimitValues>) => void;
  wsCode?: string | null;
}) {
  const [rules, setRules] = useState<RuleRef[] | null>(null);

  useEffect(() => {
    const code = (wsCode || '').trim();
    if (!code) {
      setRules(null);
      return;
    }
    let cancelled = false;
    api
      .get('/admin/matching-rules', { params: { ws_code: code } })
      .then((res) => {
        if (!cancelled) setRules(res.data.rules || []);
      })
      .catch(() => {
        if (!cancelled) setRules(null);
      });
    return () => {
      cancelled = true;
    };
  }, [wsCode]);

  return (
    <div className="space-y-3 rounded-lg border border-gray-200 p-4">
      <div>
        <h3 className="text-sm font-semibold text-gray-800">Matching limits</h3>
        <p className="text-xs text-gray-500">
          Offers with a year outside the production years, or a USD price outside floor / ceiling,
          go to review instead of becoming orders. Empty = no limit.
        </p>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <label className="block text-xs text-gray-600">
          Produced from (year)
          <input
            className={input}
            inputMode="numeric"
            value={value.produced_from}
            onChange={(e) => onChange({ produced_from: e.target.value })}
            placeholder="e.g. 2021"
          />
        </label>
        <label className="block text-xs text-gray-600">
          Produced until (year)
          <input
            className={input}
            inputMode="numeric"
            value={value.produced_until}
            onChange={(e) => onChange({ produced_until: e.target.value })}
          />
        </label>
        <label className="block text-xs text-gray-600">
          Price floor (USD)
          <input
            className={input}
            inputMode="numeric"
            value={value.price_floor}
            onChange={(e) => onChange({ price_floor: e.target.value })}
            placeholder="e.g. 70000"
          />
        </label>
        <label className="block text-xs text-gray-600">
          Price ceiling (USD)
          <input
            className={input}
            inputMode="numeric"
            value={value.price_ceiling}
            onChange={(e) => onChange({ price_ceiling: e.target.value })}
          />
        </label>
      </div>
      {rules && (
        <div>
          <h4 className="text-xs font-semibold text-gray-700">Rules for this watch</h4>
          {rules.length === 0 ? (
            <p className="text-xs text-gray-500">
              No matching rule has this watch in scope or as target.
            </p>
          ) : (
            <ul className="mt-1 space-y-0.5 text-xs">
              {rules.map((r) => (
                <li key={r.id} className={r.active ? '' : 'opacity-50'}>
                  <Link
                    to={`/admin/matching-rules?q=${encodeURIComponent(r.id)}`}
                    className="text-indigo-600 hover:underline"
                  >
                    {r.id}
                  </Link>{' '}
                  <span className="text-gray-500">
                    {r.then.action}
                    {r.then.ws_code ? ` → ${r.then.ws_code}` : ''}
                    {r.active ? '' : ' (off)'}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

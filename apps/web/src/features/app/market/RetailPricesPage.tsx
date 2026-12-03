import { useQuery } from '@tanstack/react-query';
import { useParams, useSearchParams } from 'react-router-dom';

import {
  Card,
  CountryCode,
  CURRENCY_OPTIONS,
  EmptyState,
  PageHeader,
  SelectChip,
  Skeleton,
} from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import { formatApprox, formatPercentWhole, formatPrice, trendOf } from '@/lib/market/format';
import { cn } from '@/lib/utils';
import { api } from '@/services/api';

import { type RetailComparison, type RetailCountry } from './detailTypes';

/** Fixed order of the 13 countries, shown when the endpoint has nothing (list never jumps). */
const FALLBACK_COUNTRIES: Array<
  Pick<RetailCountry, 'code' | 'name' | 'tax_label' | 'list_currency'>
> = [
  { code: 'HK', name: 'Hong Kong', tax_label: 'no VAT', list_currency: 'HKD' },
  { code: 'DE', name: 'Germany', tax_label: 'incl. 19% VAT', list_currency: 'EUR' },
  { code: 'AE', name: 'UAE', tax_label: 'incl. 5% VAT', list_currency: 'AED' },
  { code: 'US', name: 'United States', tax_label: 'excl. sales tax', list_currency: 'USD' },
  { code: 'GB', name: 'UK', tax_label: 'incl. 20% VAT', list_currency: 'GBP' },
  { code: 'CN', name: 'China', tax_label: 'incl. 13% VAT', list_currency: 'CNY' },
  { code: 'CH', name: 'Switzerland', tax_label: 'incl. 8.1% VAT', list_currency: 'CHF' },
  { code: 'IT', name: 'Italy', tax_label: 'incl. 22% VAT', list_currency: 'EUR' },
  { code: 'ES', name: 'Spain', tax_label: 'incl. 21% VAT', list_currency: 'EUR' },
  { code: 'AT', name: 'Austria', tax_label: 'incl. 20% VAT', list_currency: 'EUR' },
  { code: 'FR', name: 'France', tax_label: 'incl. 20% VAT', list_currency: 'EUR' },
  { code: 'JP', name: 'Japan', tax_label: 'incl. 10% VAT', list_currency: 'JPY' },
  { code: 'SG', name: 'Singapore', tax_label: 'incl. 9% GST', list_currency: 'SGD' },
];

function pctClass(value: number | null | undefined): string {
  const t = trendOf(value, 0);
  return t === 'up' ? 'text-ws-green-text' : t === 'down' ? 'text-ws-red-text' : 'text-ws-grey';
}

export function RetailPricesPage() {
  const { id: rawId } = useParams<{ id: string }>();
  const [sp] = useSearchParams();
  const id = rawId ? decodeURIComponent(rawId) : '';
  const wsCode = sp.get('ws_code') || id;
  const { currency, setCurrency } = useCurrency();

  // Title line: brand / model / reference from the link, else from the aggregated endpoint.
  const hasTitleParams = !!(sp.get('brand') && sp.get('model'));
  const info = useQuery({
    queryKey: ['market', 'aggregated', wsCode],
    enabled: !!wsCode && !hasTitleParams,
    staleTime: 5 * 60_000,
    queryFn: async () => (await api.get(`/market/aggregated/${encodeURIComponent(wsCode)}`)).data,
  });
  const brand = sp.get('brand') || info.data?.brand || '';
  const model = sp.get('model') || info.data?.model || '';
  const reference = sp.get('reference') || info.data?.reference || '';
  const subtitle = [[brand, model].filter(Boolean).join(' '), reference || wsCode]
    .filter(Boolean)
    .join(' · ');

  const retail = useQuery({
    queryKey: ['market', 'retail', wsCode, currency],
    enabled: !!wsCode,
    queryFn: async () =>
      (
        await api.get(`/market/detail/${encodeURIComponent(wsCode)}/retail`, {
          params: { currency },
        })
      ).data as RetailComparison,
  });

  const data = retail.data;
  const loading = retail.isLoading;
  const status: RetailComparison['status'] = data?.status ?? 'no_data';
  const avg = data?.avg_vs_retail_pct ?? null;
  const hasAvg = status === 'ok' && avg !== null && Number.isFinite(avg);
  const avgTrend = trendOf(avg, 0);
  const rows: RetailCountry[] =
    data?.countries && data.countries.length > 0
      ? data.countries
      : FALLBACK_COUNTRIES.map((c) => ({
          ...c,
          list_price: null,
          list_price_converted: null,
          vs_retail_pct: null,
          status: status === 'discontinued' ? 'discontinued' : 'no_data',
        }));

  const label =
    status === 'discontinued' && !loading
      ? 'Market vs. retail – discontinued'
      : !hasAvg && !loading
        ? 'Market vs. retail – no data'
        : 'Market vs. retail';

  return (
    <div className="mx-auto max-w-[900px]">
      <PageHeader title="Retail prices" subtitle={subtitle} back />

      <Card className="flex items-center justify-between gap-4 px-6 py-7">
        <p className="text-[18px] font-semibold text-ws-text">{label}</p>
        {hasAvg ? (
          <div className="text-right">
            <p className={cn('text-[40px] font-bold leading-none', pctClass(avg))}>
              {formatPercentWhole(avg)}
            </p>
            <p className={cn('mt-1 text-[15px]', pctClass(avg))}>
              {avgTrend === 'down'
                ? 'below retail'
                : avgTrend === 'up'
                  ? 'above retail'
                  : 'at retail'}
            </p>
          </div>
        ) : loading ? (
          <Skeleton className="h-10 w-24" />
        ) : null}
      </Card>

      <div className="my-5">
        <SelectChip
          ariaLabel="Currency"
          value={currency}
          options={CURRENCY_OPTIONS}
          onChange={(c) => void setCurrency(c)}
        />
      </div>

      {retail.isError && !data && (
        <Card>
          <EmptyState title="Could not load retail prices" text="Please try again later." />
        </Card>
      )}

      <Card className="overflow-hidden">
        <div className="flex items-center gap-2 border-b border-ws-border px-4 py-3.5 text-[14px] font-semibold text-ws-grey sm:gap-3 sm:px-6">
          <span className="flex-1">Country</span>
          <span className="shrink-0 text-right sm:w-40">Retail price</span>
          <span className="w-12 shrink-0 text-right sm:w-16">Market</span>
        </div>
        {rows.map((row, index) => {
          const rowStatus = loading ? 'loading' : row.status;
          return (
            <div
              key={row.code}
              className={cn(
                'flex items-center gap-2 px-4 py-3.5 sm:gap-3 sm:px-6',
                index > 0 && 'border-t border-ws-border'
              )}
            >
              <CountryCode code={row.code} className="w-9 shrink-0" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-[16px] font-semibold text-ws-text">{row.name}</p>
                <p className="truncate text-[14px] text-ws-grey">{row.tax_label}</p>
              </div>
              {rowStatus === 'loading' ? (
                <Skeleton className="h-4 w-24" />
              ) : rowStatus === 'ok' && row.list_price !== null ? (
                <>
                  <div className="shrink-0 text-right sm:w-40">
                    <p className="whitespace-nowrap text-[15px] font-bold text-ws-text sm:text-[16px]">
                      {formatPrice(row.list_price, row.list_currency)}
                    </p>
                    {row.list_currency !== currency && row.list_price_converted !== null && (
                      <p className="whitespace-nowrap text-[13px] text-ws-grey">
                        {formatApprox(row.list_price_converted, currency)}
                      </p>
                    )}
                  </div>
                  <span
                    className={cn(
                      'w-12 shrink-0 text-right text-[15px] font-semibold sm:w-16 sm:text-[16px]',
                      pctClass(row.vs_retail_pct)
                    )}
                  >
                    {row.vs_retail_pct === null ? '' : formatPercentWhole(row.vs_retail_pct)}
                  </span>
                </>
              ) : (
                <span className="shrink-0 text-[14px] font-medium text-ws-grey">
                  {rowStatus === 'discontinued' ? 'Discontinued' : 'No data'}
                </span>
              )}
            </div>
          );
        })}
      </Card>
    </div>
  );
}

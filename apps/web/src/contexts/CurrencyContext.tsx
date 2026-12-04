import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useAuthStore } from '@watchsphere/shared/stores';

import { api } from '@/services/api';
import {
  type AppCurrency,
  type FxRates,
  convertAmount,
  currencyForRegion,
  isAppCurrency,
} from '@/lib/market/format';

/** Display currency + FX rates. Mirrors the mobile CurrencyContext (same profile field). */
const STORAGE_KEY = 'app_currency';
const RATES_KEY = 'fx_rates_cache';

interface CurrencyContextValue {
  currency: AppCurrency;
  setCurrency: (currency: AppCurrency) => Promise<void>;
  rates: FxRates | null;
  convert: (amount: number | null | undefined, from: string, to?: string) => number | null;
}

const CurrencyContext = createContext<CurrencyContextValue | null>(null);

function browserRegion(): string | null {
  const locale = navigator.language || Intl.DateTimeFormat().resolvedOptions().locale;
  const match = /[-_]([A-Za-z]{2})(?:$|[-_@])/.exec(locale || '');
  return match ? match[1].toUpperCase() : null;
}

function readJson<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function CurrencyProvider({ children }: { children: ReactNode }) {
  const [currency, setCurrencyState] = useState<AppCurrency>(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    return isAppCurrency(stored) ? stored : currencyForRegion(browserRegion());
  });
  const [rates, setRates] = useState<FxRates | null>(() => readJson<FxRates>(RATES_KEY));
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);

  useEffect(() => {
    if (!isAuthenticated) return;
    let cancelled = false;
    api
      .get('/fx/rates')
      .then((res) => {
        const next: FxRates | undefined = res.data?.rates;
        if (!cancelled && next && typeof next === 'object') {
          setRates(next);
          localStorage.setItem(RATES_KEY, JSON.stringify(next));
        }
      })
      .catch(() => {});
    api
      .get('/profile/me')
      .then((me) => {
        const remote = me.data?.preferred_currency;
        if (!cancelled && isAppCurrency(remote)) {
          setCurrencyState(remote);
          localStorage.setItem(STORAGE_KEY, remote);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated]);

  const setCurrency = useCallback(async (next: AppCurrency) => {
    setCurrencyState(next);
    localStorage.setItem(STORAGE_KEY, next);
    await api.patch('/profile/me', { preferred_currency: next }).catch(() => {});
  }, []);

  const convert = useCallback(
    (amount: number | null | undefined, from: string, to?: string) =>
      convertAmount(amount, from, to ?? currency, rates),
    [currency, rates]
  );

  const value = useMemo(
    () => ({ currency, setCurrency, rates, convert }),
    [currency, setCurrency, rates, convert]
  );
  return <CurrencyContext.Provider value={value}>{children}</CurrencyContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useCurrency(): CurrencyContextValue {
  const ctx = useContext(CurrencyContext);
  if (!ctx) throw new Error('useCurrency must be used inside CurrencyProvider');
  return ctx;
}

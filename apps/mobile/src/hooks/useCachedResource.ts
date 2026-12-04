/**
 * Stale-while-revalidate list loading backed by AsyncStorage (spec 12, M5).
 *
 * - Cached content appears instantly and refreshes silently in the background.
 * - `showSkeleton` is true only while the local cache is empty and the first request runs
 *   (first open after login) – never on pull-to-refresh.
 * - An in-memory copy sits in front of AsyncStorage: switching to a list seen (or prefetched)
 *   in this session shows it in the same frame, and a copy younger than FRESH_MS is not
 *   requested again.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';

const PREFIX = 'ws_cache:';
const FRESH_MS = 60_000;

const memory = new Map<string, { at: number; data: unknown }>();
const inFlight = new Map<string, Promise<unknown>>();

function remember(key: string, data: unknown) {
  memory.set(key, { at: Date.now(), data });
  AsyncStorage.setItem(PREFIX + key, JSON.stringify(data)).catch(() => {});
}

/** Load a list into the cache ahead of time (e.g. the Market grids while Home is open). */
export function prefetchResource<T>(key: string, fetcher: () => Promise<T>): Promise<void> {
  const hit = memory.get(key);
  if (hit && Date.now() - hit.at < FRESH_MS) return Promise.resolve();
  let pending = inFlight.get(key) as Promise<T> | undefined;
  if (!pending) {
    pending = fetcher();
    inFlight.set(key, pending);
    pending
      .then((data) => remember(key, data))
      .catch(() => {})
      .finally(() => inFlight.delete(key));
  }
  return pending.then(
    () => undefined,
    () => undefined
  );
}

export function useCachedResource<T>(
  key: string | null,
  fetcher: () => Promise<T>,
  options: { enabled?: boolean } = {}
) {
  const enabled = options.enabled ?? true;
  const [data, setData] = useState<T | undefined>(() =>
    key ? (memory.get(key)?.data as T | undefined) : undefined
  );
  const [cacheChecked, setCacheChecked] = useState(false);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const requestId = useRef(0);

  const load = useCallback(
    async (mode: 'initial' | 'refresh' | 'silent' = 'silent') => {
      if (!key || !enabled) return;
      const id = ++requestId.current;
      if (mode === 'refresh') setRefreshing(true);
      setLoading(true);
      try {
        // A prefetch of the same list already on its way is reused, not sent twice.
        const pending = inFlight.get(key) as Promise<T> | undefined;
        const next = pending && mode !== 'refresh' ? await pending : await fetcherRef.current();
        if (id !== requestId.current) return;
        setData(next);
        setError(null);
        remember(key, next);
      } catch (e) {
        if (id === requestId.current) setError(e);
      } finally {
        if (id === requestId.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [key, enabled]
  );

  useEffect(() => {
    let cancelled = false;
    setCacheChecked(false);
    if (!key || !enabled) return;
    const hit = memory.get(key);
    if (hit) {
      setData(hit.data as T);
      setCacheChecked(true);
      if (Date.now() - hit.at >= FRESH_MS) load('initial');
      return;
    }
    (async () => {
      const raw = await AsyncStorage.getItem(PREFIX + key).catch(() => null);
      if (cancelled) return;
      if (raw) {
        try {
          const stored = JSON.parse(raw) as T;
          // Shown at once, but older than this session: always refreshed below.
          memory.set(key, { at: 0, data: stored });
          setData(stored);
        } catch {
          setData(undefined);
        }
      } else {
        setData(undefined);
      }
      setCacheChecked(true);
      load('initial');
    })();
    return () => {
      cancelled = true;
    };
  }, [key, enabled, load]);

  // Local edits (e.g. Activity marking rows read) also update the in-memory copy, keeping its
  // age, so a remount within FRESH_MS does not bring the old rows back.
  const setDataAndRemember = useCallback(
    (update: T | undefined | ((prev: T | undefined) => T | undefined)) =>
      setData((prev) => {
        const next =
          typeof update === 'function'
            ? (update as (p: T | undefined) => T | undefined)(prev)
            : update;
        if (key && next !== undefined) {
          memory.set(key, { at: memory.get(key)?.at ?? 0, data: next });
        }
        return next;
      }),
    [key]
  );

  const reload = useCallback(() => load('silent'), [load]);
  const refresh = useCallback(() => load('refresh'), [load]);

  return {
    data,
    setData: setDataAndRemember,
    error,
    loading,
    refreshing,
    /** Grey placeholders only while the cache is empty (first open). */
    showSkeleton: data === undefined && (!cacheChecked || loading) && enabled,
    reload,
    refresh,
  };
}

/** Remove every cached list (call on logout). */
export async function clearResourceCache() {
  memory.clear();
  inFlight.clear();
  try {
    const keys = await AsyncStorage.getAllKeys();
    const ours = keys.filter((k) => k.startsWith(PREFIX));
    if (ours.length) await AsyncStorage.multiRemove(ours);
  } catch {
    // ignore
  }
}

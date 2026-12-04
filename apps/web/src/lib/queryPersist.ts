/**
 * A small localStorage copy of a few list queries (Market first pages, brand tabs, Home), so a
 * returning visit shows the last cards at once and refreshes them in the background, like the
 * mobile app's cached lists. Cleared on sign-out.
 */
const PREFIX = 'ws_q:';
const MAX_ENTRIES = 24;
const MAX_AGE_MS = 3 * 24 * 3600 * 1000;

interface Entry<T> {
  at: number;
  data: T;
}

const storageKey = (key: readonly unknown[]) => PREFIX + JSON.stringify(key);

export function readPersisted<T>(key: readonly unknown[]): Entry<T> | undefined {
  try {
    const raw = localStorage.getItem(storageKey(key));
    if (!raw) return undefined;
    const entry = JSON.parse(raw) as Entry<T>;
    if (!entry || typeof entry.at !== 'number' || Date.now() - entry.at > MAX_AGE_MS) {
      return undefined;
    }
    return entry;
  } catch {
    return undefined;
  }
}

function ourKeys(): string[] {
  const keys: string[] = [];
  for (let i = 0; i < localStorage.length; i += 1) {
    const k = localStorage.key(i);
    if (k?.startsWith(PREFIX)) keys.push(k);
  }
  return keys;
}

export function writePersisted<T>(key: readonly unknown[], data: T, at = Date.now()) {
  try {
    localStorage.setItem(storageKey(key), JSON.stringify({ at, data }));
    const keys = ourKeys();
    if (keys.length > MAX_ENTRIES) {
      const oldest = keys
        .map((k) => {
          try {
            return { k, at: (JSON.parse(localStorage.getItem(k) || '{}') as Entry<T>).at ?? 0 };
          } catch {
            return { k, at: 0 };
          }
        })
        .sort((a, b) => a.at - b.at)
        .slice(0, keys.length - MAX_ENTRIES);
      oldest.forEach(({ k }) => localStorage.removeItem(k));
    }
  } catch {
    // storage full or unavailable: the cache is only a speed-up
  }
}

export function clearPersisted() {
  try {
    ourKeys().forEach((k) => localStorage.removeItem(k));
  } catch {
    // storage unavailable
  }
}

/** useQuery options that start from the stored copy (refetched in the background when stale). */
export function persistedInitial<T>(key: readonly unknown[]) {
  return {
    initialData: () => readPersisted<T>(key)?.data,
    initialDataUpdatedAt: () => readPersisted<T>(key)?.at,
  };
}

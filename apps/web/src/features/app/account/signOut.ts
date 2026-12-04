import { type NavigateFunction } from 'react-router-dom';
import { useAuthStore } from '@watchsphere/shared/stores';

import { clearPersisted } from '@/lib/queryPersist';

/** Clears every stored credential and cached session data, then returns to the landing page. */
export function signOut(navigate: NavigateFunction, clearCache?: () => void) {
  try {
    ['auth_token', 'refresh_token', 'auth-storage'].forEach((k) => localStorage.removeItem(k));
  } catch {
    // storage unavailable
  }
  clearPersisted();
  clearCache?.();
  useAuthStore.getState().logout();
  navigate('/', { replace: true });
}

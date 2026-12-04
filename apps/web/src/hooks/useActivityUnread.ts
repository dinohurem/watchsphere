import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuthStore } from '@watchsphere/shared/stores';

import { api } from '@/services/api';

/** Unread alert matches for the Activity badge (same endpoint as mobile). */
export const ACTIVITY_UNREAD_KEY = ['activity', 'unread'] as const;

export function useActivityUnread(): number {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const approved = useAuthStore((s) => (s.user as { approved?: boolean } | null)?.approved);
  const query = useQuery({
    queryKey: ACTIVITY_UNREAD_KEY,
    queryFn: async () => {
      const res = await api.get('/notifications/unread-count', { params: { type: 'alert_match' } });
      const n = Number(res.data?.count ?? res.data?.unread_count ?? 0);
      return Number.isFinite(n) ? n : 0;
    },
    enabled: isAuthenticated && approved !== false,
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
  return query.data ?? 0;
}

export function useRefreshActivityBadge() {
  const client = useQueryClient();
  return useCallback(() => client.invalidateQueries({ queryKey: ACTIVITY_UNREAD_KEY }), [client]);
}

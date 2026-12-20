/** TanStack Query hooks — one per mobile route, in-memory only (D7). */
import { useInfiniteQuery, useMutation, useQuery } from '@tanstack/react-query';

import { useBranchId } from '../branch';
import { api } from './client';
import type {
  AlertItem,
  ExpiryItem,
  InventoryItem,
  NotificationItem,
  Page,
  ShortageItem,
} from './types';

const STALE_MS = 60_000; // §9: data older than 60s is shown as stale

/**
 * Offset paging for the list routes (plan section 6.1: no cursor in R1). The next offset is the
 * number of rows already received. Rows are de-duplicated by id because a row inserted between
 * two requests can appear twice at a page edge, which is the written guarantee. Pages are held in
 * memory only (D7). `has_more` comes from the server and means "at least one row after the last
 * one received", never a page count.
 */
function usePaged<T>(
  key: unknown[],
  idOf: (row: T) => string,
  fetchPage: (skip: number) => Promise<Page<T>>,
) {
  const q = useInfiniteQuery({
    queryKey: key,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    getNextPageParam: (last, all) =>
      last.has_more ? all.reduce((n, p) => n + p.items.length, 0) : undefined,
    staleTime: STALE_MS,
  });
  let data: Page<T> | undefined;
  if (q.data) {
    const seen = new Set<string>();
    const items: T[] = [];
    for (const page of q.data.pages) {
      for (const row of page.items) {
        const id = idOf(row);
        if (!seen.has(id)) {
          seen.add(id);
          items.push(row);
        }
      }
    }
    data = { ...q.data.pages[q.data.pages.length - 1], items, has_more: Boolean(q.hasNextPage) };
  }
  return {
    data,
    error: q.error,
    isPending: q.isPending,
    dataUpdatedAt: q.dataUpdatedAt,
    refetch: q.refetch,
    fetchNextPage: q.fetchNextPage,
    isFetchingNextPage: q.isFetchingNextPage,
  };
}

export const useDashboard = () => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['dashboard', branchId],
    queryFn: () => api.dashboard({ branch_id: branchId }),
    staleTime: STALE_MS,
  });
};

export const useOverview = () => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['overview', branchId],
    queryFn: () => api.overview({ branch_id: branchId }),
    staleTime: STALE_MS,
  });
};

export const useAlerts = (filters: { status?: string; severity?: string } = {}) => {
  const branchId = useBranchId();
  return usePaged<AlertItem>(
    ['alerts', branchId, filters],
    (r) => r.id,
    (skip) => api.alerts({ branch_id: branchId, ...filters, skip }),
  );
};

export const useExpiry = (bucket?: string) => {
  const branchId = useBranchId();
  return usePaged<ExpiryItem>(
    ['expiry', branchId, bucket],
    (r) => r.batch_id,
    (skip) => api.expiry({ branch_id: branchId, bucket, skip }),
  );
};

export const useInventory = (q?: string, status?: string) => {
  const branchId = useBranchId();
  return usePaged<InventoryItem>(
    ['inventory', branchId, q, status],
    (r) => r.medication_id,
    (skip) => api.inventory({ branch_id: branchId, q, status, skip }),
  );
};

export const useShortages = (q?: string, severity?: string) => {
  const branchId = useBranchId();
  return usePaged<ShortageItem>(
    ['shortages', branchId, q, severity],
    (r) => r.shortage_id,
    (skip) => api.shortages({ branch_id: branchId, q, severity, skip }),
  );
};

export const useNotifications = () => {
  const branchId = useBranchId();
  return usePaged<NotificationItem>(
    ['notifications', branchId],
    (r) => r.id,
    (skip) => api.notifications({ branch_id: branchId, skip }),
  );
};

export const useUnreadCount = () => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['unread', branchId],
    queryFn: () => api.unreadCount({ branch_id: branchId }),
    staleTime: STALE_MS,
  });
};

export const useBarcodeLookup = () =>
  useMutation({ mutationFn: (body: { barcode: string; branch_id?: string }) => api.barcode(body) });

export const useSubstitutes = (shortageId?: string) => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['substitutes', branchId, shortageId],
    queryFn: () => api.substitutes({ branch_id: branchId, shortageId: shortageId ?? '' }),
    staleTime: STALE_MS,
    enabled: Boolean(shortageId),
  });
};

export const useAlertsSummary = () => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['alerts-summary', branchId],
    queryFn: () => api.alertsSummary({ branch_id: branchId }),
    staleTime: STALE_MS,
  });
};

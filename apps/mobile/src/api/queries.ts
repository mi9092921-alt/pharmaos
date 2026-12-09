/** TanStack Query hooks — one per mobile route, in-memory only (D7). */
import { useMutation, useQuery } from '@tanstack/react-query';

import { useBranchId } from '../branch';
import { api } from './client';

const STALE_MS = 60_000; // §9: data older than 60s is shown as stale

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
  return useQuery({
    queryKey: ['alerts', branchId, filters],
    queryFn: () => api.alerts({ branch_id: branchId, ...filters }),
    staleTime: STALE_MS,
  });
};

export const useExpiry = (bucket?: string) => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['expiry', branchId, bucket],
    queryFn: () => api.expiry({ branch_id: branchId, bucket }),
    staleTime: STALE_MS,
  });
};

export const useInventory = (q?: string, status?: string) => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['inventory', branchId, q, status],
    queryFn: () => api.inventory({ branch_id: branchId, q, status }),
    staleTime: STALE_MS,
  });
};

export const useShortages = () => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['shortages', branchId],
    queryFn: () => api.shortages({ branch_id: branchId }),
    staleTime: STALE_MS,
  });
};

export const useNotifications = () => {
  const branchId = useBranchId();
  return useQuery({
    queryKey: ['notifications', branchId],
    queryFn: () => api.notifications({ branch_id: branchId }),
    staleTime: STALE_MS,
  });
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

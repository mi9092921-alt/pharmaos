/**
 * The app's single query cache (plan §9, §5.7). It lives in one module so that
 * logout, revocation and user switch can empty it from anywhere — the cache is
 * the thing that must not outlive a revoked device.
 */
import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1, // no silent retry storms on a LAN that just dropped (§5.5 spirit)
      gcTime: 5 * 60_000,
      networkMode: 'online',
    },
  },
});

export function clearQueryCache(): void {
  queryClient.clear();
}

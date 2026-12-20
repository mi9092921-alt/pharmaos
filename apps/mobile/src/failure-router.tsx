/**
 * One place that turns a failed request into the right screen (plan §5.6).
 *
 * Every query and mutation goes through TanStack, so subscribing to both caches
 * covers the whole app: a revoked device cannot keep browsing because one screen
 * forgot to check the error code.
 */
import { router } from 'expo-router';
import { useEffect, useRef } from 'react';

import { queryClient } from './cache';
import { branchesFrom, planFor } from './errors';
import { clearLocalState, refreshSession } from './session';

type ApiError = { code?: string; details?: unknown };

export function useFailureRouter(): void {
  const last = useRef<{ code: string; at: number } | null>(null);

  useEffect(() => {
    const route = async (err: unknown): Promise<void> => {
      const { code, details } = (err ?? {}) as ApiError;
      // Offline is not an error state: §9 keeps showing what is in memory.
      if (!code || code === 'E-NET-001') return;
      const plan = planFor(code);
      if (!plan) return;

      const now = Date.now();
      if (last.current && last.current.code === code && now - last.current.at < 4000) return;
      last.current = { code, at: now };

      // 001 first: a silent renewal that works must not clear anything.
      if (code === 'E-MOB-001') {
        if (await refreshSession()) {
          await queryClient.invalidateQueries();
          return;
        }
      }

      if (plan.clears) await clearLocalState();

      if (plan.screen === '/branch') {
        router.replace({
          pathname: '/branch',
          params: { branches: JSON.stringify(branchesFrom(details)) },
        });
        return;
      }
      if (plan.screen === '/state') {
        router.replace({ pathname: '/state', params: { code } });
        return;
      }
      if (plan.screen) router.replace(plan.screen);
    };

    const unsubQueries = queryClient.getQueryCache().subscribe((event) => {
      if (event.type === 'updated' && event.query.state.status === 'error') {
        void route(event.query.state.error);
      }
    });
    const unsubMutations = queryClient.getMutationCache().subscribe((event) => {
      if (event.type === 'updated' && event.mutation.state.status === 'error') {
        void route(event.mutation.state.error);
      }
    });
    return () => {
      unsubQueries();
      unsubMutations();
    };
  }, []);
}

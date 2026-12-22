/**
 * Session state (Zustand — CLAUDE.md state stack).
 * Session data lives in httpOnly cookies server-side; this store holds only the
 * non-sensitive user profile for UI decisions. Nothing sensitive touches
 * localStorage (forbidden action #10).
 */

import { create } from 'zustand';

import type { SessionUser } from './api';
import { claimPosDrafts } from './pos-workspace';
import { clearSaleIdempotencyKey } from './sale-idempotency';
import { useTabsStore } from './tabs-store';

interface AuthState {
  user: SessionUser | null;
  setUser: (user: SessionUser | null) => void;
  hasPermission: (permission: string) => boolean;
}

export const useAuth = create<AuthState>((set, get) => ({
  user: null,
  setUser: (user) => {
    // Another cashier must never inherit this one's carts or tabs.
    if (claimPosDrafts(user?.id ?? null)) {
      clearSaleIdempotencyKey();
      useTabsStore.getState().closeAll();
    }
    set({ user });
  },
  hasPermission: (permission) => Boolean(get().user?.permissions?.includes(permission)),
}));

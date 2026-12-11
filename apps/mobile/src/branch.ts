/**
 * The chosen branch (§6.2). `branch_id` is an explicit query parameter on every
 * read route; when the user has one branch the server picks it, and when they
 * have several it answers `E-MOB-006` with the list. This module only remembers
 * the user's answer so they are not asked twice.
 */
import * as SecureStore from 'expo-secure-store';
import { useSyncExternalStore } from 'react';

const KEY = 'pharmaos.branchId';

let current: string | undefined;
let hydrated = false;
const listeners = new Set<() => void>();

function emit(): void {
  for (const l of listeners) l();
}

export async function hydrateBranch(): Promise<void> {
  if (hydrated) return;
  current = (await SecureStore.getItemAsync(KEY)) ?? undefined;
  hydrated = true;
  emit();
}

export async function setBranch(branchId: string | undefined): Promise<void> {
  current = branchId;
  hydrated = true;
  if (branchId) await SecureStore.setItemAsync(KEY, branchId);
  else await SecureStore.deleteItemAsync(KEY);
  emit();
}

function subscribe(cb: () => void): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

export function useBranchId(): string | undefined {
  return useSyncExternalStore(
    subscribe,
    () => current,
    () => current,
  );
}

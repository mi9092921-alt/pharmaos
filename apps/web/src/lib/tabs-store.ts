'use client';

import { create } from 'zustand';

import { NAV_ITEMS } from './nav';

export interface WorkspaceTab {
  href: string;
  dirty: boolean;
}

const STORAGE_KEY = 'pharmaos_workspace_tabs';
const MAX_TABS = 8;

function validHref(href: unknown): href is string {
  return (
    typeof href === 'string' &&
    NAV_ITEMS.some((item) => item.href === href && item.ready && !item.internalOnly)
  );
}

function readTabs(): WorkspaceTab[] {
  if (typeof window === 'undefined') return [];
  try {
    const value: unknown = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY) ?? '[]');
    if (!Array.isArray(value)) return [];
    return value
      .filter((tab): tab is WorkspaceTab => {
        return typeof tab === 'object' && tab !== null && validHref((tab as WorkspaceTab).href);
      })
      .map((tab) => ({ href: tab.href, dirty: tab.dirty === true }))
      .slice(-MAX_TABS);
  } catch {
    return [];
  }
}

function persist(tabs: WorkspaceTab[]) {
  if (typeof window !== 'undefined')
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(tabs));
}

interface TabsState {
  tabs: WorkspaceTab[];
  hydrated: boolean;
  hydrate: () => void;
  ensure: (href: string) => void;
  close: (href: string) => void;
  setDirty: (href: string, dirty: boolean) => void;
}

export const useTabsStore = create<TabsState>((set, get) => ({
  tabs: [],
  hydrated: false,
  hydrate: () => {
    if (get().hydrated) return;
    const tabs = readTabs();
    set({ tabs, hydrated: true });
  },
  ensure: (href) => {
    if (!validHref(href)) return;
    const current = get().tabs;
    if (current.some((tab) => tab.href === href)) return;
    const next = [...current, { href, dirty: false }];
    const trimmed = next.length > MAX_TABS ? next.slice(next.length - MAX_TABS) : next;
    persist(trimmed);
    set({ tabs: trimmed });
  },
  close: (href) => {
    const next = get().tabs.filter((tab) => tab.href !== href);
    persist(next);
    set({ tabs: next });
  },
  setDirty: (href, dirty) => {
    const next = get().tabs.map((tab) => (tab.href === href ? { ...tab, dirty } : tab));
    persist(next);
    set({ tabs: next });
  },
}));

export { MAX_TABS };

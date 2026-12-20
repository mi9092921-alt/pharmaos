'use client';

import { create } from 'zustand';

import { NAV_ITEMS } from './nav';

export interface WorkspaceTab {
  id: string;
  href: string;
  dirty: boolean;
}

const STORAGE_KEY = 'pharmaos_workspace_tabs';
const MAX_TABS = 10;

function validHref(href: unknown): href is string {
  if (typeof href !== 'string') return false;
  let url: URL;
  try {
    url = new URL(href, 'http://pharmaos.local');
  } catch {
    return false;
  }
  const item = NAV_ITEMS.find((candidate) => candidate.href === url.pathname);
  if (!item || !item.ready || item.internalOnly) return false;
  if (url.pathname === '/pos') {
    const workspace = url.searchParams.get('workspace');
    return workspace === null || /^[a-z0-9-]{8,80}$/i.test(workspace);
  }
  return url.search.length === 0;
}

function createTabId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function readTabs(): WorkspaceTab[] {
  if (typeof window === 'undefined') return [];
  try {
    const value: unknown = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY) ?? '[]');
    if (!Array.isArray(value)) return [];
    return value
      .filter((tab): tab is Partial<WorkspaceTab> => {
        return typeof tab === 'object' && tab !== null && validHref((tab as WorkspaceTab).href);
      })
      .map((tab) => ({
        id: typeof tab.id === 'string' && tab.id.length > 0 ? tab.id : createTabId(),
        href: tab.href as string,
        dirty: tab.dirty === true,
      }))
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
  openPos: () => string | null;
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
    const next = [...current, { id: createTabId(), href, dirty: false }];
    const trimmed = next.length > MAX_TABS ? next.slice(next.length - MAX_TABS) : next;
    persist(trimmed);
    set({ tabs: trimmed });
  },
  openPos: () => {
    if (get().tabs.length >= MAX_TABS) return null;
    const href = `/pos?workspace=${createTabId()}`;
    const next = [...get().tabs, { id: createTabId(), href, dirty: false }];
    persist(next);
    set({ tabs: next });
    return href;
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

/** @vitest-environment jsdom */

import { beforeEach, describe, expect, it } from 'vitest';

import { MAX_TABS, useTabsStore } from './tabs-store';
import { NAV_ITEMS } from './nav';

describe('workspace tabs', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    useTabsStore.setState({ tabs: [], hydrated: false });
  });

  it('hydrates valid routes and ignores internal or unknown routes', () => {
    window.sessionStorage.setItem(
      'pharmaos_workspace_tabs',
      JSON.stringify([{ href: '/pos', dirty: true }, { href: '/design' }, { href: '/missing' }]),
    );
    useTabsStore.getState().hydrate();
    expect(useTabsStore.getState().tabs).toEqual([{ href: '/pos', dirty: true }]);
  });

  it('keeps one tab per route and trims the oldest tab at the cap', () => {
    const routes = NAV_ITEMS.filter((item) => item.ready && !item.internalOnly).map(
      (item) => item.href,
    );
    routes.slice(0, MAX_TABS + 2).forEach((href) => useTabsStore.getState().ensure(href));
    useTabsStore.getState().ensure('/pos');
    useTabsStore.getState().ensure('/pos');
    const tabs = useTabsStore.getState().tabs;
    expect(tabs).toHaveLength(MAX_TABS);
    expect(tabs.filter((tab) => tab.href === '/pos')).toHaveLength(1);
  });

  it('removes a route without affecting the remaining workspace', () => {
    useTabsStore.getState().ensure('/');
    useTabsStore.getState().ensure('/pos');
    useTabsStore.getState().close('/');
    expect(useTabsStore.getState().tabs.map((tab) => tab.href)).toEqual(['/pos']);
  });
});

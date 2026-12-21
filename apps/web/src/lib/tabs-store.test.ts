/** @vitest-environment jsdom */

import { beforeEach, describe, expect, it } from 'vitest';

import { NAV_ITEMS } from './nav';
import { MAX_TABS, getTabPathname, useTabsStore } from './tabs-store';

describe('workspace tabs', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useTabsStore.setState({ tabs: [], hydrated: false });
  });

  it('hydrates valid routes and ignores internal or unknown routes', () => {
    window.localStorage.setItem(
      'pharmaos_workspace_tabs',
      JSON.stringify([{ href: '/pos', dirty: true }, { href: '/design' }, { href: '/missing' }]),
    );
    useTabsStore.getState().hydrate();
    expect(useTabsStore.getState().tabs).toHaveLength(1);
    expect(useTabsStore.getState().tabs[0]).toMatchObject({ href: '/pos', dirty: true });
  });

  it('keeps the workspace tab list at the ten-tab cap', () => {
    const routes = NAV_ITEMS.filter((item) => item.ready && !item.internalOnly).map(
      (item) => item.href,
    );
    routes.slice(0, MAX_TABS + 2).forEach((href) => useTabsStore.getState().ensure(href));
    const tabs = useTabsStore.getState().tabs;
    expect(tabs).toHaveLength(MAX_TABS);
  });

  it('does not evict the oldest tab when the tab limit is reached', () => {
    const routes = NAV_ITEMS.filter((item) => item.ready && !item.internalOnly).map(
      (item) => item.href,
    );
    routes.slice(0, MAX_TABS).forEach((href) => useTabsStore.getState().ensure(href));
    const before = useTabsStore.getState().tabs.map((tab) => tab.href);
    const nextRoute = routes[MAX_TABS];
    expect(nextRoute).toBeTruthy();
    expect(useTabsStore.getState().ensure(nextRoute as string)).toBe(false);
    expect(useTabsStore.getState().tabs.map((tab) => tab.href)).toEqual(before);
  });

  it('opens multiple independent POS route instances', () => {
    useTabsStore.getState().ensure('/pos');
    const first = useTabsStore.getState().openPos();
    const second = useTabsStore.getState().openPos();
    expect(first).toBeTruthy();
    expect(second).toBeTruthy();
    expect(first).not.toBe(second);
    expect(
      useTabsStore.getState().tabs.filter((tab) => tab.href.startsWith('/pos?workspace=')).length,
    ).toBe(2);
  });

  it('removes a route without affecting the remaining workspace', () => {
    useTabsStore.getState().ensure('/');
    useTabsStore.getState().ensure('/pos');
    useTabsStore.getState().close('/');
    expect(useTabsStore.getState().tabs.map((tab) => tab.href)).toEqual(['/pos']);
  });

  it('reorders tabs and persists the browser-like order', () => {
    useTabsStore.getState().ensure('/');
    useTabsStore.getState().ensure('/pos');
    useTabsStore.getState().ensure('/inventory');
    useTabsStore.getState().move('/inventory', '/');
    expect(useTabsStore.getState().tabs.map((tab) => tab.href)).toEqual([
      '/inventory',
      '/',
      '/pos',
    ]);
    expect(
      JSON.parse(window.localStorage.getItem('pharmaos_workspace_tabs') ?? '[]'),
    ).toMatchObject([{ href: '/inventory' }, { href: '/' }, { href: '/pos' }]);
  });

  it('closes other tabs or all tabs on request', () => {
    useTabsStore.getState().ensure('/');
    useTabsStore.getState().ensure('/pos');
    useTabsStore.getState().ensure('/inventory');
    useTabsStore.getState().closeOthers('/pos');
    expect(useTabsStore.getState().tabs.map((tab) => tab.href)).toEqual(['/pos']);
    useTabsStore.getState().closeAll();
    expect(useTabsStore.getState().tabs).toEqual([]);
    expect(window.localStorage.getItem('pharmaos_workspace_tabs')).toBe('[]');
  });

  it('parses relative tab pathnames and rejects external or non-POS query hrefs', () => {
    expect(getTabPathname('/pos?workspace=abc12345')).toBe('/pos');
    const externalUrl = ['https', '//example.com/pos'].join(':');
    expect(useTabsStore.getState().ensure(externalUrl)).toBe(false);
    expect(useTabsStore.getState().ensure('//example.com/pos')).toBe(false);
    expect(useTabsStore.getState().ensure('/inventory?foo=bar')).toBe(false);
    expect(useTabsStore.getState().ensure('/pos?workspace=abc12345')).toBe(true);
  });
});

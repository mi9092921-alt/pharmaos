/** @vitest-environment jsdom */

import { beforeEach, describe, expect, it } from 'vitest';

import { claimPosDrafts, readPosDraft, writePosDraft } from './pos-workspace';
import { useTabsStore } from './tabs-store';

const draft = {
  lines: [{ medicationId: 'm' }],
  branchId: 'b',
  customer: null,
  redeemPoints: 0,
  discountPct: '',
  serials: [],
  resumedFrom: null,
};

describe('discarding POS tabs', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
    useTabsStore.setState({ tabs: [], hydrated: true });
  });

  it('closing a tab drops its cart and keeps the others', () => {
    useTabsStore.getState().ensure('/pos');
    const second = useTabsStore.getState().openPos()!;
    const id = second.split('=')[1]!;
    writePosDraft('default', draft);
    writePosDraft(id, draft);
    useTabsStore.getState().close('/pos');
    expect(readPosDraft('default').lines).toEqual([]);
    expect(readPosDraft(id).lines).toHaveLength(1);
    useTabsStore.getState().closeAll();
    expect(readPosDraft(id).lines).toEqual([]);
  });

  it('remembers the owner across an app restart', () => {
    claimPosDrafts('cashier-a');
    window.sessionStorage.clear(); // what a restart does
    expect(claimPosDrafts('cashier-b')).toBe(true);
  });
});

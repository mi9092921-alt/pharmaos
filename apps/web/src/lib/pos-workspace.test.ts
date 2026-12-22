/** @vitest-environment jsdom */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  claimPosDrafts,
  markPosDraftSold,
  onPosDraftSold,
  posWorkspaceHref,
  readPosDraft,
  writePosDraft,
  type PosDraft,
} from './pos-workspace';

const draft = (id: string): PosDraft<{ medicationId: string }> => ({
  lines: [{ medicationId: id }],
  branchId: `branch-${id}`,
  customer: null,
  redeemPoints: 3,
  discountPct: '5',
  serials: ['s1'],
  resumedFrom: null,
});

describe('POS workspace persistence', () => {
  beforeEach(() => window.sessionStorage.clear());

  it('gives the default POS and additional POS sessions distinct URLs', () => {
    expect(posWorkspaceHref('default')).toBe('/pos');
    expect(posWorkspaceHref('cashier-a')).toBe('/pos?workspace=cashier-a');
  });

  it('keeps the whole draft per workspace', () => {
    writePosDraft('one', draft('a'));
    writePosDraft('two', draft('b'));
    expect(readPosDraft('one')).toEqual(draft('a'));
    expect(readPosDraft('two')).toEqual(draft('b'));
  });

  it('reads the previous lines-only format', () => {
    window.sessionStorage.setItem('pharmaos_pos_workspace:one', '[{"medicationId":"a"}]');
    expect(readPosDraft('one').lines).toEqual([{ medicationId: 'a' }]);
  });

  it('wipes drafts on logout and when another user signs in', () => {
    for (const next of [null, 'u2']) {
      claimPosDrafts('u1');
      writePosDraft('one', draft('a'));
      expect(claimPosDrafts('u1')).toBe(false);
      expect(claimPosDrafts(next)).toBe(true);
      expect(readPosDraft('one').lines).toEqual([]);
    }
  });

  it('clears a sold draft and tells the mounted POS', () => {
    const listener = vi.fn();
    const off = onPosDraftSold('one', listener);
    writePosDraft('one', draft('a'));
    markPosDraftSold('one', 'INV-1');
    expect(listener).toHaveBeenCalledWith('INV-1');
    expect(readPosDraft('one').lines).toEqual([]);
    off();
  });
});

/** @vitest-environment jsdom */

import { beforeEach, describe, expect, it } from 'vitest';

import { posWorkspaceHref, readPosWorkspace, writePosWorkspace } from './pos-workspace';

describe('POS workspace persistence', () => {
  beforeEach(() => window.sessionStorage.clear());

  it('gives the default POS and additional POS sessions distinct URLs', () => {
    expect(posWorkspaceHref('default')).toBe('/pos');
    expect(posWorkspaceHref('cashier-a')).toBe('/pos?workspace=cashier-a');
  });

  it('persists a cart draft per workspace without sharing sessions', () => {
    writePosWorkspace('one', [{ medicationId: 'a' }]);
    writePosWorkspace('two', [{ medicationId: 'b' }]);
    expect(readPosWorkspace('one')).toEqual([{ medicationId: 'a' }]);
    expect(readPosWorkspace('two')).toEqual([{ medicationId: 'b' }]);
  });
});

import { MOBILE_ERRORS, NETWORK_ERROR, branchesFrom, isOffline, planFor } from '../errors';
import { ar, t } from '../i18n';

describe('mobile error registry', () => {
  const expectedCodes = [
    'E-MOB-001',
    'E-MOB-002',
    'E-MOB-003',
    'E-MOB-004',
    'E-MOB-005',
    'E-MOB-006',
    'E-MOB-007',
    'E-MOB-008',
    'E-MOB-009',
    'E-MOB-010',
  ];

  it('defines all ten E-MOB error states', () => {
    expect(Object.keys(MOBILE_ERRORS).sort()).toEqual(expectedCodes);
  });

  it('wipes local state on revoked, unauthorized, expired, and reapproval states', () => {
    expect(planFor('E-MOB-001')?.clears).toBe(true);
    expect(planFor('E-MOB-002')?.clears).toBe(true);
    expect(planFor('E-MOB-004')?.clears).toBe(true);
    expect(planFor('E-MOB-004')?.screen).toBe('/pair');
    expect(planFor('E-MOB-005')?.clears).toBe(true);
    expect(planFor('E-MOB-008')?.clears).toBe(true);
    expect(planFor('E-MOB-009')?.clears).toBe(true);
    expect(planFor('E-MOB-009')?.screen).toBe('/reapprove');
  });

  it('keeps state for waiting, branch selection, forced update, and bad reapprove code', () => {
    expect(planFor('E-MOB-003')?.clears).toBe(false);
    expect(planFor('E-MOB-006')?.clears).toBe(false);
    expect(planFor('E-MOB-007')?.clears).toBe(false);
    expect(planFor('E-MOB-010')?.clears).toBe(false);
  });

  it('returns null for missing or unknown codes', () => {
    expect(planFor(undefined)).toBeNull();
    expect(planFor(null)).toBeNull();
    expect(planFor('E-UNKNOWN-999')).toBeNull();
  });

  it('resolves every titleKey, bodyKey, and buttonKey in Arabic i18n dictionary', () => {
    for (const plan of Object.values(MOBILE_ERRORS)) {
      expect(ar).toHaveProperty([plan.titleKey]);
      expect(ar).toHaveProperty([plan.bodyKey]);
      expect(t(plan.titleKey)).not.toBe(plan.titleKey);
      expect(t(plan.bodyKey)).not.toBe(plan.bodyKey);
      if (plan.buttonKey) {
        expect(ar).toHaveProperty([plan.buttonKey]);
        expect(t(plan.buttonKey)).not.toBe(plan.buttonKey);
      }
    }
  });

  it('extracts valid branch options from E-MOB-006 details', () => {
    expect(branchesFrom(undefined)).toEqual([]);
    expect(branchesFrom({ available_branches: 'not-an-array' })).toEqual([]);
    expect(
      branchesFrom({
        available_branches: [
          { branch_id: 'b1', name: 'الفرع الرئيسي' },
          { name: 'missing id' },
          null,
          { branch_id: 'b2', name: 'فرع المعادي' },
        ],
      }),
    ).toEqual([
      { branch_id: 'b1', name: 'الفرع الرئيسي' },
      { branch_id: 'b2', name: 'فرع المعادي' },
    ]);
  });

  it('identifies network failures via E-NET-001', () => {
    expect(isOffline(NETWORK_ERROR)).toBe(true);
    expect(isOffline('E-MOB-004')).toBe(false);
    expect(isOffline(undefined)).toBe(false);
  });
});

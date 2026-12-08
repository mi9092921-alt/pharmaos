/**
 * The ten mobile error states (plan §5.6) and what each one does on the phone.
 *
 * One table, because a code handled in one screen and forgotten in another is
 * exactly how a revoked device keeps showing pharmacy data. `failure-router`
 * applies this table to every failed query and mutation, so a screen that does
 * nothing special still lands in the right state.
 */
export type ErrorAction =
  | 'renew' // 001: silent refresh, then sign-in if that fails
  | 'login' // 002: no auto-retry, straight back to sign-in
  | 'wait_approval' // 003: waiting-for-approval screen
  | 'repair' // 004: clear everything, pair again
  | 'permission' // 005: this account may not use the app
  | 'pick_branch' // 006: choose a branch from details.available_branches
  | 'update_app' // 007: this build is too old
  | 'pairing' // 008: the pairing code is dead, scan the QR again
  | 'reapprove' // 009: a restore parked this device
  | 'reapprove_code'; // 010: the six digits were wrong or expired

export interface ErrorPlan {
  code: string;
  action: ErrorAction;
  /** Screen the router sends the user to, when the action has one. */
  screen?: '/login' | '/pending' | '/pair' | '/branch' | '/reapprove' | '/state';
  /** True when the plan must wipe the cache and tokens before it routes. */
  clears: boolean;
  titleKey: string;
  bodyKey: string;
  buttonKey?: string;
}

export const NETWORK_ERROR = 'E-NET-001';

export const MOBILE_ERRORS: Record<string, ErrorPlan> = {
  'E-MOB-001': {
    code: 'E-MOB-001',
    action: 'renew',
    screen: '/login',
    clears: true,
    titleKey: 'err.E-MOB-001.title',
    bodyKey: 'err.E-MOB-001',
    buttonKey: 'err.action.login',
  },
  'E-MOB-002': {
    code: 'E-MOB-002',
    action: 'login',
    screen: '/login',
    clears: true,
    titleKey: 'err.E-MOB-002.title',
    bodyKey: 'err.E-MOB-002',
    buttonKey: 'err.action.login',
  },
  'E-MOB-003': {
    code: 'E-MOB-003',
    action: 'wait_approval',
    screen: '/pending',
    clears: false,
    titleKey: 'err.E-MOB-003.title',
    bodyKey: 'err.E-MOB-003',
    buttonKey: 'err.action.check',
  },
  'E-MOB-004': {
    code: 'E-MOB-004',
    action: 'repair',
    screen: '/pair',
    clears: true,
    titleKey: 'err.E-MOB-004.title',
    bodyKey: 'err.E-MOB-004',
    buttonKey: 'err.action.pair',
  },
  'E-MOB-005': {
    code: 'E-MOB-005',
    action: 'permission',
    screen: '/state',
    clears: true,
    titleKey: 'err.E-MOB-005.title',
    bodyKey: 'err.E-MOB-005',
    buttonKey: 'err.action.login',
  },
  'E-MOB-006': {
    code: 'E-MOB-006',
    action: 'pick_branch',
    screen: '/branch',
    clears: false,
    titleKey: 'err.E-MOB-006.title',
    bodyKey: 'err.E-MOB-006',
  },
  'E-MOB-007': {
    code: 'E-MOB-007',
    action: 'update_app',
    screen: '/state',
    clears: false,
    titleKey: 'err.E-MOB-007.title',
    bodyKey: 'err.E-MOB-007',
  },
  'E-MOB-008': {
    code: 'E-MOB-008',
    action: 'pairing',
    screen: '/pair',
    clears: true,
    titleKey: 'err.E-MOB-008.title',
    bodyKey: 'err.E-MOB-008',
    buttonKey: 'err.action.pair',
  },
  'E-MOB-009': {
    code: 'E-MOB-009',
    action: 'reapprove',
    screen: '/reapprove',
    clears: true,
    titleKey: 'err.E-MOB-009.title',
    bodyKey: 'err.E-MOB-009',
    buttonKey: 'err.action.reapprove',
  },
  'E-MOB-010': {
    code: 'E-MOB-010',
    action: 'reapprove_code',
    screen: '/reapprove',
    clears: false,
    titleKey: 'err.E-MOB-010.title',
    bodyKey: 'err.E-MOB-010',
    buttonKey: 'err.action.reapprove',
  },
};

export function planFor(code?: string | null): ErrorPlan | null {
  if (!code) return null;
  return MOBILE_ERRORS[code] ?? null;
}

export interface BranchOption {
  branch_id: string;
  name: string;
}

/** `E-MOB-006` carries the branches this user may pick, already filtered server-side. */
export function branchesFrom(details: unknown): BranchOption[] {
  const list = (details as { available_branches?: unknown } | undefined)?.available_branches;
  if (!Array.isArray(list)) return [];
  return list.filter(
    (b): b is BranchOption =>
      typeof b === 'object' && b !== null && typeof (b as BranchOption).branch_id === 'string',
  );
}

/** Network failures get their own code so "offline" is never shown as a server error. */
export function isOffline(code?: string | null): boolean {
  return code === NETWORK_ERROR;
}

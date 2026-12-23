'use client';

const STORAGE_PREFIX = 'pharmaos_pos_workspace:';
const OWNER_KEY = 'pharmaos_pos_owner';

/** Everything a tab switch must not lose. DDI acknowledgments and discount
 * approval tokens are deliberately NOT kept: they are single-use proofs. */
export interface PosDraft<Line = unknown, Customer = unknown, Parked = unknown> {
  lines: Line[];
  branchId: string;
  customer: Customer | null;
  redeemPoints: number;
  discountPct: string;
  serials: string[];
  resumedFrom: Parked | null;
}

export function posWorkspaceHref(workspace: string): string {
  return workspace === 'default' ? '/pos' : `/pos?workspace=${encodeURIComponent(workspace)}`;
}

export function readPosDraft<Line, Customer, Parked>(
  workspace: string,
): PosDraft<Line, Customer, Parked> {
  const empty: PosDraft<Line, Customer, Parked> = {
    lines: [],
    branchId: '',
    customer: null,
    redeemPoints: 0,
    discountPct: '',
    serials: [],
    resumedFrom: null,
  };
  if (typeof window === 'undefined') return empty;
  try {
    const parsed: unknown = JSON.parse(
      window.sessionStorage.getItem(`${STORAGE_PREFIX}${workspace}`) ?? 'null',
    );
    // A bare array is the previous format: cart lines only.
    if (Array.isArray(parsed)) return { ...empty, lines: parsed as Line[] };
    if (typeof parsed !== 'object' || parsed === null) return empty;
    const draft = { ...empty, ...(parsed as Partial<PosDraft<Line, Customer, Parked>>) };
    return Array.isArray(draft.lines) ? draft : empty;
  } catch {
    return empty;
  }
}

export function writePosDraft<Line, Customer, Parked>(
  workspace: string,
  draft: PosDraft<Line, Customer, Parked>,
): void {
  if (typeof window === 'undefined') return;
  window.sessionStorage.setItem(`${STORAGE_PREFIX}${workspace}`, JSON.stringify(draft));
}

export function clearPosDraft(workspace: string): void {
  if (typeof window === 'undefined') return;
  window.sessionStorage.removeItem(`${STORAGE_PREFIX}${workspace}`);
}

/** A closed tab is a discarded sale: drop its draft. Other routes are ignored. */
export function discardPosTabDraft(href: string): void {
  const [pathname, search = ''] = href.split('?');
  if (pathname !== '/pos') return;
  clearPosDraft(new URLSearchParams(search).get('workspace') ?? 'default');
}

type SoldListener = (invoiceNumber: string) => void;
const soldListeners = new Map<string, SoldListener>();

/** A sale can finish after its tab was left and reopened: the mounted POS must
 * hear about it, or it keeps showing (and can re-sell) the sold cart. */
export function markPosDraftSold(workspace: string, invoiceNumber: string): void {
  clearPosDraft(workspace);
  soldListeners.get(workspace)?.(invoiceNumber);
}

export function onPosDraftSold(workspace: string, listener: SoldListener): () => void {
  soldListeners.set(workspace, listener);
  return () => {
    if (soldListeners.get(workspace) === listener) soldListeners.delete(workspace);
  };
}

function clearAllPosDrafts(): void {
  for (const key of Object.keys(window.sessionStorage)) {
    if (key.startsWith(STORAGE_PREFIX)) window.sessionStorage.removeItem(key);
  }
}

/** Drafts belong to one user. Returns true when they were wiped (logout, or a
 * different user signing in after an expired session). */
export function claimPosDrafts(userId: string | null): boolean {
  if (typeof window === 'undefined') return false;
  const owner = window.localStorage.getItem(OWNER_KEY);
  const wipe = userId === null || (owner !== null && owner !== userId);
  if (wipe) clearAllPosDrafts();
  if (userId === null) window.localStorage.removeItem(OWNER_KEY);
  else window.localStorage.setItem(OWNER_KEY, userId);
  return wipe;
}

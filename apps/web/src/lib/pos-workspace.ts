'use client';

const STORAGE_PREFIX = 'pharmaos_pos_workspace:';

export function posWorkspaceHref(workspace: string): string {
  return workspace === 'default' ? '/pos' : `/pos?workspace=${encodeURIComponent(workspace)}`;
}

export function readPosWorkspace<T>(workspace: string): T[] {
  if (typeof window === 'undefined') return [];
  try {
    const parsed: unknown = JSON.parse(
      window.sessionStorage.getItem(`${STORAGE_PREFIX}${workspace}`) ?? '[]',
    );
    return Array.isArray(parsed) ? (parsed as T[]) : [];
  } catch {
    return [];
  }
}

export function writePosWorkspace<T>(workspace: string, value: T[]): void {
  if (typeof window === 'undefined') return;
  window.sessionStorage.setItem(`${STORAGE_PREFIX}${workspace}`, JSON.stringify(value));
}

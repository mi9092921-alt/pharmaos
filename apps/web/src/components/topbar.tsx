'use client';

import { Badge, Button, ConfirmDialog, Icon } from '@pharmaos/ui';
import { useQueries, useQuery } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import {
  getUnreadCount,
  listInventoryBranches,
  listNotifications,
  logout as apiLogout,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { t } from '@/lib/i18n';
import { useOnline } from '@/lib/use-online';
import { CommandPaletteMount } from './command-palette-mount';
import { ThemeToggle } from './theme-toggle';
import { TabBar } from './tab-bar';

/** Polls every branch's newest rows and fires an OS toast (Notification API —
 * native on the Electron desktop shell, permission-gated in browsers) for NEW
 * desktop-channel rows. One feed per branch: desktop rows are branch-scoped
 * (the list endpoint requires a branch_id), so watching only one branch would
 * silently drop the others'. The limit rides the endpoint's 100-row cap so a
 * first-evaluation alert burst never outgrows the window between polls. First
 * load only seeds the seen-set: history never replays as toasts. */
function useDesktopToasts(branchIds: string[], enabled: boolean) {
  const seenIds = useRef<Set<string> | null>(null);
  const feeds = useQueries({
    queries: branchIds.map((branchId) => ({
      queryKey: ['notifications-desktop-feed', branchId],
      queryFn: () => listNotifications({ branchId, channel: 'desktop', limit: 100 }),
      enabled,
      refetchInterval: 30_000,
    })),
  });
  // Changed only when a feed fetch actually lands — not on every render.
  const feedStamp = feeds.map((feed) => feed.dataUpdatedAt).join(',');

  useEffect(() => {
    if (!enabled || typeof window === 'undefined' || typeof Notification === 'undefined') return;
    const rows = feeds
      .flatMap((feed) => feed.data?.notifications ?? [])
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    if (seenIds.current === null) {
      seenIds.current = new Set(rows.map((r) => r.id));
      return;
    }
    for (const row of rows) {
      if (seenIds.current.has(row.id) || row.channel !== 'desktop') continue;
      seenIds.current.add(row.id);
      const body = t(row.body_key).replace(/\{(\w+)\}/g, (_, token: string) =>
        String(row.params[token] ?? '—'),
      );
      if (Notification.permission === 'granted') {
        new Notification(t(row.title_key), { body });
      }
    }
    // `feeds` is captured fresh on each render; feedStamp changes only when a
    // fetch lands, so this effect runs per poll rather than per render.
  }, [feedStamp, enabled]);
}

/** Top bar: persistent online/offline status + notification bell (P3-M7) +
 * current user/role + sign out. The bell polls the ALL-BRANCH unread counter
 * every 30s (TanStack Query) for viewers holding notifications.view — the same
 * rollup rationale as the alert banner (a second branch's unread must not hide
 * behind a first-branch-only query); it links to the /notifications center. */
export function Topbar() {
  const router = useRouter();
  const online = useOnline();
  const user = useAuth((s) => s.user);
  const setUser = useAuth((s) => s.setUser);
  const canNotifications = useAuth((s) => s.hasPermission('notifications.view'));
  const [confirmLogout, setConfirmLogout] = useState(false);

  const roleLabel = user?.role ? t(`role.${user.role}`) : '';

  const branchesQuery = useQuery({
    queryKey: ['inv-branches'],
    queryFn: listInventoryBranches,
    enabled: canNotifications,
  });
  const branchIds = (branchesQuery.data ?? []).map((b) => b.id);
  const unreadQuery = useQuery({
    queryKey: ['notifications-unread'],
    queryFn: () => getUnreadCount(),
    enabled: canNotifications,
    refetchInterval: 30_000,
  });
  const unread = unreadQuery.data?.unread ?? 0;
  useDesktopToasts(branchIds, canNotifications);

  const onLogout = async () => {
    try {
      await apiLogout();
    } finally {
      setUser(null);
      router.replace('/login');
    }
  };

  return (
    <>
      <header className="flex h-16 items-center justify-between border-b border-border bg-white px-6">
        <Badge tone={online ? 'success' : 'warning'}>
          <span
            className={`size-2 rounded-full ${online ? 'bg-success' : 'bg-warning'}`}
            aria-hidden
          />
          {online ? t('shell.online') : t('shell.offline')}
        </Badge>

        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={() =>
              window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true }))
            }
            className="hidden h-9 min-w-44 items-center justify-between gap-3 rounded-[var(--radius-md)] border border-border bg-surface-elevated px-3 text-xs text-muted-text shadow-xs hover:border-primary-500 sm:flex"
            aria-label={t('command.open')}
          >
            <span className="flex items-center gap-2">
              <Icon name="search" size={15} />
              {t('command.open')}
            </span>
            <kbd className="rounded border border-border px-1.5 py-0.5 font-mono text-[10px]">
              Ctrl K
            </kbd>
          </button>
          <ThemeToggle />
          {canNotifications && (
            <button
              type="button"
              aria-label={t('notifications.title')}
              onClick={() => router.push('/notifications')}
              className="relative flex size-9 items-center justify-center rounded-[var(--radius-md)] hover:bg-primary-50"
            >
              <Icon name="bell" size={18} className="text-slate-600" />
              {unread > 0 && (
                <span className="absolute -top-0.5 -end-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-danger px-1 text-[10px] font-bold text-white tabular-nums">
                  {unread > 99 ? '99+' : unread}
                </span>
              )}
            </button>
          )}
          <div className="text-end">
            <div className="text-sm font-semibold text-slate-800">{user?.full_name}</div>
            <div className="text-xs text-slate-500">{roleLabel}</div>
          </div>
          <Button variant="outline" size="sm" onClick={() => setConfirmLogout(true)}>
            <Icon name="logout" size={14} />
            {t('shell.logout')}
          </Button>
        </div>
      </header>
      <TabBar />
      <CommandPaletteMount />
      <ConfirmDialog
        open={confirmLogout}
        onClose={() => setConfirmLogout(false)}
        onConfirm={() => {
          setConfirmLogout(false);
          onLogout();
        }}
        title={t('confirm.sign_out.title')}
        message={t('confirm.sign_out.body')}
        confirmLabel={t('shell.logout')}
        cancelLabel={t('users.cancel')}
      />
    </>
  );
}

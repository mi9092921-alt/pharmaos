'use client';

import { Icon } from '@pharmaos/ui';
import { useQueries, useQuery } from '@tanstack/react-query';
import Image from 'next/image';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react';

import { listInventoryBranches, listNotifications } from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { t } from '@/lib/i18n';
import { NAV_ITEMS, type NavItem } from '@/lib/nav';

const TOPBAR_GROUPS = [
  { id: 'home', label: 'الرئيسية', hrefs: ['/'] },
  { id: 'catalog', label: 'الأصناف', hrefs: ['/catalog', '/catalog/trust'] },
  { id: 'sales', label: 'المبيعات', hrefs: ['/pos', '/returns', '/prescriptions', '/receivables'] },
  { id: 'warehouse', label: 'المخازن', hrefs: ['/inventory', '/stocktake', '/shortages'] },
  { id: 'customers', label: 'العملاء', hrefs: ['/customers'] },
  { id: 'purchases', label: 'المشتريات', hrefs: ['/purchases'] },
  { id: 'finance', label: 'الحسابات', hrefs: ['/finance', '/compliance', '/cashier'] },
  { id: 'reports', label: 'التقارير', hrefs: ['/reports', '/system-health'] },
  { id: 'records', label: 'السجلات', hrefs: ['/audit', '/alerts', '/notifications'] },
  { id: 'staff', label: 'شؤون عاملين', hrefs: ['/users', '/roles', '/tills', '/devices'] },
  {
    id: 'app',
    label: 'إدارة التطبيق',
    hrefs: ['/settings', '/settings/branch', '/setup', '/about'],
  },
] as const;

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
  const pathname = usePathname();
  const user = useAuth((s) => s.user);
  const canNotifications = useAuth((s) => s.hasPermission('notifications.view'));
  const [openMenu, setOpenMenu] = useState<string | null>(null);
  const [menuPosition, setMenuPosition] = useState<{ top: number; right: number } | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const hasPermission = useAuth((s) => s.hasPermission);
  const topbarGroups = useMemo(
    () =>
      TOPBAR_GROUPS.map((group) => ({
        ...group,
        items: group.hrefs
          .map((href) => NAV_ITEMS.find((item) => item.href === href))
          .filter((item): item is NavItem =>
            Boolean(item && !item.internalOnly && item.ready && hasPermission(item.permission)),
          ),
      })).filter((group) => group.items.length > 0),
    [hasPermission, user?.id, user?.role],
  );

  useEffect(() => {
    if (!openMenu) return;
    const onDocumentPointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setOpenMenu(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpenMenu(null);
    };
    const closeOnViewportChange = () => setOpenMenu(null);
    document.addEventListener('pointerdown', onDocumentPointerDown);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', closeOnViewportChange);
    window.addEventListener('scroll', closeOnViewportChange, true);
    return () => {
      document.removeEventListener('pointerdown', onDocumentPointerDown);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('resize', closeOnViewportChange);
      window.removeEventListener('scroll', closeOnViewportChange, true);
    };
  }, [openMenu]);

  const toggleMenu = (event: MouseEvent<HTMLButtonElement>, groupId: string) => {
    if (openMenu === groupId) {
      setOpenMenu(null);
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    setMenuPosition({
      top: rect.bottom + 5,
      right: Math.max(8, window.innerWidth - rect.right),
    });
    setOpenMenu(groupId);
  };

  const branchesQuery = useQuery({
    queryKey: ['inv-branches'],
    queryFn: listInventoryBranches,
    enabled: canNotifications || hasPermission('inventory.view') || hasPermission('settings.view'),
  });
  const branchIds = (branchesQuery.data ?? []).map((b) => b.id);
  useDesktopToasts(branchIds, canNotifications);

  return (
    <>
      <header className="pharma-topbar">
        <Link href="/" className="pharma-topbar-brand" aria-label={t('app.name')}>
          <Image src="/brand/pharmaos-lockup.svg" alt="PharmaOS" width={136} height={32} priority />
        </Link>
        <nav ref={menuRef} className="pharma-topbar-nav" aria-label="أقسام النظام">
          {topbarGroups.map((group) => {
            const primaryItem = group.items[0];
            if (!primaryItem) return null;
            const active = group.hrefs.some(
              (href) => pathname === href || pathname.startsWith(`${href}/`),
            );
            const hasSubpages = group.items.length > 1;
            if (hasSubpages) {
              return (
                <div key={group.id} className="pharma-topbar-menu-wrap">
                  <button
                    type="button"
                    className={`pharma-topbar-link pharma-topbar-menu-trigger${active ? ' is-active' : ''}`}
                    aria-haspopup="menu"
                    aria-expanded={openMenu === group.id}
                    onClick={(event) => toggleMenu(event, group.id)}
                  >
                    <span>{group.label}</span>
                    <span className="pharma-menu-chevron" aria-hidden="true">
                      ⌄
                    </span>
                  </button>
                  {openMenu === group.id && (
                    <div
                      className="pharma-topbar-menu"
                      role="menu"
                      style={menuPosition ?? undefined}
                    >
                      {group.items.map((item) => (
                        <Link
                          key={item.href}
                          href={item.href}
                          role="menuitem"
                          className="pharma-topbar-menu-item"
                          onPointerDown={(event) => event.stopPropagation()}
                          onClick={(event) => {
                            event.preventDefault();
                            setOpenMenu(null);
                            router.push(item.href);
                          }}
                        >
                          <Icon name={item.icon} size={15} />
                          <span>{t(item.labelKey)}</span>
                        </Link>
                      ))}
                    </div>
                  )}
                </div>
              );
            }
            return (
              <Link
                key={group.id}
                href={primaryItem.href}
                className={`pharma-topbar-link${active ? ' is-active' : ''}`}
              >
                {group.label}
              </Link>
            );
          })}
        </nav>
        <NativeWindowControls />
        <div className="pharma-window-controls"></div>
      </header>
    </>
  );
}

function NativeWindowControls() {
  const [available, setAvailable] = useState(false);

  useEffect(() => {
    setAvailable(Boolean(window.pharmaos?.windowControls));
  }, []);

  if (!available) return null;

  const control = (action: 'minimize' | 'toggleMaximize' | 'close') => {
    const handler = window.pharmaos?.windowControls?.[action];
    if (handler) void handler();
  };

  return (
    <div className="pharma-native-controls" aria-label="أزرار نافذة PharmaOS">
      <button
        type="button"
        title="تصغير النافذة"
        aria-label="تصغير النافذة"
        onClick={() => control('minimize')}
      >
        <span aria-hidden="true">—</span>
      </button>
      <button
        type="button"
        title="تكبير أو استعادة النافذة"
        aria-label="تكبير أو استعادة النافذة"
        onClick={() => control('toggleMaximize')}
      >
        <span aria-hidden="true">□</span>
      </button>
      <button
        type="button"
        title="إغلاق النافذة"
        aria-label="إغلاق النافذة"
        className="is-close"
        onClick={() => control('close')}
      >
        <span aria-hidden="true">×</span>
      </button>
    </div>
  );
}

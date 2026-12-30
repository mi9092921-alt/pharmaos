'use client';

import { ConfirmDialog, Icon, cn } from '@pharmaos/ui';
import { useQuery, useQueries } from '@tanstack/react-query';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';

import {
  getUnreadCount,
  listInventoryBranches,
  listShortages,
  logout as apiLogout,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { t } from '@/lib/i18n';
import { NAV_ITEMS, type NavItem, canAccess } from '@/lib/nav';

const DEFAULT_RAIL_HREFS = ['/', '/pos', '/inventory', '/notifications', '/reports'];
const FIXED_RAIL_HREFS = ['/', '/notifications'];
const ROLE_RAIL_DEFAULTS: Record<string, string[]> = {
  cashier: ['/', '/pos', '/notifications', '/returns'],
  pharmacist: ['/', '/pos', '/prescriptions', '/inventory', '/shortages', '/notifications'],
  data_entry: ['/', '/catalog', '/inventory', '/purchases', '/shortages'],
  branch_manager: ['/', '/pos', '/inventory', '/shortages', '/reports', '/notifications'],
  super_admin: ['/', '/pos', '/inventory', '/reports', '/notifications', '/settings'],
  viewer: ['/', '/inventory', '/reports', '/notifications'],
};
const RAIL_STORAGE_KEY = 'pharmaos.rail-items.v2';
const MAX_RAIL_ITEMS = 7;

function isFixedRailHref(href: string) {
  return FIXED_RAIL_HREFS.includes(href);
}

function normalizeRailHrefs(hrefs: string[], fallbackHrefs: string[], availableHrefs: Set<string>) {
  const source = hrefs.length > 0 ? hrefs : fallbackHrefs;
  const fixed = FIXED_RAIL_HREFS.filter((href) => availableHrefs.has(href));
  const custom = source.filter(
    (href, index, all) =>
      availableHrefs.has(href) && !isFixedRailHref(href) && all.indexOf(href) === index,
  );
  return [...fixed, ...custom].slice(0, MAX_RAIL_ITEMS);
}

function Rail() {
  const pathname = usePathname();
  const router = useRouter();
  const hasPermission = useAuth((state) => state.hasPermission);
  const user = useAuth((state) => state.user);
  const setUser = useAuth((state) => state.setUser);
  const [selectedHrefs, setSelectedHrefs] = useState(DEFAULT_RAIL_HREFS);
  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [storageReady, setStorageReady] = useState(false);
  const [draggedHref, setDraggedHref] = useState<string | null>(null);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const defaultHrefs = ROLE_RAIL_DEFAULTS[user?.role ?? ''] ?? DEFAULT_RAIL_HREFS;
  const storageKey = `${RAIL_STORAGE_KEY}:${user?.id ?? 'guest'}`;
  const availableItems = useMemo(
    () =>
      NAV_ITEMS.filter(
        (item) => !item.internalOnly && item.ready && canAccess(item, hasPermission),
      ),
    [hasPermission, user?.id, user?.role, user?.permissions],
  );
  const availableHrefs = useMemo(
    () => new Set(availableItems.map((item) => item.href)),
    [availableItems],
  );
  const canNotifications = hasPermission('notifications.view');
  const canShortages = hasPermission('inventory.view');
  const unreadQuery = useQuery({
    queryKey: ['notifications-unread'],
    queryFn: () => getUnreadCount(),
    enabled: canNotifications,
    refetchInterval: 30_000,
  });
  const branchesQuery = useQuery({
    queryKey: ['inv-branches'],
    queryFn: listInventoryBranches,
    enabled: canShortages,
  });
  const shortageQueries = useQueries({
    queries: (branchesQuery.data ?? []).map((branch) => ({
      queryKey: ['shortages-open-count', branch.id],
      queryFn: () => listShortages(branch.id, { status: 'open', limit: 1 }),
      enabled: canShortages,
      refetchInterval: 30_000,
    })),
  });
  const openShortages = shortageQueries.reduce(
    (total, query) => total + (query.data?.total ?? 0),
    0,
  );
  const items = selectedHrefs
    .map((href) => availableItems.find((item) => item.href === href))
    .filter((item): item is NavItem => Boolean(item));

  useEffect(() => {
    if (!storageReady || availableItems.length === 0) return;
    setSelectedHrefs((current) => {
      const valid = current.filter((href) => availableHrefs.has(href));
      if (valid.length > 0) {
        const next = valid.slice(0, MAX_RAIL_ITEMS);
        return next.length === current.length &&
          next.every((href, index) => href === current[index])
          ? current
          : next;
      }
      const fallback = defaultHrefs.filter((href) => availableHrefs.has(href));
      return (fallback.length > 0 ? fallback : availableItems.map((item) => item.href)).slice(
        0,
        MAX_RAIL_ITEMS,
      );
    });
  }, [availableHrefs, availableItems, defaultHrefs, storageReady]);

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) ?? 'null') as unknown;
      const savedHrefs = Array.isArray(saved)
        ? saved.filter(
            (href): href is string => typeof href === 'string' && availableHrefs.has(href),
          )
        : [];
      const roleDefaults = defaultHrefs.filter((href) => availableHrefs.has(href));
      const fallbackHrefs =
        roleDefaults.length > 0
          ? roleDefaults
          : availableItems.slice(0, MAX_RAIL_ITEMS).map((item) => item.href);
      setSelectedHrefs(normalizeRailHrefs(savedHrefs, fallbackHrefs, availableHrefs));
    } catch {
      setSelectedHrefs(
        normalizeRailHrefs(
          defaultHrefs,
          availableItems.map((item) => item.href),
          availableHrefs,
        ),
      );
    } finally {
      setStorageReady(true);
    }
  }, [availableHrefs, availableItems, defaultHrefs, storageKey]);

  useEffect(() => {
    if (storageReady) localStorage.setItem(storageKey, JSON.stringify(selectedHrefs));
  }, [selectedHrefs, storageKey, storageReady]);

  useEffect(() => {
    if (!customizeOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setCustomizeOpen(false);
    };
    const onPointerDown = (event: PointerEvent) => {
      if (!(event.target instanceof Element)) return;
      if (
        !event.target.closest('.pharma-rail') &&
        !event.target.closest('.pharma-rail-customizer')
      ) {
        setCustomizeOpen(false);
      }
    };
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('pointerdown', onPointerDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('pointerdown', onPointerDown);
    };
  }, [customizeOpen]);

  const toggleItem = (href: string) => {
    if (isFixedRailHref(href)) return;
    setSelectedHrefs((current) =>
      current.includes(href)
        ? current.filter((item) => item !== href)
        : current.length < MAX_RAIL_ITEMS
          ? [...current, href]
          : current,
    );
  };

  const resetItems = () =>
    setSelectedHrefs(
      normalizeRailHrefs(
        defaultHrefs,
        availableItems.map((item) => item.href),
        availableHrefs,
      ),
    );

  const onLogout = async () => {
    try {
      await apiLogout();
    } finally {
      setUser(null);
      router.replace('/login');
    }
  };

  const moveItem = (href: string, direction: -1 | 1) => {
    if (isFixedRailHref(href)) return;
    setSelectedHrefs((current) => {
      const index = current.indexOf(href);
      const nextIndex = index + direction;
      const fixedCount = current.filter(isFixedRailHref).length;
      if (index < fixedCount || index < 0 || nextIndex < fixedCount || nextIndex >= current.length)
        return current;
      const next = [...current];
      const currentItem = next[index];
      const nextItem = next[nextIndex];
      if (!currentItem || !nextItem) return current;
      next[index] = nextItem;
      next[nextIndex] = currentItem;
      return next;
    });
  };

  const dropItem = (targetHref: string) => {
    if (
      !draggedHref ||
      draggedHref === targetHref ||
      isFixedRailHref(draggedHref) ||
      isFixedRailHref(targetHref)
    )
      return;
    setSelectedHrefs((current) => {
      const from = current.indexOf(draggedHref);
      const to = current.indexOf(targetHref);
      const fixedCount = current.filter(isFixedRailHref).length;
      if (from < fixedCount || to < fixedCount || from < 0 || to < 0) return current;
      const next = [...current];
      next.splice(from, 1);
      next.splice(to, 0, draggedHref);
      return next;
    });
    setDraggedHref(null);
  };

  const labelFor = (item: NavItem) => t(item.labelKey);
  const badgeFor = (href: string) => {
    if (href === '/notifications') return unreadQuery.data?.unread ?? 0;
    if (href === '/shortages') return openShortages;
    return 0;
  };

  return (
    <>
      <aside className="pharma-rail" aria-label={t('rail.label')}>
        <div className="pharma-rail-actions">
          {items.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              aria-label={labelFor(item)}
              title={labelFor(item)}
              data-tooltip={labelFor(item)}
              aria-current={pathname === item.href ? 'page' : undefined}
              className={cn('pharma-rail-button', pathname === item.href && 'is-active')}
            >
              <Icon name={item.icon} size={17} />
              {badgeFor(item.href) > 0 && (
                <span
                  className="pharma-rail-badge"
                  aria-label={t('rail.alert_count', { count: badgeFor(item.href) })}
                >
                  {badgeFor(item.href) > 99 ? '99+' : badgeFor(item.href)}
                </span>
              )}
            </Link>
          ))}
        </div>

        <button
          type="button"
          className="pharma-rail-button pharma-rail-customize"
          aria-label={t('rail.customize')}
          aria-expanded={customizeOpen}
          title={t('rail.customize')}
          data-tooltip={t('rail.customize')}
          onClick={() => setCustomizeOpen((open) => !open)}
        >
          <Icon name="plus" size={17} />
        </button>
        <button
          type="button"
          className="pharma-rail-button pharma-rail-logout"
          aria-label={t('shell.logout')}
          title={t('shell.logout')}
          data-tooltip={t('shell.logout')}
          onClick={() => setConfirmLogout(true)}
        >
          <Icon name="logout" size={17} />
        </button>
      </aside>

      {customizeOpen && (
        <div className="pharma-rail-customizer" role="dialog" aria-label={t('rail.customize')}>
          <div className="pharma-rail-customizer-heading">
            <strong>{t('rail.customize')}</strong>
            <button
              type="button"
              onClick={() => setCustomizeOpen(false)}
              aria-label={t('command.close')}
            >
              <Icon name="x" size={15} />
            </button>
          </div>
          <p>{t('rail.customize_hint', { max: MAX_RAIL_ITEMS })}</p>
          <div className="pharma-rail-options" role="group" aria-label={t('rail.selected_label')}>
            {items.map((item, index) => (
              <div
                key={item.href}
                className="pharma-rail-option is-selected"
                draggable={!isFixedRailHref(item.href)}
                onDragStart={() => setDraggedHref(item.href)}
                onDragOver={(event) => event.preventDefault()}
                onDrop={() => dropItem(item.href)}
                onDragEnd={() => setDraggedHref(null)}
              >
                <input
                  type="checkbox"
                  checked={selectedHrefs.includes(item.href)}
                  disabled={isFixedRailHref(item.href)}
                  onChange={() => toggleItem(item.href)}
                />
                <Icon name={item.icon} size={15} />
                <span>{labelFor(item)}</span>
                {isFixedRailHref(item.href) && (
                  <small className="pharma-rail-fixed-label">{t('rail.fixed')}</small>
                )}
                <span className="pharma-rail-option-actions">
                  <button
                    type="button"
                    aria-label={t('rail.move_up', { label: labelFor(item) })}
                    disabled={isFixedRailHref(item.href) || index === 0}
                    onClick={() => moveItem(item.href, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    aria-label={t('rail.move_down', { label: labelFor(item) })}
                    disabled={isFixedRailHref(item.href) || index === items.length - 1}
                    onClick={() => moveItem(item.href, 1)}
                  >
                    ↓
                  </button>
                </span>
              </div>
            ))}
            {availableItems
              .filter((item) => !selectedHrefs.includes(item.href))
              .map((item) => (
                <label key={item.href} className="pharma-rail-option">
                  <input
                    type="checkbox"
                    checked={false}
                    disabled={selectedHrefs.length >= MAX_RAIL_ITEMS}
                    onChange={() => toggleItem(item.href)}
                  />
                  <Icon name={item.icon} size={15} />
                  <span>{labelFor(item)}</span>
                </label>
              ))}
            {items.length === 0 && availableItems.length === 0 && (
              <p className="pharma-rail-empty">{t('rail.empty')}</p>
            )}
          </div>
          <button type="button" className="pharma-rail-reset" onClick={resetItems}>
            {t('rail.reset')}
          </button>
        </div>
      )}
      <ConfirmDialog
        open={confirmLogout}
        onClose={() => setConfirmLogout(false)}
        onConfirm={() => {
          setConfirmLogout(false);
          void onLogout();
        }}
        title={t('confirm.sign_out.title')}
        message={t('confirm.sign_out.body')}
        confirmLabel={t('shell.logout')}
        cancelLabel={t('users.cancel')}
      />
    </>
  );
}

export function Sidebar() {
  return <Rail />;
}

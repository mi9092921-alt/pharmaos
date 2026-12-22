'use client';

import { Button, ConfirmDialog, Icon, OverflowFades, cn } from '@pharmaos/ui';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from 'react';

import { t } from '@/lib/i18n';
import { NAV_ITEMS } from '@/lib/nav';
import { MAX_TABS, getTabPathname, useTabsStore } from '@/lib/tabs-store';
import { toast } from '@/lib/toast-store';

type TabMenuState = { kind: 'context'; href: string; x: number; y: number } | null;

type PendingBulkClose = { kind: 'others'; href: string } | { kind: 'all' };

export function TabBar() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const router = useRouter();
  const tabs = useTabsStore((state) => state.tabs);
  const hydrate = useTabsStore((state) => state.hydrate);
  const ensure = useTabsStore((state) => state.ensure);
  const openPos = useTabsStore((state) => state.openPos);
  const close = useTabsStore((state) => state.close);
  const closeOthers = useTabsStore((state) => state.closeOthers);
  const closeAll = useTabsStore((state) => state.closeAll);
  const move = useTabsStore((state) => state.move);
  const [pendingClose, setPendingClose] = useState<string | null>(null);
  const [pendingBulkClose, setPendingBulkClose] = useState<PendingBulkClose | null>(null);
  const [tabMenu, setTabMenu] = useState<TabMenuState>(null);
  const [draggedHref, setDraggedHref] = useState<string | null>(null);
  const tabListRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    href: string;
    startX: number;
    startY: number;
    active: boolean;
  } | null>(null);
  const suppressClickRef = useRef(false);
  const currentHref = searchParams.toString() ? `${pathname}?${searchParams.toString()}` : pathname;

  useEffect(() => hydrate(), [hydrate]);
  useEffect(() => {
    if (!ensure(currentHref)) toast.info(t('tabs.limit'));
  }, [ensure, currentHref]);
  const labels = useMemo(() => new Map(NAV_ITEMS.map((item) => [item.href, item.labelKey])), []);
  const tabList = useMemo(() => {
    if (tabs.some((tab) => tab.href === currentHref)) return tabs;
    return [...tabs, { id: 'current', href: currentHref, dirty: false }];
  }, [currentHref, tabs]);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      tabListRef.current
        ?.querySelector<HTMLElement>('[aria-selected="true"]')
        ?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [currentHref, tabList.length]);
  useEffect(() => {
    if (!tabMenu) return;
    const onPointerDown = (event: PointerEvent) => {
      if ((event.target as HTMLElement).closest('.pharma-tabs-context-menu')) return;
      setTabMenu(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setTabMenu(null);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [tabMenu]);
  const closeTab = (href: string) => {
    const tab = tabs.find((item) => item.href === href);
    if (tab?.dirty) {
      setPendingClose(href);
      return;
    }
    closeAndNavigate(href);
  };
  const closeAndNavigate = (href: string) => {
    const index = tabList.findIndex((tab) => tab.href === href);
    const next = tabList[index + 1] ?? tabList[index - 1];
    close(href);
    if (href === currentHref) router.push(next?.href ?? '/');
  };
  const closeOthersAndNavigate = (href: string) => {
    closeOthers(href);
    if (href !== currentHref) router.push(href);
  };
  const closeAllAndNavigate = () => {
    closeAll();
    if (currentHref !== '/') router.push('/');
  };
  const requestBulkClose = (action: PendingBulkClose) => {
    setTabMenu(null);
    const hasDirtyTabs =
      action.kind === 'all'
        ? tabs.some((tab) => tab.dirty)
        : tabs.some((tab) => tab.href !== action.href && tab.dirty);
    if (hasDirtyTabs) {
      setPendingBulkClose(action);
      return;
    }
    if (action.kind === 'all') closeAllAndNavigate();
    else closeOthersAndNavigate(action.href);
  };
  const isPosHref = (href: string) => getTabPathname(href) === '/pos';
  const openNewPos = () => {
    const href = openPos();
    if (href) router.push(href);
  };
  const handleTabPointerDown = (event: ReactPointerEvent<HTMLDivElement>, href: string) => {
    if (event.button !== 0) return;
    dragRef.current = {
      href,
      startX: event.clientX,
      startY: event.clientY,
      active: false,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const handleTabPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    if (!drag.active && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 6)
      return;
    drag.active = true;
    suppressClickRef.current = true;
    setDraggedHref(drag.href);
    event.preventDefault();
    const target = document
      .elementFromPoint(event.clientX, event.clientY)
      ?.closest<HTMLElement>('[data-tab-href]');
    const targetHref = target?.dataset.tabHref;
    if (targetHref && targetHref !== drag.href) move(drag.href, targetHref);
  };
  const handleTabPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (dragRef.current?.active) {
      suppressClickRef.current = true;
      window.setTimeout(() => {
        suppressClickRef.current = false;
      }, 0);
    }
    dragRef.current = null;
    setDraggedHref(null);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  return (
    <>
      <div className="pharma-tabs-shell" aria-label={t('tabs.title')}>
        <OverflowFades className="pharma-tabs-overflow min-w-0 flex-1">
          <div
            ref={tabListRef}
            role="tablist"
            className="pharma-tabs-list"
            aria-label={t('tabs.title')}
          >
            {tabList.map((tab) => {
              const active = tab.href === currentHref;
              const tabPathname = getTabPathname(tab.href);
              const labelKey = labels.get(tabPathname) ?? 'nav.dashboard';
              const posNumber = isPosHref(tab.href)
                ? tabList
                    .filter((candidate) => isPosHref(candidate.href))
                    .findIndex((candidate) => candidate.href === tab.href) + 1
                : null;
              return (
                <div
                  key={tab.href}
                  role="tab"
                  aria-selected={active}
                  tabIndex={active ? 0 : -1}
                  data-tab-href={tab.href}
                  onPointerDown={(event) => handleTabPointerDown(event, tab.href)}
                  onPointerMove={handleTabPointerMove}
                  onPointerUp={handleTabPointerUp}
                  onPointerCancel={handleTabPointerUp}
                  onClick={(event) => {
                    if ((event.target as HTMLElement).closest('.pharma-tab-close')) return;
                    if (suppressClickRef.current) {
                      suppressClickRef.current = false;
                      return;
                    }
                    router.push(tab.href);
                  }}
                  onContextMenu={(event) => {
                    event.preventDefault();
                    setTabMenu({
                      kind: 'context',
                      href: tab.href,
                      x: event.clientX,
                      y: event.clientY,
                    });
                  }}
                  className={cn(
                    'pharma-tab group',
                    active ? 'is-active' : '',
                    draggedHref === tab.href ? 'is-dragging' : '',
                  )}
                >
                  <span className="pharma-tab-favicon" aria-hidden="true">
                    <Icon
                      name={
                        NAV_ITEMS.find((item) => item.href === tabPathname)?.icon ?? 'dashboard'
                      }
                      size={12}
                    />
                  </span>
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation();
                      if (suppressClickRef.current) {
                        suppressClickRef.current = false;
                        return;
                      }
                      router.push(tab.href);
                    }}
                    className="pharma-tab-label max-w-40 truncate focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                  >
                    {t(labelKey)}
                    {posNumber ? ` ${posNumber}` : ''}
                    {tab.dirty && (
                      <span className="ms-1 text-warning" aria-label={t('tabs.unsaved')}>
                        •
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    onPointerDown={(event) => event.stopPropagation()}
                    onClick={() => closeTab(tab.href)}
                    aria-label={`${t('tabs.close')} ${t(labelKey)}`}
                    className="pharma-tab-close flex size-6 items-center justify-center rounded text-muted-text opacity-70 hover:bg-danger-soft hover:text-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                  >
                    <Icon name="x" size={14} />
                  </button>
                </div>
              );
            })}
          </div>
        </OverflowFades>
        <div className="pharma-tab-actions">
          <Button
            variant="outline"
            size="sm"
            onClick={openNewPos}
            disabled={tabs.length >= MAX_TABS}
            title={tabs.length >= MAX_TABS ? t('tabs.limit') : t('tabs.new_pos')}
            aria-label={t('tabs.new_pos')}
            className="pharma-tab-add shrink-0"
          >
            <Icon name="plus" size={15} />
            <span className="sr-only">{t('tabs.new_pos')}</span>
          </Button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            title={t('tabs.refresh')}
            aria-label={t('tabs.refresh')}
            className="pharma-tab-utility"
          >
            <Icon name="refresh" size={15} />
          </button>
        </div>
      </div>
      {tabMenu?.kind === 'context' && (
        <div
          className="pharma-tabs-context-menu"
          role="menu"
          style={{
            top: Math.max(8, Math.min(tabMenu.y, window.innerHeight - 130)),
            left: Math.max(8, Math.min(tabMenu.x, window.innerWidth - 200)),
          }}
          onPointerDown={(event) => event.stopPropagation()}
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setTabMenu(null);
              closeTab(tabMenu.href);
            }}
          >
            {t('tabs.close_tab')}
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => requestBulkClose({ kind: 'others', href: tabMenu.href })}
          >
            {t('tabs.close_others')}
          </button>
          <button type="button" role="menuitem" onClick={() => requestBulkClose({ kind: 'all' })}>
            {t('tabs.close_all')}
          </button>
        </div>
      )}
      <ConfirmDialog
        open={pendingClose !== null || pendingBulkClose !== null}
        onClose={() => {
          setPendingClose(null);
          setPendingBulkClose(null);
        }}
        onConfirm={() => {
          if (pendingClose) {
            closeAndNavigate(pendingClose);
            setPendingClose(null);
            return;
          }
          if (pendingBulkClose?.kind === 'all') closeAllAndNavigate();
          if (pendingBulkClose?.kind === 'others') closeOthersAndNavigate(pendingBulkClose.href);
          setPendingBulkClose(null);
        }}
        title={t('tabs.unsaved_title')}
        message={t('tabs.unsaved_body')}
        confirmLabel={t('tabs.close_anyway')}
        cancelLabel={t('users.cancel')}
        danger
      />
    </>
  );
}

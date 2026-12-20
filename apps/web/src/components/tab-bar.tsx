'use client';

import { Button, ConfirmDialog, Icon, OverflowFades, cn } from '@pharmaos/ui';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';

import { t } from '@/lib/i18n';
import { NAV_ITEMS } from '@/lib/nav';
import { MAX_TABS, useTabsStore } from '@/lib/tabs-store';

export function TabBar() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const router = useRouter();
  const tabs = useTabsStore((state) => state.tabs);
  const hydrate = useTabsStore((state) => state.hydrate);
  const ensure = useTabsStore((state) => state.ensure);
  const openPos = useTabsStore((state) => state.openPos);
  const close = useTabsStore((state) => state.close);
  const [pendingClose, setPendingClose] = useState<string | null>(null);
  const currentHref = searchParams.toString() ? `${pathname}?${searchParams.toString()}` : pathname;

  useEffect(() => hydrate(), [hydrate]);
  useEffect(() => ensure(currentHref), [ensure, currentHref]);

  const labels = useMemo(() => new Map(NAV_ITEMS.map((item) => [item.href, item.labelKey])), []);
  const tabList = tabs.length > 0 ? tabs : [{ id: 'current', href: currentHref, dirty: false }];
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
  const isPosHref = (href: string) => new URL(href, 'http://pharmaos.local').pathname === '/pos';
  const openNewPos = () => {
    const href = openPos();
    if (href) router.push(href);
  };

  return (
    <>
      <div
        className="flex items-center gap-2 border-b border-border bg-surface-elevated px-3 sm:px-6"
        aria-label={t('tabs.title')}
      >
        <OverflowFades className="min-w-0 flex-1">
          <div role="tablist" className="flex min-h-11 items-end gap-1 whitespace-nowrap">
            {tabList.map((tab) => {
              const active = tab.href === currentHref;
              const labelKey =
                labels.get(new URL(tab.href, 'http://pharmaos.local').pathname) ?? 'nav.dashboard';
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
                  className={cn(
                    'group flex h-10 items-center gap-2 border-b-2 px-3 text-sm font-semibold transition-colors',
                    active
                      ? 'border-primary-600 text-primary-700'
                      : 'border-transparent text-muted-text hover:text-text',
                  )}
                >
                  <button
                    type="button"
                    onClick={() => router.push(tab.href)}
                    className="max-w-40 truncate focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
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
                    onClick={() => closeTab(tab.href)}
                    aria-label={`${t('tabs.close')} ${t(labelKey)}`}
                    className="flex size-6 items-center justify-center rounded text-muted-text opacity-70 hover:bg-danger-soft hover:text-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                  >
                    <Icon name="x" size={14} />
                  </button>
                </div>
              );
            })}
          </div>
        </OverflowFades>
        <Button
          variant="outline"
          size="sm"
          onClick={openNewPos}
          disabled={tabs.length >= MAX_TABS}
          title={tabs.length >= MAX_TABS ? t('tabs.limit') : t('tabs.new_pos')}
          aria-label={t('tabs.new_pos')}
          className="shrink-0"
        >
          <Icon name="plus" size={15} />
          <span className="hidden md:inline">{t('tabs.new_pos')}</span>
        </Button>
      </div>
      <ConfirmDialog
        open={pendingClose !== null}
        onClose={() => setPendingClose(null)}
        onConfirm={() => {
          if (pendingClose) closeAndNavigate(pendingClose);
          setPendingClose(null);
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

'use client';

import { Icon, SearchField, type IconName } from '@pharmaos/ui';
import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';

import { listCustomers, searchMedications } from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { getLocale } from '@/lib/format';
import { t } from '@/lib/i18n';
import { NAV_ITEMS, canAccess } from '@/lib/nav';
import { useDebouncedValue } from '@/lib/use-debounced-value';

type Result = { id: string; label: string; detail?: string; href: string; icon: IconName };

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const user = useAuth((state) => state.user);
  const hasPermission = useAuth((state) => state.hasPermission);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Result[]>([]);
  const [loading, setLoading] = useState(false);
  const debounced = useDebouncedValue(query.trim(), 220);

  const navigation = useMemo(
    () =>
      NAV_ITEMS.filter(
        (item) => !item.internalOnly && item.ready && canAccess(item, hasPermission),
      ),
    [hasPermission, user],
  );

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setResults([]);
  }, [open]);

  useEffect(() => {
    if (!open || debounced.length < 2) return;
    let cancelled = false;
    setLoading(true);
    void Promise.allSettled([
      searchMedications(debounced),
      listCustomers({ search: debounced }),
    ]).then(([medications, customers]) => {
      if (cancelled) return;
      const medicationResults: Result[] =
        medications.status === 'fulfilled'
          ? medications.value.map((item) => ({
              id: `med-${item.id}`,
              label: item.trade_name_ar || item.trade_name,
              detail: item.trade_name,
              href: '/catalog',
              icon: 'catalog' as const,
            }))
          : [];
      const customerResults: Result[] =
        customers.status === 'fulfilled'
          ? customers.value.map((item) => ({
              id: `customer-${item.id}`,
              label: item.name,
              detail: item.phone ?? undefined,
              href: '/customers',
              icon: 'customers' as const,
            }))
          : [];
      setResults([...medicationResults, ...customerResults]);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [debounced, open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  const choose = (href: string) => {
    onClose();
    router.push(href);
  };
  const locale = getLocale();
  const visibleNavigation = navigation.filter(
    (item) =>
      !debounced ||
      t(item.labelKey).toLocaleLowerCase(locale).includes(debounced.toLocaleLowerCase(locale)),
  );

  return (
    <div
      className="fixed inset-0 z-[60] bg-overlay p-4 sm:p-10"
      role="presentation"
      onMouseDown={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('command.title')}
        className="mx-auto w-full max-w-2xl overflow-hidden rounded-[var(--radius-lg)] border border-border bg-surface-elevated shadow-2xl"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="border-b border-border p-3">
          <SearchField
            autoFocus
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t('command.placeholder')}
            aria-label={t('command.title')}
            clearLabel={t('common.clear_search')}
            onClear={() => setQuery('')}
          />
        </div>
        <div className="max-h-[min(60vh,34rem)] overflow-y-auto p-2">
          {visibleNavigation.length > 0 && (
            <section aria-labelledby="command-navigation-heading">
              <h2
                id="command-navigation-heading"
                className="px-3 py-2 text-xs font-bold uppercase tracking-wide text-muted-text"
              >
                {t('command.navigation')}
              </h2>
              {visibleNavigation.map((item) => (
                <ResultRow
                  key={item.href}
                  label={t(item.labelKey)}
                  icon={item.icon}
                  onClick={() => choose(item.href)}
                />
              ))}
            </section>
          )}
          {debounced.length >= 2 && (
            <section
              aria-labelledby="command-data-heading"
              className="mt-2 border-t border-border pt-2"
            >
              <h2
                id="command-data-heading"
                className="px-3 py-2 text-xs font-bold uppercase tracking-wide text-muted-text"
              >
                {t('command.catalog')} / {t('command.customers')}
              </h2>
              {loading ? (
                <p className="px-3 py-6 text-sm text-muted-text">{t('command.loading')}</p>
              ) : results.length > 0 ? (
                results.map((result) => (
                  <ResultRow
                    key={result.id}
                    label={result.label}
                    detail={result.detail}
                    icon={result.icon}
                    onClick={() => choose(result.href)}
                  />
                ))
              ) : (
                <p className="px-3 py-6 text-sm text-muted-text">{t('command.no_results')}</p>
              )}
            </section>
          )}
          {!visibleNavigation.length && debounced.length < 2 && (
            <p className="px-3 py-6 text-sm text-muted-text">{t('command.no_results')}</p>
          )}
        </div>
        <div className="flex items-center justify-between border-t border-border px-4 py-2 text-xs text-muted-text">
          <span>Ctrl K / ⌘ K</span>
          <span>{t('command.close')} Esc</span>
        </div>
      </div>
    </div>
  );
}

function ResultRow({
  label,
  detail,
  icon,
  onClick,
}: {
  label: string;
  detail?: string;
  icon: IconName;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex w-full items-center gap-3 rounded-[var(--radius-md)] px-3 py-3 text-start hover:bg-primary-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
    >
      <span className="flex size-8 items-center justify-center rounded-[var(--radius-sm)] bg-primary-50 text-primary-600">
        <Icon name={icon} size={16} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-semibold text-text">{label}</span>
        {detail && (
          <span className="block truncate text-xs text-muted-text" dir="ltr">
            {detail}
          </span>
        )}
      </span>
    </button>
  );
}

'use client';

import { Icon, Spinner } from '@pharmaos/ui';
import { useQuery } from '@tanstack/react-query';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';

import {
  getAlertsSummary,
  getCurrentCashSession,
  getCurrentTill,
  getSettings,
  listCustomers,
  listInventoryBranches,
  listPurchaseSuppliers,
  searchMedications,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatMoney, getLocale } from '@/lib/format';
import { t } from '@/lib/i18n';
import { NAV_ITEMS, type NavItem, canAccess } from '@/lib/nav';
import { useDebouncedValue } from '@/lib/use-debounced-value';
import { useOnline } from '@/lib/use-online';

type DashboardSection = {
  id: string;
  titleKey: string;
  icon: NavItem['icon'];
  hrefs: string[];
};

type DashboardSearchResult = {
  id: string;
  label: string;
  detail?: string;
  href: string;
  icon: NavItem['icon'];
};

const DASHBOARD_SECTIONS: DashboardSection[] = [
  {
    id: 'sales',
    titleKey: 'dashboard.section.sales',
    icon: 'pos',
    hrefs: ['/pos', '/returns', '/prescriptions', '/receivables'],
  },
  {
    id: 'purchases',
    titleKey: 'dashboard.section.purchases',
    icon: 'purchases',
    hrefs: ['/purchases'],
  },
  {
    id: 'warehouse',
    titleKey: 'dashboard.section.warehouse',
    icon: 'inventory',
    hrefs: ['/inventory', '/catalog', '/catalog/trust', '/stocktake', '/shortages'],
  },
  {
    id: 'accounts',
    titleKey: 'dashboard.section.accounts',
    icon: 'finance',
    hrefs: ['/finance', '/cashier', '/receivables'],
  },
  {
    id: 'people',
    titleKey: 'dashboard.section.people',
    icon: 'customers',
    hrefs: ['/customers', '/purchases'],
  },
  {
    id: 'records',
    titleKey: 'dashboard.section.records',
    icon: 'reports',
    hrefs: ['/reports', '/audit', '/alerts', '/notifications'],
  },
];

function navItemFor(href: string, hasPermission: (permission: string) => boolean) {
  const item = NAV_ITEMS.find((candidate) => candidate.href === href);
  return item && canAccess(item, hasPermission) ? item : null;
}

export default function DashboardHome() {
  const router = useRouter();
  const user = useAuth((s) => s.user);
  const hasPermission = useAuth((s) => s.hasPermission);
  const online = useOnline();
  const [query, setQuery] = useState('');
  const [dataSearchResults, setDataSearchResults] = useState<DashboardSearchResult[]>([]);
  const [dataSearchLoading, setDataSearchLoading] = useState(false);
  const canAlerts = hasPermission('alerts.view');
  const canCashier = hasPermission('cashier.open_session');
  const canSettings = hasPermission('settings.view');
  const summaryQuery = useQuery({
    queryKey: ['alerts-summary'],
    queryFn: () => getAlertsSummary({}),
    enabled: canAlerts,
  });
  const urgent = (summaryQuery.data?.critical ?? 0) + (summaryQuery.data?.danger ?? 0);
  const normalizedQuery = query.trim().toLocaleLowerCase(getLocale());
  const debouncedQuery = useDebouncedValue(query.trim(), 220);
  const currentTillQuery = useQuery({
    queryKey: ['current-till'],
    queryFn: getCurrentTill,
    enabled: canCashier && canSettings,
    staleTime: 30_000,
  });
  const branchesQuery = useQuery({
    queryKey: ['inv-branches'],
    queryFn: listInventoryBranches,
    enabled: hasPermission('inventory.view'),
  });
  const branches = branchesQuery.data ?? [];
  const tillBranchId = currentTillQuery.data?.till?.branch_id;
  // With one branch there is nothing to ask the till registry.
  const currentBranchId = tillBranchId ?? (branches.length === 1 ? branches[0]?.id : undefined);
  const nameBranch = branches.find((b) => b.id === currentBranchId) ?? branches[0];
  const settingsQuery = useQuery({
    queryKey: ['branch-settings', nameBranch?.id],
    queryFn: () => getSettings(nameBranch?.id as string),
    enabled: canSettings && Boolean(nameBranch),
  });
  const pharmacyName = settingsQuery.data?.pharmacy_name || nameBranch?.name || t('app.name');
  const cashSessionQuery = useQuery({
    queryKey: ['current-cash-session', currentBranchId],
    queryFn: () => getCurrentCashSession(currentBranchId as string),
    enabled: canCashier && Boolean(currentBranchId),
    staleTime: 30_000,
  });
  useEffect(() => {
    if (debouncedQuery.length < 2) {
      setDataSearchResults([]);
      setDataSearchLoading(false);
      return;
    }
    let cancelled = false;
    setDataSearchLoading(true);
    void Promise.allSettled([
      searchMedications(debouncedQuery),
      listCustomers({ search: debouncedQuery }),
      listPurchaseSuppliers({ search: debouncedQuery }),
    ]).then(([medications, customers, suppliers]) => {
      if (cancelled) return;
      const medicationResults: DashboardSearchResult[] =
        medications.status === 'fulfilled'
          ? medications.value.map((item) => ({
              id: `med-${item.id}`,
              label: item.trade_name_ar || item.trade_name,
              detail: item.trade_name,
              href: '/catalog',
              icon: 'catalog' as const,
            }))
          : [];
      const customerResults: DashboardSearchResult[] =
        customers.status === 'fulfilled'
          ? customers.value.map((item) => ({
              id: `customer-${item.id}`,
              label: item.name,
              detail: item.phone ?? undefined,
              href: '/customers',
              icon: 'customers' as const,
            }))
          : [];
      const supplierResults: DashboardSearchResult[] =
        suppliers.status === 'fulfilled'
          ? suppliers.value.map((item) => ({
              id: `supplier-${item.id}`,
              label: item.name,
              detail: item.phone ?? item.contact_name ?? undefined,
              href: '/purchases',
              icon: 'purchases' as const,
            }))
          : [];
      setDataSearchResults([...medicationResults, ...customerResults, ...supplierResults]);
      setDataSearchLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [debouncedQuery]);

  const visibleNavItems = useMemo(
    () =>
      NAV_ITEMS.filter(
        (item) => !item.internalOnly && item.ready && canAccess(item, hasPermission),
      ),
    [hasPermission, user?.id, user?.role],
  );

  const visibleSections = useMemo(
    () =>
      DASHBOARD_SECTIONS.map((section) => ({
        ...section,
        items: section.hrefs
          .map((href) => navItemFor(href, hasPermission))
          .filter((item): item is NavItem => Boolean(item)),
      }))
        .map((section) => ({
          ...section,
          items: section.items.filter(
            (item, index, all) =>
              all.findIndex((candidate) => candidate.href === item.href) === index,
          ),
        }))
        .filter((section) => section.items.length > 0),
    [hasPermission, user?.id, user?.role],
  );

  const sections = useMemo(
    () =>
      visibleSections
        .map((section) => ({
          ...section,
          items: section.items.filter(
            (item) =>
              !normalizedQuery ||
              t(item.labelKey).toLocaleLowerCase(getLocale()).includes(normalizedQuery),
          ),
        }))
        .filter((section) => section.items.length > 0),
    [normalizedQuery, visibleSections],
  );

  const searchResults = useMemo<DashboardSearchResult[]>(() => {
    if (!normalizedQuery) return [];
    const seen = new Set<string>();
    const navigationResults = visibleNavItems.flatMap((item) => {
      const matches = t(item.labelKey).toLocaleLowerCase(getLocale()).includes(normalizedQuery);
      if (!matches || seen.has(item.href)) return [];
      seen.add(item.href);
      return [
        { id: `nav-${item.href}`, label: t(item.labelKey), href: item.href, icon: item.icon },
      ];
    });
    return [...navigationResults, ...dataSearchResults];
  }, [dataSearchResults, normalizedQuery, visibleNavItems]);

  const openSearchResult = (href: string) => {
    setQuery('');
    router.push(href);
  };

  return (
    <div className="pharma-dashboard">
      {urgent > 0 && (
        <div className="pharma-alert-banner" role="status">
          <Icon name="alerts" size={16} />
          <strong>{t('dashboard.urgent_title')}</strong>
          <span>
            {urgent === 1
              ? t('dashboard.urgent_one')
              : t('dashboard.urgent_many', { count: urgent })}
          </span>
          <Link href="/alerts" aria-label={t('nav.alerts')}>
            <Icon name="eye" size={15} />
          </Link>
        </div>
      )}

      <section className="pharma-welcome" aria-label={t('dashboard.summary_label')}>
        <div className="pharma-pharmacy-name">
          <span className={`pharma-online-dot ${online ? '' : 'is-offline'}`} />
          <strong>{pharmacyName}</strong>
          <span className="pharma-separator">·</span>
          <span>{online ? t('shell.online') : t('shell.offline')}</span>
        </div>
        <div className="pharma-search-wrap">
          <label className="pharma-search-box">
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t('dashboard.search_placeholder')}
              aria-label={t('dashboard.search_label')}
              aria-controls="dashboard-search-results"
              aria-expanded={Boolean(query)}
            />
            <Icon name="search" size={18} />
          </label>
          {query && (
            <div id="dashboard-search-results" className="pharma-search-results" role="listbox">
              {dataSearchLoading ? (
                <p className="pharma-search-empty">{t('dashboard.searching')}</p>
              ) : searchResults.length > 0 ? (
                searchResults.map((item) => (
                  <button
                    key={item.href}
                    type="button"
                    role="option"
                    className="pharma-search-result"
                    onClick={() => openSearchResult(item.href)}
                  >
                    <Icon name={item.icon} size={15} />
                    <span>
                      <strong>{item.label}</strong>
                      {item.detail && <small>{item.detail}</small>}
                    </span>
                  </button>
                ))
              ) : (
                <p className="pharma-search-empty">{t('dashboard.no_results')}</p>
              )}
            </div>
          )}
        </div>
        <div className="pharma-account-strip">
          <span className="pharma-account-name">
            <span className="pharma-profile-dot" />
            {user?.full_name || t('dashboard.default_user')} ·{' '}
            {user?.role ? t(`role.${user.role}`) : t('dashboard.default_role')}
          </span>
          {cashSessionQuery.data?.session && (
            <>
              <span className="pharma-account-divider" />
              <span>
                {t('dashboard.opening_float')}{' '}
                <strong className="numeric">
                  : {formatMoney(cashSessionQuery.data.session.opening_float, 'EGP')}
                </strong>
              </span>
            </>
          )}
        </div>
        {query && (
          <p className="pharma-search-hint">
            {t('dashboard.search_results_count', { count: searchResults.length })}
          </p>
        )}
      </section>

      {summaryQuery.isLoading && <Spinner />}

      <div className="pharma-dashboard-grid">
        {sections.map((section) => (
          <section
            key={section.id}
            className="pharma-panel"
            aria-labelledby={`dashboard-${section.id}`}
          >
            <header className="pharma-panel-heading">
              <h2 id={`dashboard-${section.id}`}>{t(section.titleKey)}</h2>
              <Icon name={section.icon} size={16} />
            </header>
            <div className="pharma-action-grid">
              {section.items.map((item) => (
                <Link key={item.href} href={item.href} className="pharma-action">
                  <span>{t(item.labelKey)}</span>
                  <Icon name={item.icon} size={15} />
                </Link>
              ))}
            </div>
          </section>
        ))}
      </div>

      <footer className="pharma-footer">
        PharmaOS <span>•</span> {t('dashboard.footer')}
      </footer>
    </div>
  );
}

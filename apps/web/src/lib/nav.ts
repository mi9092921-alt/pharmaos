/**
 * Dashboard navigation — each item declares the permission required to see it.
 * The sidebar filters items with hasPermission (packages/shared matrix), so a
 * cashier never sees Reports/Settings, etc. Backend guards remain authoritative;
 * this is UX only.
 *
 * Routes for sections not yet built (Phase 1 milestones M3+) are included but
 * flagged `ready: false` so the shell can render them as disabled "coming soon"
 * entries — the information architecture is stable from the start.
 */

export interface NavItem {
  href: string;
  labelKey: string;
  permission: string;
  ready: boolean;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { href: '/', labelKey: 'nav.dashboard', permission: 'sales.view', ready: true },
  { href: '/pos', labelKey: 'nav.pos', permission: 'sales.create', ready: true },
  { href: '/catalog', labelKey: 'nav.catalog', permission: 'inventory.view', ready: true },
  {
    href: '/catalog/trust',
    labelKey: 'nav.catalog_trust',
    permission: 'inventory.view',
    ready: true,
  },
  { href: '/inventory', labelKey: 'nav.inventory', permission: 'inventory.view', ready: true },
  { href: '/stocktake', labelKey: 'nav.stocktake', permission: 'inventory.count', ready: true },
  { href: '/shortages', labelKey: 'nav.shortages', permission: 'inventory.view', ready: true },
  { href: '/purchases', labelKey: 'nav.purchases', permission: 'purchases.view', ready: true },
  { href: '/customers', labelKey: 'nav.customers', permission: 'customers.view', ready: true },
  {
    href: '/receivables',
    labelKey: 'nav.receivables',
    permission: 'receivables.view',
    ready: true,
  },
  { href: '/returns', labelKey: 'nav.returns', permission: 'sales.view', ready: true },
  {
    href: '/prescriptions',
    labelKey: 'nav.prescriptions',
    permission: 'prescriptions.view',
    ready: true,
  },
  { href: '/finance', labelKey: 'nav.finance', permission: 'finance.expenses', ready: true },
  // First-run setup: the one screen a pharmacy owner needs before the first
  // sale (licence, counter, printer test, catalog, verdict). Owner-level
  // because it creates the counter and finishes the install.
  { href: '/setup', labelKey: 'nav.setup', permission: 'settings.edit', ready: true },
  {
    href: '/compliance',
    labelKey: 'nav.compliance',
    permission: 'compliance.ereceipt',
    ready: true,
  },
  { href: '/cashier', labelKey: 'nav.cashier', permission: 'cashier.open_session', ready: true },
  { href: '/alerts', labelKey: 'nav.alerts', permission: 'alerts.view', ready: true },
  {
    href: '/notifications',
    labelKey: 'nav.notifications',
    permission: 'notifications.view',
    ready: true,
  },
  { href: '/reports', labelKey: 'nav.reports', permission: 'reports.inventory', ready: true },
  // Wave 1 §5: the owner's operational health screen (database, backup, disk,
  // external queues, printer, version, recent errors).
  {
    href: '/system-health',
    labelKey: 'nav.system_health',
    permission: 'settings.view',
    ready: true,
  },
  { href: '/users', labelKey: 'nav.users', permission: 'settings.users', ready: true },
  { href: '/settings', labelKey: 'nav.settings', permission: 'settings.view', ready: true },
  // Multi-till (design §6-§7): the counters this device serves, and the
  // gateway state computed for the request — never a stored badge.
  { href: '/tills', labelKey: 'nav.tills', permission: 'settings.view', ready: true },
  // Mobile devices (plan §5.2): pairing and revocation live beside settings,
  // because approving a phone is a settings-level act, not a daily task.
  { href: '/devices', labelKey: 'nav.devices', permission: 'settings.edit', ready: true },
  { href: '/about', labelKey: 'nav.about', permission: 'sales.view', ready: true },
];

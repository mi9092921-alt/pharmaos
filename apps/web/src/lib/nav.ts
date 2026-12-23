import type { IconName } from '@pharmaos/ui';

import { IAM_ACCESS } from './iam-access';

/** The single navigation registry used by the sidebar, mobile menu, command
 * palette, and dashboard tiles. Permission checks are still UX-only; every
 * backend route remains authoritative. */
export interface NavItem {
  href: string;
  labelKey: string;
  /** An array means any one of them is enough. */
  permission: string | readonly string[];
  ready: boolean;
  icon: IconName;
  section: string;
  internalOnly?: boolean;
}

export const NAV_ITEMS: readonly NavItem[] = [
  {
    href: '/',
    labelKey: 'nav.dashboard',
    permission: 'sales.view',
    ready: true,
    icon: 'dashboard',
    section: 'home',
  },
  {
    href: '/pos',
    labelKey: 'nav.pos',
    permission: 'sales.create',
    ready: true,
    icon: 'pos',
    section: 'operations',
  },
  {
    href: '/inventory',
    labelKey: 'nav.inventory',
    permission: 'inventory.view',
    ready: true,
    icon: 'inventory',
    section: 'operations',
  },
  {
    href: '/stocktake',
    labelKey: 'nav.stocktake',
    permission: 'inventory.count',
    ready: true,
    icon: 'stocktake',
    section: 'operations',
  },
  {
    href: '/shortages',
    labelKey: 'nav.shortages',
    permission: 'inventory.view',
    ready: true,
    icon: 'shortages',
    section: 'operations',
  },
  {
    href: '/catalog',
    labelKey: 'nav.catalog',
    permission: 'inventory.view',
    ready: true,
    icon: 'catalog',
    section: 'catalog',
  },
  {
    href: '/catalog/trust',
    labelKey: 'nav.catalog_trust',
    permission: 'inventory.view',
    ready: true,
    icon: 'catalog',
    section: 'catalog',
  },
  {
    href: '/purchases',
    labelKey: 'nav.purchases',
    permission: 'purchases.view',
    ready: true,
    icon: 'purchases',
    section: 'catalog',
  },
  {
    href: '/customers',
    labelKey: 'nav.customers',
    permission: 'customers.view',
    ready: true,
    icon: 'customers',
    section: 'sales',
  },
  {
    href: '/receivables',
    labelKey: 'nav.receivables',
    permission: 'receivables.view',
    ready: true,
    icon: 'finance',
    section: 'sales',
  },
  {
    href: '/returns',
    labelKey: 'nav.returns',
    permission: 'sales.view',
    ready: true,
    icon: 'returns',
    section: 'sales',
  },
  {
    href: '/prescriptions',
    labelKey: 'nav.prescriptions',
    permission: 'prescriptions.view',
    ready: true,
    icon: 'prescriptions',
    section: 'sales',
  },
  {
    href: '/finance',
    labelKey: 'nav.finance',
    permission: 'finance.expenses',
    ready: true,
    icon: 'finance',
    section: 'finance',
  },
  {
    href: '/compliance',
    labelKey: 'nav.compliance',
    permission: 'compliance.ereceipt',
    ready: true,
    icon: 'compliance',
    section: 'finance',
  },
  {
    href: '/cashier',
    labelKey: 'nav.cashier',
    permission: 'cashier.open_session',
    ready: true,
    icon: 'cashier',
    section: 'finance',
  },
  {
    href: '/reports',
    labelKey: 'nav.reports',
    permission: 'reports.inventory',
    ready: true,
    icon: 'reports',
    section: 'admin',
  },
  {
    href: '/alerts',
    labelKey: 'nav.alerts',
    permission: 'alerts.view',
    ready: true,
    icon: 'alerts',
    section: 'admin',
  },
  {
    href: '/notifications',
    labelKey: 'nav.notifications',
    permission: 'notifications.view',
    ready: true,
    icon: 'notifications',
    section: 'admin',
  },
  {
    href: '/system-health',
    labelKey: 'nav.system_health',
    permission: 'settings.view',
    ready: true,
    icon: 'health',
    section: 'admin',
  },
  {
    href: '/users',
    labelKey: 'nav.users',
    permission: IAM_ACCESS.usersRead,
    ready: true,
    icon: 'users',
    section: 'admin',
  },
  {
    href: '/roles',
    labelKey: 'nav.roles',
    permission: IAM_ACCESS.rolesRead,
    ready: true,
    icon: 'users',
    section: 'admin',
  },
  {
    href: '/audit',
    labelKey: 'nav.audit',
    permission: 'audit.view',
    ready: true,
    icon: 'reports',
    section: 'admin',
  },
  {
    href: '/settings',
    labelKey: 'nav.settings',
    permission: 'settings.view',
    ready: true,
    icon: 'settings',
    section: 'admin',
  },
  {
    href: '/settings/branch',
    labelKey: 'nav.branch_settings',
    permission: 'settings.view',
    ready: true,
    icon: 'settings',
    section: 'admin',
  },
  {
    href: '/tills',
    labelKey: 'nav.tills',
    permission: 'settings.view',
    ready: true,
    icon: 'devices',
    section: 'admin',
  },
  {
    href: '/devices',
    labelKey: 'nav.devices',
    permission: 'settings.edit',
    ready: true,
    icon: 'devices',
    section: 'admin',
  },
  {
    href: '/about',
    labelKey: 'nav.about',
    permission: 'sales.view',
    ready: true,
    icon: 'about',
    section: 'admin',
  },
  {
    href: '/setup',
    labelKey: 'nav.setup',
    permission: 'settings.edit',
    ready: true,
    icon: 'settings',
    section: 'admin',
  },
  {
    href: '/design',
    labelKey: 'design.title',
    permission: 'settings.view',
    ready: true,
    icon: 'palette',
    section: 'admin',
    internalOnly: true,
  },
];

export const NAV_GROUPS = [
  { id: 'home', labelKey: '' },
  { id: 'operations', labelKey: 'nav.group.operations' },
  { id: 'catalog', labelKey: 'nav.group.catalog_purchases' },
  { id: 'sales', labelKey: 'nav.group.customers_sales' },
  { id: 'finance', labelKey: 'nav.group.finance_compliance' },
  { id: 'admin', labelKey: 'nav.group.admin' },
] as const;

export function canAccess(item: NavItem, hasPermission: (permission: string) => boolean): boolean {
  return typeof item.permission === 'string'
    ? hasPermission(item.permission)
    : item.permission.some(hasPermission);
}

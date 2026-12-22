/**
 * PharmaOS RBAC — THE single source of truth for the permission matrix
 * (CLAUDE.md v1.1: "مصفوفة الصلاحيات تُعرَّف في الكود").
 *
 * - roles/permissions tables in the DB are SEEDED from this file on every
 *   migration run (packages/db/scripts/generate-rbac-seed.ts).
 * - Manual edits to built-in role permissions in the DB are overwritten —
 *   code always wins.
 * - Custom roles are created in the DB ON TOP of the permission codes defined
 *   here (is_system = FALSE; the seeder never touches them).
 *
 * Note: implemented with erasable-only TypeScript syntax (const objects, not
 * TS enums) so the seeder runs directly under Node type-stripping with zero
 * build step. Codes and members match CLAUDE.md exactly.
 */

export const SystemRole = {
  SUPER_ADMIN: 'super_admin', // مالك النظام — كل الصلاحيات
  BRANCH_MANAGER: 'branch_manager', // مدير الفرع
  PHARMACIST: 'pharmacist', // صيدلاني
  CASHIER: 'cashier', // كاشير
  DATA_ENTRY: 'data_entry', // مدخل بيانات
  VIEWER: 'viewer', // مشاهدة فقط
} as const;

export type SystemRoleCode = (typeof SystemRole)[keyof typeof SystemRole];

/** Arabic display names for the built-in roles (from CLAUDE.md). */
export const SYSTEM_ROLE_NAMES_AR: Record<SystemRoleCode, string> = {
  super_admin: 'مالك النظام',
  branch_manager: 'مدير الفرع',
  pharmacist: 'صيدلاني',
  cashier: 'كاشير',
  data_entry: 'مدخل بيانات',
  viewer: 'مشاهدة فقط',
};

export const ALL_ROLES: readonly SystemRoleCode[] = [
  SystemRole.SUPER_ADMIN,
  SystemRole.BRANCH_MANAGER,
  SystemRole.PHARMACIST,
  SystemRole.CASHIER,
  SystemRole.DATA_ENTRY,
  SystemRole.VIEWER,
];

/**
 * The one permission that means "may see margin, cost and other money data"
 * (decision D15ب). Declared once here so no client and no screen retypes the
 * string: web/desktop call `canSeeFinancial`, the API imports the same code in
 * services/financial_redaction.py, and the seed is generated from this file.
 */
export const FINANCIAL_PERMISSION = 'reports.financial';

/** The detailed permission matrix — transcribed exactly from CLAUDE.md. */
export const PERMISSIONS: Record<string, readonly SystemRoleCode[]> = {
  // =================== المخزون ===================
  'inventory.view': ALL_ROLES,
  'inventory.add': ['super_admin', 'branch_manager', 'pharmacist', 'data_entry'],
  'inventory.edit': ['super_admin', 'branch_manager', 'pharmacist'],
  'inventory.delete': ['super_admin', 'branch_manager'],
  'inventory.adjust': ['super_admin', 'branch_manager', 'pharmacist'],
  'inventory.purchase': ['super_admin', 'branch_manager'],
  // الجرد: العد (بدون اعتماد) — الكاشير يعد الأصناف العادية فقط؛ أسطر
  // المخدرات يرفضها الخدم على الكاشير (فحص الدور داخل الخدمة).
  'inventory.count': ['super_admin', 'branch_manager', 'pharmacist', 'cashier'],
  // اعتماد جلسة الجرد: مدير فقط — فروقات الجرد تتحرك بها الكمية فعليًا.
  'inventory.stocktake_approve': ['super_admin', 'branch_manager'],

  // =================== الكاتلوج — استيراد/تصدير (مالك النظام فقط) ===================
  // Bulk catalog import/export with batch quantities: an occasional, sensitive
  // admin action (writes medications + batches + stock movements in bulk).
  'catalog.import': ['super_admin'],
  'catalog.export': ['super_admin'],
  // Approving a catalog batch releases imported facts into the live catalog.
  // It is separate from catalog.import on purpose: staging and approving are
  // different acts, and the batch records who did each one.
  'catalog.approve': ['super_admin'],

  // =================== المبيعات ===================
  'sales.view': ALL_ROLES,
  'sales.create': ['super_admin', 'branch_manager', 'pharmacist', 'cashier'],
  'sales.cancel': ['super_admin', 'branch_manager'],
  'sales.discount': ['super_admin', 'branch_manager', 'pharmacist'],
  'sales.return': ['super_admin', 'branch_manager', 'pharmacist'],
  'sales.override_price': ['super_admin', 'branch_manager'],
  'ddi.acknowledge': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== العملاء ===================
  'customers.view': ALL_ROLES,
  'customers.create': ['super_admin', 'branch_manager', 'pharmacist', 'cashier'],
  'customers.edit': ['super_admin', 'branch_manager', 'pharmacist'],
  'customers.delete': ['super_admin'],
  // عرض بيانات الهوية والتأمين (الرقم القومي / رقم التأمين) — منفصلة عن
  // customers.view لتقليل كشف PII (F-SEC-001).
  'customers.pii.view': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== الآجل والمدينون (WAVE 2 / D-03) ===================
  'receivables.view': ['super_admin', 'branch_manager', 'pharmacist', 'cashier'],
  'receivables.collect': ['super_admin', 'branch_manager', 'cashier'],
  'receivables.set_limit': ['super_admin', 'branch_manager'],

  // =================== التقارير ===================
  'reports.sales': ['super_admin', 'branch_manager'],
  'reports.inventory': ['super_admin', 'branch_manager', 'pharmacist'],
  [FINANCIAL_PERMISSION]: ['super_admin', 'branch_manager'],
  'reports.audit': ['super_admin'],
  'reports.export': ['super_admin', 'branch_manager'],

  // =================== التنبيهات (P3-M6 — append-only per CLAUDE.md) ===================
  // View = the operational audience of the inventory/compliance alert families
  // (mirrors the reports.inventory tier). Manage (acknowledge/resolve) is the
  // same operational set — acknowledging an expiry alert is day-to-day work.
  'alerts.view': ['super_admin', 'branch_manager', 'pharmacist'],
  'alerts.manage': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== الإشعارات (P3-M7 — append-only per CLAUDE.md) ===================
  // Same operational audience as alerts.* (cash-discrepancy and compliance
  // notifications are manager/pharmacist material — cashiers are deliberately
  // outside this tier).
  'notifications.view': ['super_admin', 'branch_manager', 'pharmacist'],
  // =================== الموبايل (R1) ===================
  // بوابة الموبايل: صلاحية دخول مستقلة لأن inventory.view ممنوحة لكل الأدوار
  // (ومنها cashier/data_entry) — إخفاء الشاشة في التطبيق ليس حماية.
  'mobile.access': ['super_admin', 'branch_manager', 'pharmacist'],
  'notifications.manage': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== الإعدادات ===================
  'settings.view': ['super_admin', 'branch_manager'],
  'settings.edit': ['super_admin'],
  'settings.users': ['super_admin'],
  'settings.backup': ['super_admin'],
  // IAM administration is split into explicit capabilities. `settings.users`
  // remains accepted during the compatibility migration.
  'users.view': ['super_admin'],
  'users.manage': ['super_admin'],
  'roles.view': ['super_admin'],
  'roles.manage': ['super_admin'],
  'permissions.view': ['super_admin'],
  'permissions.manage': ['super_admin'],
  'audit.view': ['super_admin'],
  'security.manage': ['super_admin'],

  // =================== الكاشير ===================
  'cashier.open_session': ['super_admin', 'branch_manager', 'cashier'],
  'cashier.close_session': ['super_admin', 'branch_manager'],
  'cashier.view_cash': ['super_admin', 'branch_manager'],
  // WAVE 2 / B-16: pay cash into / out of the drawer (always audited, reason required).
  'cashier.cash_movement': ['super_admin', 'branch_manager', 'cashier'],

  // =================== المشتريات ===================
  'purchases.view': ['super_admin', 'branch_manager', 'pharmacist'],
  'purchases.create': ['super_admin', 'branch_manager'],
  'purchases.approve': ['super_admin', 'branch_manager'],
  'purchases.receive': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== المالية ===================
  'finance.expenses': ['super_admin', 'branch_manager'],
  'finance.reports': ['super_admin'],

  // =================== الامتثال (v1.1) ===================
  'compliance.ereceipt': ['super_admin', 'branch_manager'],
  'compliance.tt_report': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== الوصفات الطبية (v1.1) ===================
  'prescriptions.view': ['super_admin', 'branch_manager', 'pharmacist'],
  'prescriptions.create': ['super_admin', 'branch_manager', 'pharmacist'],
  'prescriptions.edit': ['super_admin', 'branch_manager', 'pharmacist'],

  // =================== سجل المواد الخاضعة للرقابة (v1.1) ===================
  // Written automatically by the sale flow — no manual create/edit permission.
  'controlled_substances.view': ['super_admin', 'branch_manager', 'pharmacist'],
};

/** Frontend guard helper — UX only; backend checks are authoritative. */
export function hasPermission(roleCode: string | null | undefined, permission: string): boolean {
  if (!roleCode) return false;
  const allowed = PERMISSIONS[permission];
  return allowed !== undefined && (allowed as readonly string[]).includes(roleCode);
}

/**
 * May this role see margin, cost and other money numbers? The single client-side
 * entry point for that rule (UX only — the API redacts authoritatively in
 * services/financial_redaction.py).
 */
export function canSeeFinancial(roleCode: string | null | undefined): boolean {
  return hasPermission(roleCode, FINANCIAL_PERMISSION);
}

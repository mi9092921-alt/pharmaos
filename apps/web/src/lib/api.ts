/**
 * Typed API client — unified ApiResponse envelope (packages/shared).
 * Cookies are first-party via the Next.js rewrite proxy to 127.0.0.1.
 * Mutating requests carry the CSRF header (double-submit pattern).
 */

import type { ApiResponse } from '@pharmaos/shared';

import { getLocale } from './format';

export class ApiRequestError extends Error {
  constructor(
    public readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

function readCsrfCookie(): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie.match(/(?:^|;\s*)pharmaos_csrf=([^;]+)/);
  return match?.[1] ?? null;
}

let refreshPromise: Promise<boolean> | null = null;

async function tryRefreshToken(): Promise<boolean> {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    try {
      const res = await fetch('/api/v1/auth/refresh', {
        method: 'POST',
        credentials: 'include',
      });
      if (!res.ok) return false;
      const data = (await res.json()) as ApiResponse<unknown>;
      return !!data?.success;
    } catch {
      return false;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

export async function apiFetch<T>(path: string, init?: RequestInit, isRetry = false): Promise<T> {
  const method = init?.method ?? 'GET';
  const headers = new Headers(init?.headers);
  // Server-side fallback messages follow the request language (wave هـ).
  headers.set('Accept-Language', getLocale());
  // FormData sets its own multipart boundary — never override it (catalog import).
  if (
    !headers.has('Content-Type') &&
    init?.body &&
    !(typeof FormData !== 'undefined' && init.body instanceof FormData)
  ) {
    headers.set('Content-Type', 'application/json');
  }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = readCsrfCookie();
    if (csrf) headers.set('X-CSRF-Token', csrf);
  }

  let response: Response;
  try {
    response = await fetch(path, { ...init, headers, credentials: 'include' });
  } catch {
    // The local API is unreachable (device service down, proxy not ready).
    // Surface it as a stable code so the shell renders an actionable error
    // screen with a retry button instead of hanging on the spinner forever.
    throw new ApiRequestError('E-SYS-001', 'Local service unreachable.');
  }
  let body: ApiResponse<T> | null = null;
  try {
    body = (await response.json()) as ApiResponse<T>;
  } catch {
    body = null;
  }
  const isAuthError = response.status === 401 || body?.error?.code === 'E-AUTH-001';
  if (
    !isRetry &&
    isAuthError &&
    !path.startsWith('/api/v1/auth/login') &&
    !path.startsWith('/api/v1/auth/refresh')
  ) {
    const ok = await tryRefreshToken();
    if (ok) {
      return apiFetch<T>(path, init, true);
    }
    if (typeof window !== 'undefined' && !window.location.pathname.startsWith('/login')) {
      window.location.href = '/login';
    }
  }

  if (!body || !body.success || body.data === undefined) {
    throw new ApiRequestError(body?.error?.code ?? 'E-SYS-001', body?.error?.message ?? '');
  }
  return body.data;
}

export interface SessionUser {
  id: string;
  username: string;
  full_name: string;
  role: string | null;
  permissions: string[];
  account_status?: 'pending' | 'active' | 'suspended' | 'deactivated';
  password_change_required?: boolean;
}

export function login(username: string, password: string) {
  return apiFetch<{ user: SessionUser; csrf_token: string }>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  });
}

export function fetchMe() {
  return apiFetch<{ user: SessionUser }>('/api/v1/auth/me');
}

export interface SetupStatus {
  users: number;
  branches: number;
  setup_complete: boolean;
  last_completed_step: string;
  backup_key_exported: boolean;
}

export function getSetupStatus() {
  return apiFetch<SetupStatus>('/api/v1/system/setup-status');
}

export function logout() {
  return apiFetch<{ logged_out: boolean }>('/api/v1/auth/logout', { method: 'POST' });
}

export function changePassword(currentPassword: string, newPassword: string) {
  return apiFetch<{ changed: boolean; csrf_token: string }>('/api/v1/auth/change-password', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
}

// ---- Device license (P4-M2 gate; M3 activation UI pending) ----

export interface LicenseStatus {
  status: string;
  hwid: string | null;
  valid_until: string | null;
  days_left: number | null;
  needs_activation: boolean;
  /** Non-sensitive local recovery hint; absent on older API builds. */
  diagnostic?: string | null;
}

/** Allowlisted endpoint (no session needed) — feeds the activation screen. */
export function getLicenseStatus() {
  return apiFetch<LicenseStatus>('/api/v1/license/status');
}

/**
 * Activate (or renew) with a raw .license container — the endpoint reads the
 * raw request body, so the file goes as octet-stream, NOT multipart/JSON.
 * Allowlisted pre-session (fresh devices activate before any login).
 */
export function activateLicense(file: Blob) {
  return apiFetch<LicenseStatus>('/api/v1/license/activate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: file,
  });
}

// ---- User & role management (P1-M3; super_admin only) ----

export interface ManagedUser {
  id: string;
  username: string;
  full_name: string;
  role: string | null;
  phone: string | null;
  is_active: boolean;
  account_status: 'pending' | 'active' | 'suspended' | 'deactivated';
  password_change_required: boolean;
  last_login_at: string | null;
  status_reason: string | null;
  created_at: string;
}

export interface CreateUserInput {
  username: string;
  full_name: string;
  password: string;
  role_code: string;
  phone?: string | null;
}

export function listUsers() {
  return apiFetch<ManagedUser[]>('/api/v1/users?limit=100');
}

export function createUser(input: CreateUserInput) {
  return apiFetch<ManagedUser>('/api/v1/users', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function changeUserRole(id: string, roleCode: string) {
  return apiFetch<ManagedUser>(`/api/v1/users/${id}/role`, {
    method: 'POST',
    body: JSON.stringify({ role_code: roleCode }),
  });
}

export function setUserActive(id: string, active: boolean) {
  return apiFetch<ManagedUser>(`/api/v1/users/${id}/active`, {
    method: 'POST',
    body: JSON.stringify({ active }),
  });
}

export function setUserStatus(
  id: string,
  status: 'pending' | 'active' | 'suspended' | 'deactivated',
  reason: string,
) {
  return apiFetch<ManagedUser>(`/api/v1/users/${id}/status`, {
    method: 'POST',
    body: JSON.stringify({ status, reason }),
  });
}

export function revokeUserSessions(id: string, reason: string) {
  return apiFetch<{ revoked: boolean }>(`/api/v1/users/${id}/sessions/revoke`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

export function updateUserProfile(
  id: string,
  values: { full_name?: string; phone?: string | null; set_phone?: boolean },
) {
  return apiFetch<ManagedUser>(`/api/v1/users/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(values),
  });
}

export function resetUserPassword(id: string, newPassword: string) {
  return apiFetch<{ reset: boolean }>(`/api/v1/users/${id}/reset-password`, {
    method: 'POST',
    body: JSON.stringify({ new_password: newPassword }),
  });
}

export function deleteUser(id: string) {
  return apiFetch<{ deleted: boolean }>(`/api/v1/users/${id}`, {
    method: 'DELETE',
  });
}

export interface PermissionCatalogEntry {
  code: string;
  module: string | null;
  resource: string | null;
  action: string | null;
  name_ar: string | null;
  name_en: string | null;
  description: string | null;
  risk_level: string;
  delegable: boolean;
  requires_step_up: boolean;
  scope: string;
  status: string;
}

export interface EffectivePermission {
  code: string;
  granted: boolean;
  source: 'role' | 'user_allow' | 'user_deny' | 'none';
  role_granted: boolean;
  effect: 'allow' | 'deny' | null;
  expires_at: string | null;
  risk_level: string;
  requires_step_up: boolean;
  scope: string;
}

export interface UserAccess {
  user_id: string;
  version: number;
  permissions: EffectivePermission[];
}

export function listPermissionCatalog() {
  return apiFetch<PermissionCatalogEntry[]>('/api/v1/permissions');
}

export function getUserAccess(id: string) {
  return apiFetch<UserAccess>(`/api/v1/users/${id}/access`);
}

export function updateUserPermissionOverrides(
  id: string,
  input: {
    expected_version: number;
    reason: string;
    changes: Array<{
      code: string;
      effect: 'allow' | 'deny' | 'inherit';
      expires_at?: string | null;
    }>;
  },
) {
  return apiFetch<UserAccess>(`/api/v1/users/${id}/permission-overrides`, {
    method: 'PUT',
    body: JSON.stringify(input),
  });
}

export interface ManagedRole {
  id: string;
  code: string;
  name_ar: string;
  description: string | null;
  is_system: boolean;
  user_count: number;
  permissions: string[];
}

export function listRoles() {
  return apiFetch<ManagedRole[]>('/api/v1/roles');
}

export function createRole(input: { code: string; name_ar: string; description?: string | null }) {
  return apiFetch<ManagedRole>('/api/v1/roles', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function updateRolePermissions(id: string, permissionCodes: string[]) {
  return apiFetch<{ id: string; code: string; permissions: string[] }>(
    `/api/v1/roles/${id}/permissions`,
    {
      method: 'PUT',
      body: JSON.stringify({ permission_codes: permissionCodes }),
    },
  );
}

export interface RoleChangePreview {
  role_id: string;
  added: string[];
  removed: string[];
  affected_users: number;
}

export function previewRolePermissions(id: string, permissionCodes: string[]) {
  return apiFetch<RoleChangePreview>(`/api/v1/roles/${id}/permissions/preview`, {
    method: 'POST',
    body: JSON.stringify({ permission_codes: permissionCodes }),
  });
}

export function cloneRole(input: {
  source_role_id: string;
  code: string;
  name_ar: string;
  description?: string | null;
}) {
  return apiFetch<ManagedRole>('/api/v1/roles/clone', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function deleteRole(id: string) {
  return apiFetch<{ deleted: boolean }>(`/api/v1/roles/${id}`, { method: 'DELETE' });
}

export interface RoleComparison {
  roles: Array<{ id: string; code: string; name_ar: string }>;
  permissions: Array<{ code: string; grants: Record<string, boolean> }>;
}

export function compareRoles(ids: string[]) {
  const query = ids.map((id) => `role_ids=${encodeURIComponent(id)}`).join('&');
  return apiFetch<RoleComparison>(`/api/v1/roles/compare?${query}`);
}

export interface AccessAuditEvent {
  id: string;
  action: string;
  actor_user_id: string | null;
  actor_username: string | null;
  entity_type: string | null;
  entity_id: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

export function listAccessAuditEvents(limit = 100) {
  return apiFetch<AccessAuditEvent[]>(`/api/v1/audit/access-events?limit=${limit}`);
}

// ---- Branch & settings (P1-M4) ----

export interface BranchInfo {
  id: string;
  name: string;
  country_code: string;
  currency_code: string;
  is_active: boolean;
}

export interface BranchSettings {
  id: string;
  branch_id: string;
  pharmacy_name: string;
  pharmacy_logo: string | null;
  license_number: string | null;
  address: string | null;
  phone: string | null;
  tax_registration_no: string | null;
  return_policy: string | null;
  thank_you_message: string | null;
  paper_size: '80mm' | 'A4' | 'A5';
  show_pharmacist_signature: boolean;
  show_qr_code: boolean;
  max_discount_percent: string;
}

export function listBranches() {
  return apiFetch<BranchInfo[]>('/api/v1/branches');
}

export function createBranch(name: string) {
  return apiFetch<BranchInfo>('/api/v1/branches', {
    method: 'POST',
    body: JSON.stringify({ name }),
  });
}

export function getSettings(branchId: string) {
  return apiFetch<BranchSettings | null>(`/api/v1/branches/${branchId}/settings`);
}

export function putSettings(branchId: string, values: Record<string, unknown>) {
  return apiFetch<BranchSettings>(`/api/v1/branches/${branchId}/settings`, {
    method: 'PUT',
    body: JSON.stringify(values),
  });
}

// ---- Owner backup controls ----

export interface ManualBackupResult {
  file_name: string;
  size_bytes: number;
  sha256: string;
  secondary_file_name: string | null;
  cloud_uploaded: boolean;
  pruned_count: number;
}

export function createManualBackup() {
  return apiFetch<ManualBackupResult>('/api/v1/system/backup/create', {
    method: 'POST',
  });
}

export function restoreBackup(file: File, password: string, confirmation: string) {
  const form = new FormData();
  form.set('file', file);
  form.set('password', password);
  form.set('confirmation', confirmation);
  return apiFetch<{ file_name: string; report: Record<string, unknown> }>(
    '/api/v1/system/backup/restore',
    { method: 'POST', body: form },
  );
}

export function exportBackupKey(password: string) {
  return apiFetch<{ backup_key: string }>('/api/v1/system/backup/export-key', {
    method: 'POST',
    body: JSON.stringify({ password }),
  });
}

export function updateBranch(branchId: string, values: Record<string, unknown>) {
  return apiFetch<BranchInfo>(`/api/v1/branches/${branchId}`, {
    method: 'PATCH',
    body: JSON.stringify(values),
  });
}

// ---- Tax profile (P2-M6) ----

export interface TaxProfile {
  id: string;
  name: string;
  vat_rate: string;
  medicine_vat_rate: string | null;
  einvoice_system: string | null;
}

export function getTaxProfile(branchId: string) {
  return apiFetch<TaxProfile | null>(`/api/v1/branches/${branchId}/tax-profile`);
}

export function updateTaxProfile(
  profileId: string,
  values: {
    name: string;
    vat_rate: string;
    medicine_vat_rate: string | null;
    einvoice_system: string | null;
  },
) {
  return apiFetch<TaxProfile>(`/api/v1/tax-profiles/${profileId}`, {
    method: 'PATCH',
    body: JSON.stringify(values),
  });
}

// ---- Catalog editor: packaging levels & barcodes (P1-M7 UI; API since M5) ----

export interface Unit {
  id: string;
  name_ar: string;
  name_en: string | null;
}

export interface PackagingLevel {
  id: string;
  level: number;
  unit_id: string;
  name_ar: string;
  qty_in_parent: string | null;
  is_sellable: boolean;
  selling_price: string;
  is_default_sale: boolean;
  price_source: string;
}

export interface Barcode {
  id: string;
  barcode: string;
  barcode_type: string;
  packaging_id: string | null;
  is_primary: boolean;
}

export interface MedicationIngredientItem {
  ingredient_id: string;
  name: string;
  mapping_status: string;
  mapping_source: string;
}

export interface DdiIngredientOption {
  ingredient_id: string;
  name: string;
}

export interface MedicationDetail {
  id: string;
  trade_name: string;
  trade_name_ar: string | null;
  scientific_name: string | null;
  manufacturer: string | null;
  drug_class: string | null;
  route: string | null;
  requires_prescription: boolean;
  controlled_substance: boolean;
  storage_conditions: string | null;
  eda_registration_no: string | null;
  gtin: string | null;
  is_active: boolean;
  packaging: PackagingLevel[];
  barcodes: Barcode[];
  ingredients?: MedicationIngredientItem[];
}

/** One packaging level as submitted by the editor (server validates the set). */
export interface PackagingLevelInput {
  level: number;
  unit_id: string;
  name_ar: string;
  qty_in_parent: string | null;
  selling_price: string;
  is_sellable: boolean;
  is_default_sale: boolean;
}

export function listUnits() {
  return apiFetch<Unit[]>('/api/v1/catalog/units');
}

export function getMedication(id: string) {
  return apiFetch<MedicationDetail>(`/api/v1/medications/${id}`);
}

export function updateMedication(id: string, values: Record<string, unknown>) {
  return apiFetch<MedicationDetail>(`/api/v1/medications/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(values),
  });
}

export function deleteMedication(id: string) {
  return apiFetch<{ deleted: boolean }>(`/api/v1/medications/${id}`, { method: 'DELETE' });
}

export function putPackaging(id: string, levels: PackagingLevelInput[], priceSource = 'manual') {
  return apiFetch<PackagingLevel[]>(`/api/v1/medications/${id}/packaging`, {
    method: 'PUT',
    body: JSON.stringify({ levels, price_source: priceSource }),
  });
}

export function searchDdiIngredients(search: string, limit = 20) {
  const params = new URLSearchParams({ search, limit: String(limit) });
  return apiFetch<DdiIngredientOption[]>(`/api/v1/catalog/ddi-ingredients?${params.toString()}`);
}

export function putMedicationIngredients(id: string, ingredientIds: string[]) {
  return apiFetch<MedicationIngredientItem[]>(`/api/v1/medications/${id}/ingredients`, {
    method: 'PUT',
    body: JSON.stringify({ ingredient_ids: ingredientIds }),
  });
}

export function addBarcode(
  id: string,
  input: {
    barcode: string;
    barcode_type?: string;
    packaging_id?: string | null;
    is_primary?: boolean;
  },
) {
  return apiFetch<Barcode>(`/api/v1/medications/${id}/barcodes`, {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function deleteBarcode(id: string, barcodeId: string) {
  return apiFetch<{ deleted: boolean }>(`/api/v1/medications/${id}/barcodes/${barcodeId}`, {
    method: 'DELETE',
  });
}

// ---- Inventory: stock on hand, batches, receiving, adjustments (P1-M7) ----

export interface InventoryBranch {
  id: string;
  name: string;
  currency_code: string;
}

export interface InventoryRow {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  cached_quantity: string;
  min_stock_level: string | null;
  max_stock_level: string | null;
  reorder_point: string | null;
  shelf_location: string | null;
  low_stock: boolean;
  selling_price: string | null;
}

export interface Batch {
  id: string;
  branch_id: string;
  medication_id: string;
  trade_name?: string;
  trade_name_ar?: string | null;
  batch_number: string;
  expiry_date: string;
  quantity: string;
  purchase_price: string;
  supplier_id: string | null;
  status: string;
  received_at: string;
}

export interface Supplier {
  id: string;
  name: string;
}

export interface Gs1Parse {
  gtin: string | null;
  expiry_date: string | null;
  batch_number: string | null;
  serial_number: string | null;
  medication: {
    id: string;
    trade_name: string;
    trade_name_ar: string | null;
    gtin: string | null;
  } | null;
}

export interface ReceiveInput {
  branch_id: string;
  medication_id: string;
  batch_number: string;
  expiry_date: string;
  quantity: string;
  purchase_price: string;
  selling_price?: string | null;
  supplier_id?: string | null;
  // Optional packaging level: quantity/purchase_price are at that level
  // (e.g. boxes) and the server converts them to the smallest unit.
  packaging_id?: string | null;
  // P2-M3 (review C2): 2D pack-serial capture on receive (EDA track & trace).
  gtin?: string | null;
  serials?: string[];
  // Shelf slot for first receipt (M2/M4): set only when the slot is NULL.
  shelf_location?: string | null;
}

export function listInventoryBranches() {
  return apiFetch<InventoryBranch[]>('/api/v1/inventory/branches');
}

export function listInventory(
  branchId: string,
  opts: { search?: string; lowStock?: boolean; shelf?: string; zone?: string; sort?: string } = {},
) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.search) params.set('search', opts.search);
  if (opts.lowStock) params.set('low_stock', 'true');
  if (opts.shelf) params.set('shelf', opts.shelf);
  if (opts.zone) params.set('zone', opts.zone);
  if (opts.sort) params.set('sort', opts.sort);
  return apiFetch<InventoryRow[]>(`/api/v1/inventory?${params.toString()}`);
}

export function listBatches(
  branchId: string,
  opts: { medicationId?: string; status?: string } = {},
) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.medicationId) params.set('medication_id', opts.medicationId);
  if (opts.status) params.set('status', opts.status);
  return apiFetch<Batch[]>(`/api/v1/inventory/batches?${params.toString()}`);
}

export function parseGs1(code: string) {
  return apiFetch<Gs1Parse>(`/api/v1/catalog/parse-gs1?code=${encodeURIComponent(code)}`);
}

export function receiveStock(input: ReceiveInput) {
  return apiFetch<Batch>('/api/v1/inventory/receive', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function adjustBatch(batchId: string, quantityDelta: string, reason: string) {
  return apiFetch<Batch>(`/api/v1/inventory/batches/${batchId}/adjust`, {
    method: 'POST',
    body: JSON.stringify({ quantity_delta: quantityDelta, reason }),
  });
}

export function updateBatchPurchasePrice(
  batchId: string,
  input: { purchase_price: string; packaging_id?: string | null; reason: string },
) {
  return apiFetch<Batch>(`/api/v1/inventory/batches/${batchId}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  });
}

export function setBatchStatus(batchId: string, status: string, reason = '') {
  return apiFetch<Batch>(`/api/v1/inventory/batches/${batchId}/status`, {
    method: 'POST',
    body: JSON.stringify({ status, reason }),
  });
}

export function listSuppliers() {
  return apiFetch<Supplier[]>('/api/v1/inventory/suppliers');
}

export function createSupplier(name: string) {
  return apiFetch<Supplier>('/api/v1/inventory/suppliers', {
    method: 'POST',
    body: JSON.stringify({ name }),
  });
}

export interface DriftReport {
  drift: Array<{ medication_id: string; cached: string; truth: string }>;
  ok: boolean;
}

export function checkDrift(branchId: string) {
  return apiFetch<DriftReport>(`/api/v1/inventory/drift?branch_id=${branchId}`);
}

export function rebuildCache(branchId: string) {
  return apiFetch<{ rows: number }>('/api/v1/inventory/rebuild', {
    method: 'POST',
    body: JSON.stringify({ branch_id: branchId }),
  });
}

export interface StockSettingsInput {
  branch_id: string;
  medication_id: string;
  reorder_point?: string | null;
  min_stock_level?: string | null;
  max_stock_level?: string | null;
  shelf_location?: string | null;
}

export interface StockSettingsOut {
  branch_id: string;
  medication_id: string;
  cached_quantity: string;
  reorder_point: string | null;
  min_stock_level: string | null;
  max_stock_level: string | null;
  shelf_location: string | null;
}

export function updateStockSettings(input: StockSettingsInput) {
  return apiFetch<StockSettingsOut>('/api/v1/inventory/settings', {
    method: 'PATCH',
    body: JSON.stringify(input),
  });
}

// ---- Batch tracking (P2-M4): expiry alerts, batch report, expiry sweep ----

export type ExpiryBucketKey = 'expired' | 'within_30' | 'within_60' | 'within_90';
export type AlertSeverity = 'danger' | 'critical' | 'warning';

export interface ExpiryAlertBatch {
  batch_id: string;
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  batch_number: string;
  expiry_date: string;
  days_left: number;
  quantity: string;
  purchase_price: string;
  value: string;
}

export interface ExpiryBucket {
  severity: AlertSeverity;
  count: number;
  total_quantity: string;
  total_value: string;
  batches: ExpiryAlertBatch[];
}

export interface ExpiryAlerts {
  as_of: string;
  windows: { critical_days: number; mid_days: number; warning_days: number };
  buckets: Record<ExpiryBucketKey, ExpiryBucket>;
  totals: { count: number; total_quantity: string; total_value: string };
}

export function getExpiryAlerts(branchId: string) {
  return apiFetch<ExpiryAlerts>(`/api/v1/inventory/expiry-alerts?branch_id=${branchId}`);
}

export type BatchStatus = 'active' | 'quarantined' | 'expired' | 'recalled' | 'depleted';

export interface BatchStatusCount {
  count: number;
  total_quantity: string;
  total_value: string;
}

export interface BatchReport {
  branch_id: string;
  by_status: Record<BatchStatus, BatchStatusCount>;
  sellable_value: string;
  locked_value: string;
  totals: { batch_count: number; total_value: string };
}

export function getBatchReport(branchId: string) {
  return apiFetch<BatchReport>(`/api/v1/inventory/batch-report?branch_id=${branchId}`);
}

export function runExpirySweep() {
  return apiFetch<{ swept: number }>('/api/v1/inventory/expiry-sweep', { method: 'POST' });
}

export interface MedOption {
  id: string;
  trade_name: string;
  trade_name_ar: string | null;
}

/** Catalog search for the receiving picker (a batch can be received for any med). */
export function searchMedications(term: string) {
  return apiFetch<MedOption[]>(`/api/v1/medications?limit=10&search=${encodeURIComponent(term)}`);
}

// ---- POS (P1-M8): scan, unit switching, sale ----

export interface PosSearchItem {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  cached_quantity: string;
  available_quantity?: string;
  shelf_location: string | null;
}

export function searchPosMedications(branchId: string, term: string) {
  const params = new URLSearchParams({ branch_id: branchId, search: term });
  return apiFetch<PosSearchItem[]>(`/api/v1/pos/search?${params.toString()}`);
}

export function getPosStock(branchId: string, medicationIds: string[]) {
  const params = new URLSearchParams({ branch_id: branchId });
  for (const id of medicationIds) {
    params.append('medication_ids', id);
  }
  return apiFetch<Record<string, string>>(`/api/v1/pos/stock?${params.toString()}`);
}

export interface PosLevel {
  id: string;
  level: number;
  name_ar: string;
  selling_price: string;
  is_default_sale: boolean;
  smallest_unit_factor?: string | null;
}

export interface PosScan {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  packaging_id: string;
  packaging_name_ar: string;
  level: number;
  selling_price: string;
  requires_prescription: boolean;
  controlled_substance: boolean;
  /** Branch-scoped shelf slot (None when no branch given / never slotted). */
  shelf_location: string | null;
  /** Branch-scoped sellable stock in smallest unit (None when no branch given). */
  available_quantity?: string | null;
  levels: PosLevel[];
}

/** Exact barcode or full GS1 DataMatrix element string (Egyptian 2D codes).
 * branchId enriches the response with the branch-scoped shelf slot. */
export function posScan(code: string, branchId?: string) {
  const params = new URLSearchParams({ barcode: code });
  if (branchId) params.set('branch_id', branchId);
  return apiFetch<PosScan>(`/api/v1/pos/scan?${params.toString()}`);
}

export interface DdiInteractionAlert {
  interaction_id: string | null;
  ingredient_a: string;
  ingredient_b: string;
  ingredient_a_name?: string | null;
  ingredient_b_name?: string | null;
  severity: string | null;
  clinical_effect: string | null;
  mechanism: string | null;
  management: string | null;
  evidence_type: string | null;
  source_document_id: string | null;
  source_section: string | null;
  clinical_review_status?: string | null;
  runtime_action?: string | null;
  evidence_count?: number | null;
  source_document_ids?: string[];
  source_urls?: string[];
  evidence_excerpt?: string | null;
}

export interface DdiUnidentifiedItem {
  kind: 'dataset' | 'medication' | 'ingredient' | string;
  id: string;
  name?: string;
  reason: string;
}

export interface DdiCheckResult {
  check_completed: boolean;
  status:
    | 'dataset_unavailable'
    | 'check_failed_or_incomplete'
    | 'review_required'
    | 'interaction_warning'
    | 'completed_no_approved_interactions'
    | string;
  has_interactions: boolean;
  has_warnings: boolean;
  all_ingredients_identified: boolean;
  medication_ids: string[];
  mapped_medication_ids?: string[];
  ingredient_ids: string[];
  unidentified: DdiUnidentifiedItem[];
  identified_no_pairs_in_dataset: boolean;
  alerts: DdiInteractionAlert[];
  test_warnings: DdiInteractionAlert[];
  source_warnings: DdiInteractionAlert[];
  review_required: DdiInteractionAlert[];
  dataset_id: string | null;
  dataset_version: string | null;
  dataset_scope: 'basket_only' | string;
  check_hash: string | null;
}

export interface DdiOverrideReason {
  code: string;
  label_ar: string;
  label_en: string;
  applies_to: 'major' | 'contraindicated' | 'all' | string;
}

export interface DdiAckResponse {
  token: string;
  expires_at: string;
  review_id: string;
}

export interface DdiBasketItemInput {
  medication_id: string;
  packaging_id: string;
  quantity: string;
}

/** Offline DDI pre-check. Candidates are returned separately from clinical alerts. */
export function checkPosDrugInteractions(input: {
  branch_id?: string;
  basket_items?: DdiBasketItemInput[];
  medication_ids?: string[];
  ingredient_ids?: string[];
}) {
  return apiFetch<DdiCheckResult>('/api/v1/pos/ddi-check', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function listDdiOverrideReasons() {
  return apiFetch<{ reasons: DdiOverrideReason[] }>('/api/v1/pos/ddi-override-reasons');
}

export function acknowledgeDdiFast(input: {
  branch_id: string;
  fingerprint_kind: 'full_check' | 'basket_only';
  fingerprint: string;
  kind: 'alerts_ack' | 'check_skipped';
  highest_severity?: string | null;
  decisions: Array<Record<string, unknown>>;
  dataset_version?: string | null;
}) {
  return apiFetch<DdiAckResponse>('/api/v1/pos/ddi-ack', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function reverifyDdiAck(input: {
  branch_id: string;
  target_username?: string;
  password: string;
  fingerprint_kind: 'full_check' | 'basket_only';
  fingerprint: string;
  kind?: 'alerts_ack' | 'check_skipped';
  decisions: Array<Record<string, unknown>>;
  dataset_version?: string | null;
}) {
  return apiFetch<DdiAckResponse>('/api/v1/auth/re-verify', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export interface PosSaleLine {
  medication_id: string;
  packaging_id: string;
  quantity: string;
  /** P2-M8 — required when the scanned item is requires_prescription=true. */
  prescription_item_id?: string;
}

export interface PosSaleItem {
  medication_id: string;
  batch_id: string;
  quantity: string;
  qty_smallest: string;
  line_total: string;
}

export interface PosSaleResult {
  invoice_id: string;
  invoice_number: string;
  currency_code: string;
  subtotal: string;
  discount_amount: string;
  tax_amount: string;
  total: string;
  points_redeemed: number;
  payment_method: string;
  /** WAVE 2: the money-ledger tender lines (one per method; two for a split). */
  payments?: Array<{ method: 'cash' | 'card' | 'credit' | 'store_credit'; amount: string }>;
  tendered_amount: string | null;
  change_amount: string | null;
  cash_session_id: string | null;
  customer_id: string | null;
  points_earned: number | null;
  items: PosSaleItem[];
}

export function createPosSale(input: {
  branch_id: string;
  lines: PosSaleLine[];
  /** Single-method sale. Send either this or `payments`, never both. */
  payment_method?: 'cash' | 'card';
  /** WAVE 2 split tender: omit `amount` on at most one line = the rest of the total. */
  payments?: Array<{ method: 'cash' | 'card' | 'credit' | 'store_credit'; amount?: string }>;
  tendered?: string;
  customer_id?: string;
  redeem_points?: number;
  // P2-M3 (review C2): 2D pack serials scanned for tracked meds at dispense.
  serials?: string[];
  // DDI-M5: single-use acknowledgment token bound to check_hash.
  ddi_ack_token?: string;
  // WAVE 1 (R-04): replaying the same key with the same sale returns the original
  // invoice instead of creating a second one (see lib/sale-idempotency.ts).
  idempotency_key?: string;
  // WAVE 2 / D-05: manual % discount off the gross total. The SERVER decides whether
  // the caller may do it alone; otherwise it answers E-DSC-001 and a manager's
  // single-use token (requestDiscountApproval) goes in `discount_approval_token`.
  discount_percent?: string;
  discount_approval_token?: string;
}) {
  return apiFetch<PosSaleResult>('/api/v1/pos/sale', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export interface DiscountApproval {
  token: string;
  discount_percent: string;
  approved_by_name: string;
  expires_at: string;
}

/** A manager types their own credentials; the password is never stored or logged. */
export function requestDiscountApproval(input: {
  branch_id: string;
  discount_percent: string;
  approver_username: string;
  approver_password: string;
}) {
  return apiFetch<DiscountApproval>('/api/v1/pos/discount-approval', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

// ---- Customers + loyalty (P2-M5) ----

export interface CustomerSummary {
  id: string;
  name: string;
  phone: string | null;
  loyalty_points: number;
  is_active: boolean;
  has_national_id: boolean;
  has_insurance_number: boolean;
}

export interface CustomerDetail extends CustomerSummary {
  national_id: string | null;
  insurance_number: string | null;
  notes: string | null;
  created_at: string;
}

export interface NewCustomer {
  name: string;
  phone?: string | null;
  national_id?: string | null;
  insurance_number?: string | null;
  notes?: string | null;
}

export interface LoyaltyTxn {
  id: string;
  points_delta: number;
  txn_type: string;
  reference_type: string | null;
  reference_id: string | null;
  reason: string | null;
  created_at: string;
}

export interface CustomerHistoryRow {
  invoice_id: string;
  invoice_number: string;
  created_at: string;
  total: string;
  currency_code: string;
  status: string;
}

export function listCustomers(opts: { search?: string; activeOnly?: boolean } = {}) {
  const params = new URLSearchParams({ limit: '100' });
  if (opts.search) params.set('search', opts.search);
  if (opts.activeOnly) params.set('active_only', 'true');
  return apiFetch<CustomerSummary[]>(`/api/v1/customers?${params.toString()}`);
}

export function getCustomer(id: string) {
  return apiFetch<CustomerDetail>(`/api/v1/customers/${id}`);
}

export function createCustomer(body: NewCustomer) {
  return apiFetch<CustomerDetail>('/api/v1/customers', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function updateCustomer(id: string, patch: Partial<NewCustomer> & { is_active?: boolean }) {
  return apiFetch<CustomerDetail>(`/api/v1/customers/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export function deleteCustomer(id: string) {
  return apiFetch<{ deleted: boolean }>(`/api/v1/customers/${id}`, { method: 'DELETE' });
}

export function listLoyalty(id: string) {
  return apiFetch<{ balance: number; transactions: LoyaltyTxn[] }>(
    `/api/v1/customers/${id}/loyalty`,
  );
}

export function adjustLoyalty(id: string, pointsDelta: number, reason: string) {
  return apiFetch<CustomerDetail>(`/api/v1/customers/${id}/loyalty`, {
    method: 'POST',
    body: JSON.stringify({ points_delta: pointsDelta, reason }),
  });
}

export function customerHistory(id: string) {
  return apiFetch<CustomerHistoryRow[]>(`/api/v1/customers/${id}/history`);
}

// ---- Cash sessions (P1-M10) ----

export interface CashSessionInfo {
  id: string;
  branch_id: string;
  cashier_id: string;
  status: string;
  opening_float: string;
  opened_at: string;
  closed_at: string | null;
  expected_cash: string | null;
  counted_cash: string | null;
  discrepancy: string | null;
  closing_notes: string | null;
}

export interface CashSessionSummary {
  cash_count: number;
  cash_total: string;
  cash_refund_count: number;
  cash_refunded: string;
  card_count: number;
  card_total: string;
  card_refund_count: number;
  card_refunded: string;
  store_credit_refunded: string;
  /** WAVE 2 / D-03: debt collected this shift (already inside cash_total/card_total). */
  cash_collections: string;
  card_collections: string;
  cash_expense_count: number;
  cash_expenses: string;
  /** WAVE 2 / B-16: cash paid in to / out of the drawer outside a sale. */
  cash_in_count: number;
  cash_in_total: string;
  cash_out_count: number;
  cash_out_total: string;
  tendered_total: string;
  change_total: string;
  expected_cash: string;
}

export interface CashSessionRow {
  id: string;
  status: string;
  opening_float: string;
  opened_at: string;
  closed_at: string | null;
  expected_cash: string | null;
  counted_cash: string | null;
  discrepancy: string | null;
  closing_notes: string | null;
  cashier_username: string;
  cashier_full_name: string;
}

export interface DayZReport {
  date: string;
  sessions: CashSessionRow[];
  cash_in_session: { count: number; total: string };
  card_in_session: { count: number; total: string };
  cash_outside_sessions: { count: number; total: string };
  card_outside_sessions: { count: number; total: string };
  invoice_count: number;
  total_sales: string;
  refunds_cash: { count: number; total: string };
  refunds_card: { count: number; total: string };
  refunds_store_credit: { count: number; total: string };
  refunds_debt_relief: { count: number; total: string };
  credit_sales: { count: number; total: string };
  store_credit_sales: { count: number; total: string };
  collections_cash: { count: number; total: string };
  collections_card: { count: number; total: string };
  total_refunds: string;
  net_total_sales: string;
  expenses_cash: { count: number; total: string };
  expenses_card: { count: number; total: string };
  expenses_bank_transfer: { count: number; total: string };
  total_expenses: string;
  drawer_cash_in: { count: number; total: string };
  drawer_cash_out: { count: number; total: string };
}

export function openCashSession(branchId: string, openingFloat: string) {
  return apiFetch<CashSessionInfo>('/api/v1/cashier/sessions/open', {
    method: 'POST',
    body: JSON.stringify({ branch_id: branchId, opening_float: openingFloat }),
  });
}

export function getCurrentCashSession(branchId: string) {
  return apiFetch<{ session: CashSessionInfo | null; summary: CashSessionSummary | null }>(
    `/api/v1/cashier/sessions/current?branch_id=${branchId}`,
  );
}

export function closeCashSession(sessionId: string, countedCash: string, notes?: string) {
  return apiFetch<CashSessionInfo>(`/api/v1/cashier/sessions/${sessionId}/close`, {
    method: 'POST',
    body: JSON.stringify({ counted_cash: countedCash, notes: notes || null }),
  });
}

export interface CashMovementInfo {
  id: string;
  direction: 'in' | 'out';
  amount: string;
  reason_code: string;
  note: string | null;
  created_at: string;
}

/** WAVE 2 / B-16: pay cash into / out of the open drawer (reason required). */
export function recordCashMovement(
  sessionId: string,
  input: { direction: 'in' | 'out'; amount: string; reason_code: string; note?: string },
) {
  return apiFetch<{ movement: CashMovementInfo; summary: CashSessionSummary }>(
    `/api/v1/cashier/sessions/${sessionId}/movements`,
    { method: 'POST', body: JSON.stringify({ ...input, note: input.note || null }) },
  );
}

export function getZReport(branchId: string, day?: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  if (day) params.set('day', day);
  return apiFetch<DayZReport>(`/api/v1/cashier/z-report?${params.toString()}`);
}

// ---- Receipt printing (P1-M9) ----

export interface ReceiptLine {
  name: string;
  unit_name: string;
  quantity: string;
  unit_price: string;
  line_total: string;
}

export interface InvoiceReceipt {
  invoice_id: string;
  invoice_number: string;
  created_at: string;
  created_at_display: string;
  payment_method: string;
  payment_method_display: string;
  /** WAVE 2: tender lines from the money ledger (shown when the sale was split). */
  payments?: Array<{ method: string; display: string; amount: string }>;
  currency_code: string;
  currency_symbol: string;
  subtotal: string;
  discount: string;
  tax: string;
  total: string;
  tendered_amount: string | null;
  change_amount: string | null;
  branch_name: string;
  pharmacy_name: string;
  address: string | null;
  phone: string | null;
  license_number: string | null;
  tax_registration_no: string | null;
  thank_you_message: string;
  return_policy: string | null;
  paper_size: string;
  show_qr_code: boolean;
  show_pharmacist_signature: boolean;
  qr_content: string | null;
  thermal_ready: boolean;
  lines: ReceiptLine[];
}

/** Composed receipt (same source as the thermal print) — feeds browser printing. */
export function getInvoiceReceipt(invoiceId: string) {
  return apiFetch<InvoiceReceipt>(`/api/v1/pos/invoices/${invoiceId}/receipt`);
}

export function printInvoice(invoiceId: string, opts: { open_drawer?: boolean } = {}) {
  return apiFetch<{ printed: boolean; drawer: boolean; bytes: number }>(
    `/api/v1/pos/invoices/${invoiceId}/print`,
    { method: 'POST', body: JSON.stringify(opts) },
  );
}

// ---- Purchasing: supplier management (P2-M1) ----
// Full supplier master under the purchases module. Distinct from the minimal
// {id,name} listSuppliers/createSupplier above (/inventory/suppliers), which the
// receiving picker still uses.

export interface SupplierDetail {
  id: string;
  name: string;
  contact_name: string | null;
  phone: string | null;
  email: string | null;
  address: string | null;
  tax_registration_no: string | null;
  payment_terms: string | null;
  is_active: boolean;
  notes: string | null;
}

export interface NewSupplier {
  name: string;
  contact_name?: string | null;
  phone?: string | null;
  email?: string | null;
  address?: string | null;
  tax_registration_no?: string | null;
  payment_terms?: string | null;
  notes?: string | null;
}

export function listPurchaseSuppliers(opts: { search?: string; activeOnly?: boolean } = {}) {
  const params = new URLSearchParams({ limit: '100' });
  if (opts.search) params.set('search', opts.search);
  if (opts.activeOnly) params.set('active_only', 'true');
  return apiFetch<SupplierDetail[]>(`/api/v1/purchases/suppliers?${params.toString()}`);
}

export function createPurchaseSupplier(input: NewSupplier) {
  return apiFetch<SupplierDetail>('/api/v1/purchases/suppliers', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function updatePurchaseSupplier(id: string, values: Record<string, unknown>) {
  return apiFetch<SupplierDetail>(`/api/v1/purchases/suppliers/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(values),
  });
}

// ---- Purchasing: purchase orders (P2-M2) ----

export interface PurchaseItem {
  id: string;
  medication_id: string;
  packaging_id: string;
  /** Product name carried on the line by the order-detail response. */
  medication_name_ar: string | null;
  medication_name: string | null;
  packaging_name_ar: string | null;
  packaging_level: number | null;
  qty_ordered: string;
  qty_received: string;
  unit_cost: string;
  line_total: string;
}

export interface PurchaseOrder {
  id: string;
  branch_id: string;
  supplier_id: string;
  po_number: string;
  status: string;
  order_date: string;
  expected_date: string | null;
  currency_code: string;
  subtotal: string;
  tax_amount: string;
  total: string;
  notes: string | null;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
  items?: PurchaseItem[];
}

export interface NewPurchaseLine {
  medication_id: string;
  packaging_id: string;
  qty_ordered: string;
  unit_cost: string;
}

export interface NewReceiptLine {
  purchase_item_id: string;
  batch_number: string;
  expiry_date: string;
  quantity: string;
}

export function listPurchaseOrders(
  opts: { branch_id?: string; status?: string; supplier_id?: string } = {},
) {
  const params = new URLSearchParams({ limit: '100' });
  if (opts.branch_id) params.set('branch_id', opts.branch_id);
  if (opts.status) params.set('status', opts.status);
  if (opts.supplier_id) params.set('supplier_id', opts.supplier_id);
  return apiFetch<PurchaseOrder[]>(`/api/v1/purchases/orders?${params.toString()}`);
}

export function getPurchaseOrder(id: string) {
  return apiFetch<PurchaseOrder>(`/api/v1/purchases/orders/${id}`);
}

export function createPurchaseOrder(input: {
  branch_id: string;
  supplier_id: string;
  expected_date?: string | null;
  notes?: string | null;
  lines: NewPurchaseLine[];
}) {
  return apiFetch<PurchaseOrder>('/api/v1/purchases/orders', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function purchaseOrderAction(id: string, action: 'submit' | 'approve' | 'cancel') {
  return apiFetch<PurchaseOrder>(`/api/v1/purchases/orders/${id}/${action}`, { method: 'POST' });
}

export function receivePurchaseOrder(
  id: string,
  receipts: NewReceiptLine[],
  idempotencyKey: string,
) {
  return apiFetch<PurchaseOrder>(`/api/v1/purchases/orders/${id}/receive`, {
    method: 'POST',
    body: JSON.stringify({ receipts, idempotency_key: idempotencyKey }),
  });
}

// ---- Returns / credit notes (P2-M7) ----

export type RefundMethod = 'cash' | 'card' | 'store_credit';

export interface ReturnableLine {
  invoice_item_id: string;
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  packaging_name_ar: string;
  unit_price: string;
  tax_rate: string;
  sold_qty: string;
  returned_qty: string;
  returnable_qty: string;
}

export interface ReturnableInvoice {
  invoice_id: string;
  invoice_number: string;
  invoice_type: string;
  status: string;
  currency_code: string;
  /** Fraction of each line price actually paid after a loyalty discount (1 = none). */
  paid_ratio?: string;
  lines: ReturnableLine[];
}

export function lookupInvoiceForReturn(branchId: string, invoiceNumber: string) {
  const params = new URLSearchParams({ branch_id: branchId, invoice_number: invoiceNumber });
  return apiFetch<ReturnableInvoice>(`/api/v1/invoices/lookup?${params.toString()}`);
}

export interface NewReturnLine {
  invoice_item_id: string;
  quantity: string;
}

export interface ReturnItemOut {
  id: string;
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  packaging_name_ar: string;
  quantity: string;
  unit_price: string;
  line_total: string;
  tax_amount: string;
}

export interface ReturnSummary {
  id: string;
  return_number: string;
  original_invoice_id: string;
  original_invoice_number: string;
  currency_code: string;
  subtotal: string;
  tax_amount: string;
  total: string;
  refund_method: RefundMethod;
  reason: string | null;
  customer_id: string | null;
  created_at: string;
}

export interface ReturnDetail extends ReturnSummary {
  items: ReturnItemOut[];
}

export function createReturn(input: {
  original_invoice_id: string;
  lines: NewReturnLine[];
  reason?: string | null;
  refund_method: RefundMethod;
}) {
  return apiFetch<ReturnDetail>('/api/v1/returns', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function listReturns(branchId: string) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  return apiFetch<ReturnSummary[]>(`/api/v1/returns?${params.toString()}`);
}

export function getReturn(id: string) {
  return apiFetch<ReturnDetail>(`/api/v1/returns/${id}`);
}

// ---- Exchanges (WAVE 2 / B19) — "الاستبدال" ----
//
// One movement: the returned lines become a credit note, the replacement is sold,
// and the trade-in is applied to it — only the DIFFERENCE moves money. The trade-in
// itself is never sent from here: it is the credit note the server creates.

export interface NewExchangeLine {
  quantity: string;
  barcode?: string | null;
  medication_id?: string | null;
  packaging_id?: string | null;
  prescription_item_id?: string | null;
}

/** How the difference was settled. `none` = equal value, `exchange` = the
 * trade-in covered the replacement exactly, `mixed` = more than one tender. */
export type ExchangeSettlement = 'cash' | 'card' | 'store_credit' | 'mixed' | 'none' | 'exchange';

export interface ExchangeResult {
  exchange_id: string;
  original_invoice_id: string;
  original_invoice_number: string;
  return_id: string;
  return_number: string;
  return_total: string;
  new_invoice_id: string;
  new_invoice_number: string;
  new_total: string;
  exchange_credit: string;
  difference: string;
  settlement_method: ExchangeSettlement;
  currency_code: string;
  customer_id: string | null;
  cash_session_id: string | null;
}

/**
 * POST /exchanges. A payment line with `amount: null` takes whatever is left of
 * the replacement total on the SERVER (the client's price is only a screen
 * estimate), so the cashier never types the difference by hand.
 */
export function createExchange(input: {
  branch_id: string;
  original_invoice_id: string;
  return_lines: Array<{ invoice_item_id: string; quantity: string }>;
  new_lines: NewExchangeLine[];
  payments: Array<{ method: 'cash' | 'card' | 'store_credit' | 'credit'; amount: string | null }>;
  refund_method: RefundMethod;
  reason?: string | null;
}) {
  return apiFetch<ExchangeResult>('/api/v1/exchanges', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

// ---- Parked sales (WAVE 2 / B18) — "تعليق البيع" ----
//
// A parked cart books nothing: no stock, no money, no invoice. The cart is stored
// exactly as the POS built it, so resuming is "give me that cart back".

export type ParkedSaleStatus = 'parked' | 'resumed' | 'cancelled';

/** One stored POS line. The POS keeps its own richer line shape; only
 * `quantity` is authoritative to the server, the rest rides along for resume. */
export interface ParkedSaleCartLine {
  medicationId: string;
  packagingId: string;
  quantity: string;
  name?: string;
  shelfLocation?: string | null;
  levels?: Array<{
    id: string;
    level: number;
    name_ar: string;
    selling_price: string;
    is_default_sale: boolean;
    smallest_unit_factor?: string | null;
  }>;
  unitName?: string;
  unitPrice?: string;
  requiresPrescription?: boolean;
  controlled?: boolean;
  prescriptionItemId?: string | null;
  prescriptionRemainingHint?: string | null;
}

/** Display snapshot of the attached customer, kept inside the cart so the list
 * can name them without a second lookup; `customer_id` stays the real link. */
export interface ParkedSaleCustomer {
  id: string;
  name: string;
  phone: string | null;
}

export interface ParkedSaleCart {
  lines: ParkedSaleCartLine[];
  customer?: ParkedSaleCustomer | null;
}

export interface ParkedSale {
  id: string;
  branch_id: string;
  status: ParkedSaleStatus;
  label: string | null;
  customer_id: string | null;
  cart: ParkedSaleCart;
  line_count: number;
  expected_total: string | null;
  currency_code: string | null;
  parked_at: string;
  resumed_at: string | null;
  cancelled_at: string | null;
  resumed_invoice_id: string | null;
  /** Who claimed the cart at resume time (the cashier whose till holds it). */
  resumed_by: string | null;
  created_by: string | null;
}

export function listParkedSales(branchId: string, status: ParkedSaleStatus | 'all' = 'parked') {
  const params = new URLSearchParams({ branch_id: branchId, status, limit: '100' });
  return apiFetch<ParkedSale[]>(`/api/v1/pos/parked?${params.toString()}`);
}

export function parkSale(input: {
  branch_id: string;
  cart: ParkedSaleCart;
  label?: string | null;
  customer_id?: string | null;
  expected_total?: string | null;
  currency_code?: string | null;
}) {
  return apiFetch<ParkedSale>('/api/v1/pos/parked', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

/** Mark a parked cart resumed. Passing the invoice it became closes the loop
 * (E-PRK-001 once it is no longer parked). */
export function resumeParkedSale(parkedId: string, branchId: string, invoiceId?: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<ParkedSale>(`/api/v1/pos/parked/${parkedId}/resume?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify({ invoice_id: invoiceId ?? null }),
  });
}

/** Put a cart this cashier resumed but did not sell back in the queue
 * (E-PRK-001 / 403 when it is not theirs). */
export function requeueParkedSale(parkedId: string, branchId: string, reason?: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<ParkedSale>(`/api/v1/pos/parked/${parkedId}/requeue?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify({ reason: reason?.trim() || null }),
  });
}

export function cancelParkedSale(parkedId: string, branchId: string, reason?: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<ParkedSale>(`/api/v1/pos/parked/${parkedId}/cancel?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify({ reason: reason?.trim() || null }),
  });
}

// ---- Prescriptions + controlled-substance register (P2-M8) ----

export type PrescriptionStatus =
  | 'pending'
  | 'partially_fulfilled'
  | 'fulfilled'
  | 'expired'
  | 'cancelled';

export interface PrescriptionSummary {
  id: string;
  customer_id: string | null;
  doctor_name: string;
  prescription_date: string;
  status: PrescriptionStatus;
  created_at: string;
}

export interface PrescriptionItemOut {
  id: string;
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  packaging_id: string;
  packaging_name_ar: string;
  prescribed_qty: string;
  prescribed_qty_smallest: string;
  dispensed_qty_smallest: string;
  remaining_qty_smallest: string;
}

export interface PrescriptionDetail {
  id: string;
  branch_id: string;
  customer_id: string | null;
  doctor_name: string;
  doctor_license_no: string | null;
  prescription_date: string;
  notes: string | null;
  status: PrescriptionStatus;
  created_at: string;
  items: PrescriptionItemOut[];
}

export interface NewPrescriptionItemInput {
  medication_id: string;
  packaging_id: string;
  quantity: string;
}

export function listPrescriptions(
  branchId: string,
  opts: { customerId?: string; status?: PrescriptionStatus } = {},
) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.customerId) params.set('customer_id', opts.customerId);
  if (opts.status) params.set('status', opts.status);
  return apiFetch<PrescriptionSummary[]>(`/api/v1/prescriptions?${params.toString()}`);
}

export function getPrescription(id: string) {
  return apiFetch<PrescriptionDetail>(`/api/v1/prescriptions/${id}`);
}

export function createPrescription(input: {
  branch_id: string;
  customer_id?: string | null;
  doctor_name: string;
  doctor_license_no?: string | null;
  prescription_date: string;
  notes?: string | null;
  items: NewPrescriptionItemInput[];
}) {
  return apiFetch<PrescriptionDetail>('/api/v1/prescriptions', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function updatePrescription(
  id: string,
  patch: {
    doctor_name?: string;
    doctor_license_no?: string | null;
    notes?: string | null;
    status?: PrescriptionStatus;
  },
) {
  return apiFetch<PrescriptionDetail>(`/api/v1/prescriptions/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export interface ControlledLogRow {
  id: string;
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  batch_id: string;
  batch_number: string;
  invoice_id: string;
  invoice_number: string;
  prescription_id: string | null;
  quantity_dispensed: string;
  dispensed_by: string;
  dispensed_by_name: string;
  created_at: string;
}

export function listControlledSubstanceLog(branchId: string, opts: { medicationId?: string } = {}) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.medicationId) params.set('medication_id', opts.medicationId);
  return apiFetch<ControlledLogRow[]>(`/api/v1/controlled-substances/log?${params.toString()}`);
}

// ---- Expenses + categories (P2-M9) ----

export type ExpensePaymentMethod = 'cash' | 'card' | 'bank_transfer';

export interface ExpenseCategory {
  id: string;
  name_ar: string;
  name_en: string | null;
  is_active: boolean;
}

export interface ExpenseRow {
  id: string;
  branch_id: string;
  expense_category_id: string;
  category_name_ar: string;
  category_name_en: string | null;
  amount: string;
  currency_code: string;
  expense_date: string;
  description: string | null;
  payment_method: ExpensePaymentMethod;
  created_at: string;
}

export function listExpenseCategories(opts: { activeOnly?: boolean } = {}) {
  const params = new URLSearchParams();
  if (opts.activeOnly) params.set('active_only', 'true');
  return apiFetch<ExpenseCategory[]>(`/api/v1/finance/expense-categories?${params.toString()}`);
}

export function createExpenseCategory(input: { name_ar: string; name_en?: string | null }) {
  return apiFetch<ExpenseCategory>('/api/v1/finance/expense-categories', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function updateExpenseCategory(
  id: string,
  patch: { name_ar?: string; name_en?: string | null; is_active?: boolean },
) {
  return apiFetch<ExpenseCategory>(`/api/v1/finance/expense-categories/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export function listExpenses(
  branchId: string,
  opts: { categoryId?: string; dateFrom?: string; dateTo?: string } = {},
) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.categoryId) params.set('category_id', opts.categoryId);
  if (opts.dateFrom) params.set('date_from', opts.dateFrom);
  if (opts.dateTo) params.set('date_to', opts.dateTo);
  return apiFetch<ExpenseRow[]>(`/api/v1/finance/expenses?${params.toString()}`);
}

export function getExpense(id: string) {
  return apiFetch<ExpenseRow>(`/api/v1/finance/expenses/${id}`);
}

export function createExpense(input: {
  branch_id: string;
  expense_category_id: string;
  amount: string;
  expense_date: string;
  description?: string | null;
  payment_method: ExpensePaymentMethod;
}) {
  return apiFetch<ExpenseRow>('/api/v1/finance/expenses', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export function updateExpense(
  id: string,
  patch: {
    expense_category_id?: string;
    amount?: string;
    expense_date?: string;
    description?: string | null;
    payment_method?: ExpensePaymentMethod;
  },
) {
  return apiFetch<ExpenseRow>(`/api/v1/finance/expenses/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export function deleteExpense(id: string) {
  return apiFetch<{ deleted: boolean }>(`/api/v1/finance/expenses/${id}`, { method: 'DELETE' });
}

// ---- Compliance: ETA e-receipts + EDA track & trace (P2-M10 / P2-M11) ----

export interface EReceiptRow {
  id: string;
  invoice_id: string;
  invoice_number: string | null;
  status: string;
  eta_uuid: string | null;
  qr_data: string | null;
  submission_attempts: number;
  last_error: string | null;
  submitted_at: string | null;
  created_at: string;
}

export interface DrainResult {
  processed: number;
  accepted: number;
  failed: number;
  skipped_fail_closed: number;
}

export interface TtEventRow {
  id: string;
  event_type: string;
  gtin: string;
  serial_number: string;
  invoice_id: string | null;
  status: string;
  report_attempts: number;
  last_error: string | null;
  reported_at: string | null;
  created_at: string;
}

export function listEreceipts(branchId: string, opts: { status?: string } = {}) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.status) params.set('status', opts.status);
  return apiFetch<EReceiptRow[]>(`/api/v1/compliance/ereceipts?${params.toString()}`);
}

export function drainEreceipts(branchId: string) {
  return apiFetch<DrainResult>('/api/v1/compliance/ereceipts/drain', {
    method: 'POST',
    body: JSON.stringify({ branch_id: branchId }),
  });
}

export function listTtEvents(branchId: string, opts: { status?: string } = {}) {
  const params = new URLSearchParams({ branch_id: branchId, limit: '100' });
  if (opts.status) params.set('status', opts.status);
  return apiFetch<TtEventRow[]>(`/api/v1/compliance/tt-events?${params.toString()}`);
}

export function drainTtEvents(branchId: string) {
  return apiFetch<{
    processed: number;
    reported: number;
    failed: number;
    skipped_fail_closed: number;
  }>('/api/v1/compliance/tt-events/drain', {
    method: 'POST',
    body: JSON.stringify({ branch_id: branchId }),
  });
}

// ---- Reports: sales (P3-M1) ----

export type ReportGranularity = 'day' | 'week' | 'month' | 'year';

export interface SalesSummary {
  gross_sales: string;
  subtotal: string;
  discount_total: string;
  tax_total: string;
  refunds_total: string;
  net_sales: string;
  invoice_count: number;
  refund_count: number;
  avg_invoice: string;
}

export interface PaymentBreakdownRow {
  method: string;
  count: number;
  total: string;
}

export interface SalesTrendPoint {
  bucket: string;
  count: number;
  total: string;
}

export interface TopItemRow {
  medication_id: string;
  name_ar: string | null;
  name: string;
  revenue: string;
  qty_smallest: string;
}

export interface SalesReport {
  date_from: string;
  date_to: string;
  granularity: ReportGranularity;
  summary: SalesSummary;
  by_payment_method: PaymentBreakdownRow[];
  by_refund_method: PaymentBreakdownRow[];
  trend: SalesTrendPoint[];
  top_items: TopItemRow[];
}

export function getSalesReport(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
  granularity?: ReportGranularity;
  topLimit?: number;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
    granularity: opts.granularity ?? 'day',
  });
  if (opts.topLimit) params.set('top_limit', String(opts.topLimit));
  return apiFetch<SalesReport>(`/api/v1/reports/sales?${params.toString()}`);
}

export function salesReportExportUrl(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
  granularity?: ReportGranularity;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
    granularity: opts.granularity ?? 'day',
  });
  return `/api/v1/reports/sales/export?${params.toString()}`;
}

// ---- Reports: inventory (P3-M2) ----

export type StockLevelStatus = 'ok' | 'low_stock' | 'out_of_stock';

export interface StockLevelRow {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  cached_quantity: string;
  min_stock_level: string | null;
  reorder_point: string | null;
  shelf_location: string | null;
  low_stock: boolean;
  status: StockLevelStatus;
}

export interface StockLevelReport {
  branch_id: string;
  items: StockLevelRow[];
  pagination: { skip: number; limit: number; total: number };
  summary: { total_skus: number; low_stock_count: number; out_of_stock_count: number };
}

export function getStockLevelReport(opts: {
  branchId: string;
  lowStockOnly?: boolean;
  skip?: number;
  limit?: number;
}) {
  const params = new URLSearchParams({ branch_id: opts.branchId });
  if (opts.lowStockOnly) params.set('low_stock_only', 'true');
  if (opts.skip) params.set('skip', String(opts.skip));
  if (opts.limit) params.set('limit', String(opts.limit));
  return apiFetch<StockLevelReport>(`/api/v1/reports/inventory/stock-level?${params.toString()}`);
}

export function stockLevelExportUrl(opts: { branchId: string; lowStockOnly?: boolean }) {
  const params = new URLSearchParams({ branch_id: opts.branchId });
  if (opts.lowStockOnly) params.set('low_stock_only', 'true');
  return `/api/v1/reports/inventory/stock-level/export?${params.toString()}`;
}

export interface ValuationRow {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  quantity: string;
  value: string;
}

export interface InventoryValuationReport {
  branch_id: string;
  items: ValuationRow[];
  pagination: { skip: number; limit: number; total: number };
  totals: { sellable_value: string; locked_value: string };
}

export function getInventoryValuationReport(opts: {
  branchId: string;
  skip?: number;
  limit?: number;
}) {
  const params = new URLSearchParams({ branch_id: opts.branchId });
  if (opts.skip) params.set('skip', String(opts.skip));
  if (opts.limit) params.set('limit', String(opts.limit));
  return apiFetch<InventoryValuationReport>(
    `/api/v1/reports/inventory/valuation?${params.toString()}`,
  );
}

export type MovementType =
  | 'purchase_in'
  | 'sale_out'
  | 'return_in'
  | 'return_out'
  | 'adjustment'
  | 'quarantine'
  | 'expiry_writeoff'
  | 'transfer_in'
  | 'transfer_out';

export interface MovementTypeRow {
  count: number;
  net_quantity: string;
}

export interface MoverRow {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  qty_sold: string;
}

export interface SlowMoverRow extends MoverRow {
  cached_quantity: string;
}

export interface MovementReport {
  date_from: string;
  date_to: string;
  total_movements: number;
  by_type: Record<MovementType, MovementTypeRow>;
  fast_movers: MoverRow[];
  slow_movers: SlowMoverRow[];
}

export function getMovementReport(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
  moverLimit?: number;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
  });
  if (opts.moverLimit) params.set('mover_limit', String(opts.moverLimit));
  return apiFetch<MovementReport>(`/api/v1/reports/inventory/movement?${params.toString()}`);
}

// ---- Reports: expiry & waste (P3-M3) ----
// Reuses ExpiryBucketKey/AlertSeverity/ExpiryAlertBatch/ExpiryBucket from the
// P2-M4 block above verbatim — expiry_waste_report's `buckets` field IS
// expiry_alerts()'s own `buckets` output, unmodified, so the shapes are
// identical by construction, not just coincidentally similar.

export interface WasteSweptSummary {
  count: number;
  quantity: string;
  value: string;
}

export interface ExpiryTrendWeek {
  week: number;
  count: number;
  quantity: string;
  value: string;
}

export interface ExpiryWasteReport {
  date_from: string;
  date_to: string;
  as_of: string;
  buckets: Record<ExpiryBucketKey, ExpiryBucket>;
  expired_value: string;
  locked_value: string;
  waste_swept: WasteSweptSummary;
  trend: ExpiryTrendWeek[];
}

export function getExpiryWasteReport(opts: { branchId: string; dateFrom: string; dateTo: string }) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
  });
  return apiFetch<ExpiryWasteReport>(`/api/v1/reports/inventory/expiry-waste?${params.toString()}`);
}

// ---- Reports: profit & loss (P3-M4) ----
// COGS comes from the unit cost frozen on each sale line, invoice_items.unit_cost
// (decision D3); revenue is invoices.subtotal (net of VAT) minus credit notes;
// margin_percent is null whenever revenue is 0 (empty range / fully refunded).

export interface ProfitLossSummary {
  gross_sales_subtotal: string;
  refunds_subtotal: string;
  net_revenue: string;
  cogs_sold: string;
  cogs_returned: string;
  net_cogs: string;
  gross_profit: string;
  gross_margin_percent: string | null;
  expenses_total: string;
  operating_profit: string;
  invoice_count: number;
  refund_count: number;
}

export interface ProfitCategoryRow {
  category_id: string | null;
  name_ar: string | null;
  name_en: string | null;
  revenue: string;
  cogs: string;
  profit: string;
  margin_percent: string | null;
}

export interface ProfitItemRow {
  medication_id: string;
  name: string | null;
  name_ar: string | null;
  qty_smallest: string;
  revenue: string;
  cogs: string;
  profit: string;
  margin_percent: string | null;
}

export interface ExpenseCategoryRow {
  expense_category_id: string;
  name_ar: string;
  name_en: string | null;
  total: string;
}

export interface ProfitTrendPoint {
  bucket: string;
  revenue: string;
  cogs: string;
  gross_profit: string;
  expenses: string;
}

export interface ProfitLossReport {
  date_from: string;
  date_to: string;
  granularity: ReportGranularity;
  summary: ProfitLossSummary;
  by_expense_category: ExpenseCategoryRow[];
  by_category: ProfitCategoryRow[];
  top_items: ProfitItemRow[];
  trend: ProfitTrendPoint[];
}

export function getProfitLossReport(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
  granularity?: ReportGranularity;
  topLimit?: number;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
    granularity: opts.granularity ?? 'day',
  });
  if (opts.topLimit) params.set('top_limit', String(opts.topLimit));
  return apiFetch<ProfitLossReport>(`/api/v1/reports/profit-loss?${params.toString()}`);
}

export function profitLossExportUrl(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
  granularity?: ReportGranularity;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
    granularity: opts.granularity ?? 'day',
  });
  return `/api/v1/reports/profit-loss/export?${params.toString()}`;
}

// ---- Reports: suppliers & customers (P3-M5) ----
// Supplier delivery rates (fill / full-supply / lead time) cover ONLY orders
// whose delivery has begun or finished — undelivered orders never drag them
// down, so the percent fields are null when no order was delivered yet.
// Customer RFM is reported raw: recency_days / last_purchase are null for a
// customer whose only in-range event is a refund (bought before the range).

export interface SupplierPerformanceRow {
  supplier_id: string;
  name: string;
  po_count: number;
  ordered_value: string;
  received_value: string;
  fill_rate_percent: string | null;
  full_supply_rate_percent: string | null;
  avg_lead_time_days: string | null;
}

export interface SupplierPerformanceReport {
  date_from: string;
  date_to: string;
  summary: {
    supplier_count: number;
    po_count: number;
    total_ordered_value: string;
    total_received_value: string;
    fill_rate_percent: string | null;
    full_supply_rate_percent: string | null;
    avg_lead_time_days: string | null;
    received_po_count: number;
  };
  suppliers: SupplierPerformanceRow[];
}

export function getSupplierPerformanceReport(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
  });
  return apiFetch<SupplierPerformanceReport>(
    `/api/v1/reports/suppliers/performance?${params.toString()}`,
  );
}

export function supplierPerformanceExportUrl(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
  });
  return `/api/v1/reports/suppliers/performance/export?${params.toString()}`;
}

export interface CustomerAnalyticsRow {
  customer_id: string;
  name: string | null;
  phone: string | null;
  invoice_count: number;
  refund_count: number;
  gross_spend: string;
  refunds_total: string;
  net_spend: string;
  last_purchase: string | null;
  recency_days: number | null;
  loyalty_points: number;
}

export interface CustomerAnalyticsReport {
  date_from: string;
  date_to: string;
  summary: {
    customer_count: number;
    invoice_count: number;
    refund_count: number;
    gross_spend: string;
    refunds_total: string;
    net_spend: string;
    avg_spend_per_customer: string | null;
  };
  customers: CustomerAnalyticsRow[];
}

export function getCustomerAnalyticsReport(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
  topLimit?: number;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
  });
  if (opts.topLimit) params.set('top_limit', String(opts.topLimit));
  return apiFetch<CustomerAnalyticsReport>(
    `/api/v1/reports/customers/analytics?${params.toString()}`,
  );
}

export function customerAnalyticsExportUrl(opts: {
  branchId: string;
  dateFrom: string;
  dateTo: string;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    date_from: opts.dateFrom,
    date_to: opts.dateTo,
  });
  return `/api/v1/reports/customers/analytics/export?${params.toString()}`;
}

// ---- Alerts (P3-M6) ----
// alerts = STATE (what is wrong); notifications (P3-M7) = delivery. message_key
// + params are rendered client-side: t(`alerts.msg.<rule_key>`) with {token}
// interpolation over params (the API never ships localized strings).

// AlertSeverity is reused verbatim from the P2-M4 block above (same
// warning|danger|critical vocabulary — caught by tsc, not by me: defining it
// again was a duplicate identifier).
export type AlertStatus = 'active' | 'acknowledged' | 'resolved';

export interface AlertRow {
  id: string;
  rule_key: string;
  severity: AlertSeverity;
  entity_type: string | null;
  entity_id: string | null;
  message_key: string;
  params: Record<string, string | null>;
  status: AlertStatus;
  first_seen: string;
  last_seen: string;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
}

export interface AlertsList {
  branch_id: string;
  alerts: AlertRow[];
  pagination: { skip: number; limit: number; total: number };
}

export function listAlerts(opts: {
  branchId: string;
  status?: 'active' | 'acknowledged' | 'resolved' | 'all';
  skip?: number;
  limit?: number;
}) {
  const params = new URLSearchParams({
    branch_id: opts.branchId,
    status: opts.status ?? 'active',
  });
  if (opts.skip) params.set('skip', String(opts.skip));
  if (opts.limit) params.set('limit', String(opts.limit));
  return apiFetch<AlertsList>(`/api/v1/alerts?${params.toString()}`);
}

export interface AlertsSummary {
  /** null = the response is a rollup across ALL branches (dashboard banner). */
  branch_id: string | null;
  warning: number;
  danger: number;
  critical: number;
  total: number;
}

export function getAlertsSummary(opts: { branchId?: string }) {
  const params = new URLSearchParams();
  if (opts.branchId) params.set('branch_id', opts.branchId);
  const qs = params.toString();
  return apiFetch<AlertsSummary>(`/api/v1/alerts/summary${qs ? `?${qs}` : ''}`);
}

export function evaluateAlerts(opts: { branchId?: string }) {
  const params = new URLSearchParams();
  if (opts.branchId) params.set('branch_id', opts.branchId);
  const qs = params.toString();
  return apiFetch<{ branches?: number; created?: number; refreshed?: number }>(
    `/api/v1/alerts/evaluate${qs ? `?${qs}` : ''}`,
    { method: 'POST' },
  );
}

export function acknowledgeAlert(alertId: string) {
  return apiFetch<{ id: string; status: string }>(`/api/v1/alerts/${alertId}/acknowledge`, {
    method: 'POST',
  });
}

export function resolveAlert(alertId: string) {
  return apiFetch<{ id: string; status: string }>(`/api/v1/alerts/${alertId}/resolve`, {
    method: 'POST',
  });
}

// ---- Notifications (P3-M7) ----
// DELIVERY side of the alerting story (alerts = STATE). title_key/body_key +
// params render client-side via t() + {token} interpolation. channel email
// rows queue behind a provider gateway (sent_at NULL = pending provider).
// user_id NULL = branch broadcast (no user-branch membership in the schema).

export type NotificationChannel = 'in_app' | 'desktop' | 'email';
export type NotificationPriority = 'low' | 'medium' | 'high' | 'critical';

export interface NotificationRow {
  id: string;
  channel: NotificationChannel;
  priority: NotificationPriority;
  title_key: string;
  body_key: string;
  params: Record<string, string | null>;
  read_at: string | null;
  sent_at: string | null;
  related_alert_id: string | null;
  created_at: string;
}

export interface NotificationsList {
  branch_id: string;
  notifications: NotificationRow[];
  pagination: { skip: number; limit: number; total: number };
}

export function listNotifications(opts: {
  branchId: string;
  unreadOnly?: boolean;
  channel?: NotificationChannel;
  skip?: number;
  limit?: number;
}) {
  const params = new URLSearchParams({ branch_id: opts.branchId });
  if (opts.unreadOnly) params.set('unread_only', 'true');
  if (opts.channel) params.set('channel', opts.channel);
  if (opts.skip) params.set('skip', String(opts.skip));
  if (opts.limit) params.set('limit', String(opts.limit));
  return apiFetch<NotificationsList>(`/api/v1/notifications?${params.toString()}`);
}

export function getUnreadCount(opts: { branchId?: string } = {}) {
  // branchId omitted → the endpoint rolls up unread across ALL branches.
  const params = new URLSearchParams();
  if (opts.branchId) params.set('branch_id', opts.branchId);
  const qs = params.toString();
  return apiFetch<{ branch_id: string | null; unread: number }>(
    `/api/v1/notifications/unread-count${qs ? `?${qs}` : ''}`,
  );
}

export function markNotificationRead(opts: { branchId: string; notificationId: string }) {
  const params = new URLSearchParams({ branch_id: opts.branchId });
  return apiFetch<{ id: string; already_read: boolean }>(
    `/api/v1/notifications/${opts.notificationId}/read?${params.toString()}`,
    { method: 'POST' },
  );
}

export function markAllNotificationsRead(opts: { branchId: string }) {
  const params = new URLSearchParams({ branch_id: opts.branchId });
  return apiFetch<{ branch_id: string; marked: number }>(
    `/api/v1/notifications/read-all?${params.toString()}`,
    { method: 'POST' },
  );
}

// ==================== Stocktake (الجرد) ====================

export interface StocktakeSession {
  id: string;
  branch_id: string;
  session_type: 'daily_quick' | 'weekly_cycle' | 'custom';
  scope: Record<string, unknown>;
  status: 'draft' | 'counting' | 'review' | 'approved' | 'cancelled';
  blind: boolean;
  started_by: string | null;
  started_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  lines_expected: number;
  lines_counted: number;
  notes: string | null;
  lines_needing_recount?: number;
  applied?: number;
  needs_recount?: number;
  zero_diff_skipped?: number;
  controlled_rows?: number;
}

export interface StocktakeLine {
  id: string;
  session_id: string;
  batch_id: string;
  medication_id: string;
  trade_name: string | null;
  trade_name_ar: string | null;
  batch_number: string | null;
  expiry_date: string | null;
  shelf_location: string | null;
  controlled_substance: boolean;
  system_qty_at_count: string | null;
  system_qty_current: string | null;
  counted_qty: string | null;
  diff: string | null;
  reason_code: string | null;
  note: string | null;
  counted_by: string | null;
  counted_at: string | null;
  flag: string | null;
}

export function createStocktakeSession(input: {
  branchId: string;
  sessionType: 'daily_quick' | 'weekly_cycle' | 'custom';
  blind?: boolean;
  zones?: string[];
  moversLimit?: number;
  valueLimit?: number;
  notes?: string;
}) {
  return apiFetch<StocktakeSession>('/api/v1/stocktake/sessions', {
    method: 'POST',
    body: JSON.stringify({
      branch_id: input.branchId,
      session_type: input.sessionType,
      ...(input.blind !== undefined ? { blind: input.blind } : {}),
      ...(input.zones?.length ? { zones: input.zones } : {}),
      ...(input.moversLimit ? { movers_limit: input.moversLimit } : {}),
      ...(input.valueLimit ? { value_limit: input.valueLimit } : {}),
      ...(input.notes ? { notes: input.notes } : {}),
    }),
  });
}

export function listStocktakeSessions(branchId: string, opts: { status?: string } = {}) {
  const params = new URLSearchParams({ branch_id: branchId });
  if (opts.status) params.set('status', opts.status);
  return apiFetch<{ items: StocktakeSession[]; total: number }>(
    `/api/v1/stocktake/sessions?${params.toString()}`,
  );
}

export function getStocktakeSession(branchId: string, sessionId: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<StocktakeSession>(`/api/v1/stocktake/sessions/${sessionId}?${params.toString()}`);
}

export function listStocktakeLines(
  branchId: string,
  sessionId: string,
  opts: { skip?: number; limit?: number } = {},
) {
  const params = new URLSearchParams({ branch_id: branchId });
  if (opts.skip) params.set('skip', String(opts.skip));
  if (opts.limit) params.set('limit', String(opts.limit));
  return apiFetch<{ items: StocktakeLine[]; total: number }>(
    `/api/v1/stocktake/sessions/${sessionId}/lines?${params.toString()}`,
  );
}

export function recordStocktakeCount(
  lineId: string,
  countedQty: string,
  opts: { reasonCode?: string; note?: string } = {},
) {
  return apiFetch<StocktakeLine>(`/api/v1/stocktake/lines/${lineId}/count`, {
    method: 'POST',
    body: JSON.stringify({
      counted_qty: countedQty,
      ...(opts.reasonCode ? { reason_code: opts.reasonCode } : {}),
      ...(opts.note ? { note: opts.note } : {}),
    }),
  });
}

export function submitStocktakeSession(branchId: string, sessionId: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<StocktakeSession>(
    `/api/v1/stocktake/sessions/${sessionId}/submit?${params.toString()}`,
    {
      method: 'POST',
    },
  );
}

export function approveStocktakeSession(branchId: string, sessionId: string, reason: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<StocktakeSession>(
    `/api/v1/stocktake/sessions/${sessionId}/approve?${params.toString()}`,
    { method: 'POST', body: JSON.stringify({ reason }) },
  );
}

export function cancelStocktakeSession(branchId: string, sessionId: string, reason: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<StocktakeSession>(
    `/api/v1/stocktake/sessions/${sessionId}/cancel?${params.toString()}`,
    { method: 'POST', body: JSON.stringify({ reason }) },
  );
}

export function stocktakeExportCsvUrl(branchId: string, sessionId: string): string {
  const params = new URLSearchParams({ branch_id: branchId });
  return `/api/v1/stocktake/sessions/${sessionId}/export.csv?${params.toString()}`;
}

// ==================== Shortages (النواقص) ====================

export interface ShortageItem {
  id: string;
  branch_id: string;
  kind: 'pharmacy' | 'market';
  source: 'auto_out_of_stock' | 'auto_low_stock' | 'manual' | 'customer_request';
  medication_id: string | null;
  name_text: string;
  qty_needed: string;
  status: 'open' | 'ordered' | 'received' | 'unavailable' | 'cancelled';
  supplier_id: string | null;
  purchase_order_id: string | null;
  customer_name: string | null;
  customer_phone: string | null;
  ask_count: number;
  last_asked_at: string | null;
  ordered_at: string | null;
  received_at: string | null;
  last_checked_at: string | null;
  suppress_auto_resync: boolean;
  notes: string | null;
}

export function listShortages(
  branchId: string,
  opts: { kind?: string; status?: string; search?: string; skip?: number; limit?: number } = {},
) {
  const params = new URLSearchParams({ branch_id: branchId });
  if (opts.kind) params.set('kind', opts.kind);
  if (opts.status) params.set('status', opts.status);
  if (opts.search) params.set('search', opts.search);
  if (opts.skip) params.set('skip', String(opts.skip));
  if (opts.limit) params.set('limit', String(opts.limit));
  return apiFetch<{ items: ShortageItem[]; total: number }>(
    `/api/v1/shortages?${params.toString()}`,
  );
}

export function createShortage(input: {
  branchId: string;
  kind: 'pharmacy' | 'market';
  source: 'manual' | 'customer_request';
  medicationId?: string;
  nameText?: string;
  qtyNeeded?: string;
  customerName?: string;
  customerPhone?: string;
  notes?: string;
}) {
  return apiFetch<ShortageItem>('/api/v1/shortages', {
    method: 'POST',
    body: JSON.stringify({
      branch_id: input.branchId,
      kind: input.kind,
      source: input.source,
      ...(input.medicationId ? { medication_id: input.medicationId } : {}),
      ...(input.nameText ? { name_text: input.nameText } : {}),
      ...(input.qtyNeeded ? { qty_needed: input.qtyNeeded } : {}),
      ...(input.customerName ? { customer_name: input.customerName } : {}),
      ...(input.customerPhone ? { customer_phone: input.customerPhone } : {}),
      ...(input.notes ? { notes: input.notes } : {}),
    }),
  });
}

export function patchShortage(
  branchId: string,
  shortageId: string,
  patch: {
    status?: ShortageItem['status'];
    supplierId?: string;
    qtyNeeded?: string;
    notes?: string;
  },
) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<ShortageItem>(`/api/v1/shortages/${shortageId}?${params.toString()}`, {
    method: 'PATCH',
    body: JSON.stringify({
      ...(patch.status ? { status: patch.status } : {}),
      ...(patch.supplierId ? { supplier_id: patch.supplierId } : {}),
      ...(patch.qtyNeeded ? { qty_needed: patch.qtyNeeded } : {}),
      ...(patch.notes ? { notes: patch.notes } : {}),
    }),
  });
}

export function shortageAskAgain(branchId: string, shortageId: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<ShortageItem>(`/api/v1/shortages/${shortageId}/ask-again?${params.toString()}`, {
    method: 'POST',
  });
}

export function bulkShortages(
  branchId: string,
  ids: string[],
  action: string,
  supplierId?: string,
) {
  return apiFetch<{ updated: number }>('/api/v1/shortages/bulk', {
    method: 'POST',
    body: JSON.stringify({
      ids,
      action,
      ...(supplierId ? { supplier_id: supplierId } : {}),
    }),
  });
}

export function createShortagePo(
  branchId: string,
  ids: string[],
  supplierId: string,
  notes?: string,
) {
  return apiFetch<{ po_id: string; po_number: string; items: number }>(
    '/api/v1/shortages/create-po',
    {
      method: 'POST',
      body: JSON.stringify({
        branch_id: branchId,
        ids,
        supplier_id: supplierId,
        ...(notes ? { notes } : {}),
      }),
    },
  );
}

export function syncShortages(branchId: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<{ rows_affected: number }>(`/api/v1/shortages/sync?${params.toString()}`, {
    method: 'POST',
  });
}

export interface SubstituteItem {
  medication_id: string;
  name: string;
  scientific_name: string | null;
  on_hand: string;
  /** WAVE 1 (R-02): pack-printed strength / form (null = unknown in the catalog). */
  strength?: string | null;
  dosage_form?: string | null;
  /** same_strength_and_form | needs_review — both are candidates, never auto-added. */
  match?: 'same_strength_and_form' | 'needs_review';
  reason_key?: string;
}

export function getShortageSubstitutes(branchId: string, shortageId: string) {
  const params = new URLSearchParams({ branch_id: branchId });
  return apiFetch<{ warning_key: string; items: SubstituteItem[] }>(
    `/api/v1/shortages/${shortageId}/substitutes?${params.toString()}`,
  );
}

export function shortagesExportCsvUrl(branchId: string, kind?: string): string {
  const params = new URLSearchParams({ branch_id: branchId });
  if (kind) params.set('kind', kind);
  return `/api/v1/shortages/export.csv?${params.toString()}`;
}

// ---- Catalog import/export (super_admin only — CLAUDE.md file-format matrix) ----

export interface CatalogRejectedRow {
  row: number;
  trade_name: string | null;
  /** the first reason — kept so older callers keep working */
  reason: string;
  /** every reason the row carries: one row can fail several independent checks */
  reasons?: string[];
  code?: string;
}

export interface CatalogImportReport {
  branch_id: string;
  dry_run: boolean;
  /** execute: everything rolled back because some rows failed */
  aborted?: boolean;
  total: number;
  /** dry_run preview counts */
  to_create?: number;
  to_update?: number;
  /** execute counts */
  created?: number;
  updated?: number;
  batches: number;
  /** rows whose batch number+expiry already existed on the branch: not re-received */
  batches_skipped?: number;
  quantity_total: string;
  /** New medications created prescription-only because the file was silent. */
  requires_prescription_defaulted?: number;
  /** Rows asking to change a flag on an EXISTING medication (never applied). */
  flag_mismatch_count?: number;
  flag_mismatches?: { row: number; trade_name: string }[];
  valid?: { row: number; action: string; trade_name: string; quantity: string | null }[];
  rows?: { row: number; trade_name: string }[];
  rejected: CatalogRejectedRow[];
}

/** Without a branch: the pure catalog template; with one: batch quantity rows. */
export function catalogExportUrl(branchId?: string): string {
  return branchId
    ? `/api/v1/catalog/export?${new URLSearchParams({ branch_id: branchId }).toString()}`
    : '/api/v1/catalog/export';
}

export function catalogImportTemplateUrl(): string {
  return '/api/v1/catalog/import-template';
}

export function importCatalog(file: File, branchId: string, dryRun: boolean) {
  const form = new FormData();
  form.set('branch_id', branchId);
  form.set('dry_run', String(dryRun));
  form.set('file', file);
  return apiFetch<CatalogImportReport>('/api/v1/catalog/import', {
    method: 'POST',
    body: form,
  });
}

// ---- Mobile devices: pairing + administration (plan §5.2) ----

export interface PairingQr {
  base_url: string;
  /** the pairing code, inside the QR so the phone needs nothing typed */
  pair_code: string;
  root_pem: string;
  spki_sha256: string;
}

export interface PairingStart {
  pair_code: string;
  expires_at: string;
  qr: PairingQr | null;
  /** false when the LAN gateway/root is not provisioned yet (M0ب) */
  qr_ready: boolean;
}

export interface PendingPairing {
  pairing_id: string;
  key_thumbprint: string;
  platform: string | null;
  model: string | null;
  created_at: string;
  expires_at: string;
  /** the six digits the manager compares with the phone screen */
  verification_code: string;
}

export interface MobileDevice {
  device_id: string;
  key_thumbprint: string;
  state: 'pending' | 'approved' | 'revoked' | 'pending_reapproval';
  label: string | null;
  platform: string | null;
  model: string | null;
  approved_at: string | null;
  approved_by: string | null;
  last_seen_at: string | null;
  revoked_at: string | null;
}

export function startPairing() {
  return apiFetch<PairingStart>('/api/v1/devices/pairing/start', { method: 'POST' });
}

export function listPendingPairings() {
  return apiFetch<{ items: PendingPairing[] }>('/api/v1/devices/pairing/pending');
}

export function approvePairing(pairingId: string) {
  return apiFetch<{ device_id: string; state: string }>(
    `/api/v1/devices/pairing/${pairingId}/approve`,
    { method: 'POST' },
  );
}

export function rejectPairing(pairingId: string) {
  return apiFetch<{ device_id: string | null; state: string }>(
    `/api/v1/devices/pairing/${pairingId}/reject`,
    { method: 'POST' },
  );
}

export function listMobileDevices() {
  return apiFetch<{ items: MobileDevice[] }>('/api/v1/devices');
}

export function revokeMobileDevice(deviceId: string) {
  return apiFetch<{ revoked: number }>(`/api/v1/devices/${deviceId}/revoke`, { method: 'POST' });
}

export function revokeAllMobileDevices() {
  return apiFetch<{ revoked: number }>('/api/v1/devices/revoke-all', { method: 'POST' });
}

export interface ReapprovalCode {
  device_id: string;
  code: string;
  expires_at: string;
}

/** After a restore the device is parked; the manager reads these six digits out. */
export function startDeviceReapproval(deviceId: string) {
  return apiFetch<ReapprovalCode>(`/api/v1/devices/${deviceId}/reapprove/start`, {
    method: 'POST',
  });
}
export type HealthStatus = 'ok' | 'warning' | 'critical' | 'unknown';

export interface HealthDisk {
  path: string;
  status: HealthStatus;
  total_bytes?: number;
  free_bytes?: number;
  free_percent?: number;
}

export interface HealthDetails {
  overall: HealthStatus;
  app_version: string;
  generated_at: string;
  sections: {
    database: {
      status: HealthStatus;
      latency_ms: number | null;
      schema_version?: string | null;
      schema_matches_app?: boolean;
    };
    backup: {
      status: HealthStatus;
      directory: string;
      newest_verified_file: string | null;
      newest_age_hours: number | null;
      secondary_configured: boolean;
      last_job: {
        status: string | null;
        completed_at: string | null;
        backup_file: string | null;
        error: string | null;
      } | null;
    };
    disk: {
      status: HealthStatus;
      min_free_bytes: number;
      min_free_percent: number;
      volumes: HealthDisk[];
    };
    compliance: {
      status: HealthStatus;
      ereceipt?: { pending: number; failed: number; simulated: boolean };
      tt?: { pending: number; failed: number; simulated: boolean };
    };
    alerts: { status: HealthStatus; active_by_severity?: Record<string, number> };
    printer: { status: HealthStatus; configured: boolean; verified: boolean };
  };
}

export function getHealthDetails(branchId: string) {
  return apiFetch<HealthDetails>(
    `/api/v1/system/health-details?branch_id=${encodeURIComponent(branchId)}`,
  );
}

// ---- Receivables: credit sales, collections, credit limits (WAVE 2 / D-03) ----

export interface Debtor {
  customer_id: string;
  name: string;
  phone: string | null;
  credit_limit: string | null;
  balance: string;
}

export interface DebtorsResult {
  total: number;
  total_outstanding: string;
  debtors: Debtor[];
}

export function listDebtors(branchId: string) {
  return apiFetch<DebtorsResult>(
    `/api/v1/receivables/debtors?branch_id=${encodeURIComponent(branchId)}&limit=100`,
  );
}

export interface LedgerEntry {
  id: string;
  entry_type: 'credit_sale' | 'collection' | 'return_relief';
  amount: string;
  invoice_id: string | null;
  return_id: string | null;
  method: string | null;
  note: string | null;
  created_at: string;
}

export interface CustomerStatement {
  customer_id: string;
  name: string;
  credit_limit: string | null;
  balance: string;
  total: number;
  entries: LedgerEntry[];
}

export function getCustomerLedger(customerId: string) {
  return apiFetch<CustomerStatement>(`/api/v1/customers/${customerId}/ledger?limit=100`);
}

export interface StoreCreditStatement {
  customer_id: string;
  balance: string;
  entries: Array<{
    id: string;
    entry_type: 'issue' | 'spend';
    amount: string;
    invoice_id: string | null;
    return_id: string | null;
    created_at: string;
  }>;
}

/** Store credit (WAVE 2 / D-04): issued by returns refunded as store credit. */
export function getStoreCredit(customerId: string) {
  return apiFetch<StoreCreditStatement>(`/api/v1/customers/${customerId}/store-credit?limit=100`);
}

export function collectDebt(
  customerId: string,
  input: { branch_id: string; amount: string; method: 'cash' | 'card'; note?: string },
) {
  return apiFetch<{ entry_id: string; balance: string }>(
    `/api/v1/customers/${customerId}/collections`,
    { method: 'POST', body: JSON.stringify(input) },
  );
}

export function setCreditLimit(customerId: string, creditLimit: string | null) {
  return apiFetch<{ credit_limit: string | null; balance: string }>(
    `/api/v1/customers/${customerId}/credit-limit`,
    { method: 'PUT', body: JSON.stringify({ credit_limit: creditLimit }) },
  );
}

// ---- Operational health (Wave 1 §5) -------------------------------------
// One payload for the owner's health screen: database, backup (both
// destinations), disk, pending external operations, ETA/EDA service state,
// printer, version and the newest operational errors.

export interface HealthIssue {
  code: string;
  detail?: string | null;
  at?: string | null;
  severity?: string;
}

export interface BackupDestination {
  path: string;
  exists: boolean;
  writable: boolean;
  backup_count: number;
  newest_file: string | null;
  newest_age_hours: number | null;
  newest_checksum_ok: boolean | null;
  newest_size_bytes: number | null;
  free_bytes: number | null;
  total_bytes: number | null;
  free_percent: number | null;
}

export interface BackupHealth {
  state: 'ok' | 'attention';
  issues: HealthIssue[];
  last_job: {
    status?: string;
    completed_at?: string;
    backup_file?: string | null;
    secondary_file?: string | null;
    secondary_verified?: boolean | null;
    error?: string | null;
  } | null;
  primary: BackupDestination;
  secondary: BackupDestination | null;
  policy: Record<string, unknown>;
  max_age_hours: number;
  min_free_bytes: number;
}

export interface DiskSpace {
  path: string;
  exists: boolean;
  free_bytes: number | null;
  total_bytes: number | null;
  free_percent: number | null;
  error?: string | null;
}

export interface ExternalOperationQueue {
  pending: number;
  failed: number;
  accepted?: number;
  reported?: number;
  last_error?: string | null;
}

export interface ServiceStateEntry {
  mode: string;
  state: string;
  fail_closed_active: boolean;
  detail: string;
}

export interface OperationalHealth {
  generated_at: string;
  app: {
    version: string;
    environment: string;
    is_production: boolean;
    started_at: string;
    uptime_seconds: number;
  };
  database: {
    status: string;
    reason: string | null;
    detail?: string | null;
    schema_version: string | null;
    expected_schema: string | null;
    latency_ms: number | null;
  };
  backup: BackupHealth;
  disk: {
    data: DiskSpace;
    backups: DiskSpace;
    secondary: DiskSpace | null;
    min_free_bytes: number;
  };
  external_operations: {
    ereceipt: ExternalOperationQueue;
    tt_events: ExternalOperationQueue;
    total_pending: number;
    total_failed?: number;
    available: boolean;
  };
  services: {
    eta: ServiceStateEntry;
    eda: ServiceStateEntry;
  };
  printer: {
    configured: boolean;
    host: string | null;
    port: number | null;
    reachable: boolean | null;
    detail: string | null;
  };
  recent_errors: Array<{
    at: string | null;
    action: string;
    entity_type: string | null;
    message: string | null;
  }>;
  verdicts: HealthIssue[];
  overall: 'ok' | 'critical';
}

export function getOperationalHealth() {
  return apiFetch<OperationalHealth>('/api/v1/system/operational-health');
}

export interface ComplianceServiceState {
  eta: ServiceStateEntry;
  eda: ServiceStateEntry;
  queues?: {
    ereceipt: ExternalOperationQueue;
    tt_events: ExternalOperationQueue;
    total_pending: number;
    total_failed?: number;
    available: boolean;
  };
}

export function getComplianceServices() {
  return apiFetch<ComplianceServiceState>('/api/v1/compliance/services');
}

// ---- First-run setup: the counter, its printer, the catalog, the verdict ----
//
// One screen for a pharmacy owner with no developer: activate, name the
// counter, prove Arabic prints, import the catalog, and read a verdict that is
// green only when the device verified it. Every type here mirrors a field the
// API actually returns — no optimistic defaults, so the screen cannot show a
// state the device has not confirmed.

export type ReadinessStatus = 'verified' | 'pending' | 'failed' | 'warning';

export interface ReadinessCheck {
  key: string;
  status: ReadinessStatus;
  blocking: boolean;
  /** The one action that fixes this check, or null when nothing is left to do. */
  action: string | null;
  facts: Record<string, unknown>;
}

export interface SetupReadiness {
  overall: 'ready' | 'ready_with_warnings' | 'not_ready';
  ready: boolean;
  setup_complete: boolean;
  schema_version: string;
  checks: ReadinessCheck[];
  open_blocking: string[];
  warnings: string[];
  next_action: string | null;
}

export function getSetupReadiness() {
  return apiFetch<SetupReadiness>('/api/v1/setup/readiness');
}

export function finishSetup() {
  return apiFetch<{ status: string; already_complete?: boolean }>('/api/v1/setup/finish', {
    method: 'POST',
  });
}

export interface Till {
  id: string;
  branch_id: string;
  code: string;
  label: string;
  client_address: string;
  is_active: boolean;
  created_at: string | null;
}

export function listTills() {
  return apiFetch<{ client_address: string | null; items: Till[] }>('/api/v1/tills');
}

export function getCurrentTill() {
  return apiFetch<{ till: Till | null; client_address: string | null }>('/api/v1/tills/current');
}

export function createTill(input: { label?: string; branch_id?: string }) {
  return apiFetch<Till & { created: boolean }>('/api/v1/tills', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

/** The gateway state the till screen shows — computed by the API per request. */
export interface TillGatewayStatus {
  gateway: {
    enabled: boolean;
    listen: string | null;
    web_upstream: string | null;
    lan_access: 'on' | 'off';
    lan_access_updated_at: string | null;
  };
  helper: {
    path: string;
    installed: boolean;
    executable: boolean;
    timeout_seconds: number;
  };
  config: {
    path: string;
    exists: boolean;
    written_at: string | null;
    /** allowlist = admits some, serve_nobody = no matcher at all, missing = never
     * written, unreadable = there but we cannot read it (unknown, not healthy). */
    mode: 'allowlist' | 'serve_nobody' | 'missing' | 'unreadable';
    admits: string[] | null;
  };
  registry: {
    admits: string[];
    invalid: { code: string; address: string }[];
  };
  /** Where the gateway secret lives: ok = not on disk, too_open = a literal in a
   * file other accounts can read, unknown = this device cannot tell (not a pass). */
  secret: {
    state: 'ok' | 'too_open' | 'unknown';
    detail: string;
    path: string | null;
  };
  divergence: {
    state: 'in_sync' | 'diverged' | 'unknown' | 'gateway_off' | 'lan_access_off';
    reason?: string;
    admitted_not_in_registry: string[];
    in_registry_not_admitted: string[];
  };
  last_apply: {
    action: string;
    at: string;
    actor: string | null;
    addresses: string[];
    reloaded: boolean | null;
    lan_access: boolean | null;
  } | null;
  /** What the helper last observed about the process it owns (facts, no judgment). */
  process: {
    known: boolean;
    problem: string | null;
    phase: 'running' | 'stopped' | 'failed' | null;
    pid: number | null;
    started_at: string | null;
    config_sha256: string | null;
    observed_at: string | null;
    last_validation: { at: string; ok: boolean; detail: string | null } | null;
    last_apply: { at: string; outcome: string; detail: string | null } | null;
  };
  /** The one word the screen leads with, derived by the API on this request. */
  state: { name: 'RUNNING' | 'DEGRADED' | 'STOPPED' | 'UNKNOWN'; reason: string | null };
  /** Why a change that moves the allowlist would be refused right now. */
  change_blocked: string | null;
  tills: TillStatusRow[];
  counts: { total: number; active: number };
  /** The printer a counter with no row of its own falls back to. */
  device_default: { printer_host: string | null; printer_port: number };
}

export interface TillStatusRow extends Till {
  printer: {
    label: string | null;
    host: string;
    port: number;
    /** The address the printer row itself carries. When it differs from the
     *  till's, the setting followed the counter through a renumbering. */
    client_address: string;
  } | null;
  /** The newest audited activity from this address inside the window, or null. */
  last_activity: { at: string; action: string } | null;
}

export function getTillStatus() {
  return apiFetch<TillGatewayStatus>('/api/v1/tills/status');
}

export function updateTill(
  id: string,
  input: { label?: string; is_active?: boolean; client_address?: string },
) {
  return apiFetch<Till>(`/api/v1/tills/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  });
}

// ---- Per-till printer (docs/multi-till-lan-design-ar.md §7.4) -------------
// The setting belongs to the counter. `client_address` in the list is the
// address the row carries, `till_id` is the counter it is linked to.

export interface TillPrinterItem {
  client_address: string;
  till_id: string | null;
  label: string | null;
  printer_host: string;
  printer_port: number;
  updated_at: string | null;
}

export interface TillPrinterList {
  client_address: string;
  device_default: { printer_host: string | null; printer_port: number };
  items: TillPrinterItem[];
}

export interface TillPrinterTestResult {
  sent: boolean;
  client_address: string;
  host: string;
  port: number;
  bytes: number;
  seconds: number;
  /** How Arabic reached the paper: raster (we drew it), or a firmware codepage. */
  arabic_mode: string;
  /** Characters with no glyph print as boxes, so the paper is not right. */
  unsupported_chars: number;
}

export function listTillPrinters() {
  return apiFetch<TillPrinterList>('/api/v1/till-printers');
}

export function setTillPrinter(
  address: string,
  input: { printer_host: string; printer_port?: number; label?: string | null },
) {
  return apiFetch<TillPrinterItem>(`/api/v1/till-printers/${encodeURIComponent(address)}`, {
    method: 'PUT',
    body: JSON.stringify(input),
  });
}

export function clearTillPrinter(address: string) {
  return apiFetch<{ cleared: boolean }>(`/api/v1/till-printers/${encodeURIComponent(address)}`, {
    method: 'DELETE',
  });
}

/** Print a real receipt on that till's printer. Not a ping: it ejects paper. */
export function testTillPrinter(address: string) {
  return apiFetch<TillPrinterTestResult>(
    `/api/v1/till-printers/${encodeURIComponent(address)}/test`,
    { method: 'POST' },
  );
}

export function setLanAccess(enabled: boolean) {
  return apiFetch<{ enabled: boolean; addresses: string[]; reloaded: boolean }>(
    '/api/v1/tills/lan-access',
    { method: 'POST', body: JSON.stringify({ enabled }) },
  );
}

export interface PrinterTarget {
  configured: boolean;
  host: string | null;
  port: number;
  source: 'this_till' | 'device_default' | null;
  client_address: string | null;
}

export interface PrinterTestState {
  verified: boolean;
  verdict: 'verified' | 'unverified';
  reason: 'never_tested' | 'not_confirmed' | 'owner_said_no' | 'send_failed' | null;
  sent_at: string | null;
  target: string | null;
  bytes: number;
  arabic_mode: string | null;
  unsupported_chars: number;
  confirmed: boolean | null;
  confirmed_at: string | null;
  last_error: string | null;
}

export interface PrinterState {
  target: PrinterTarget;
  test: PrinterTestState;
}

export function getPrinterState() {
  return apiFetch<PrinterState>('/api/v1/printer');
}

export interface DiscoveredPrinter {
  host: string;
  name: string | null;
  ports: number[];
  raw_port: number | null;
  /** ready = this app can print to it; needs_driver = found, but not printable here */
  state: 'ready' | 'needs_driver';
  is_configured: boolean;
}

export interface PrinterDiscovery {
  printers: DiscoveredPrinter[];
  subnets: string[];
  scanned: number;
  duration_ms: number;
  truncated: boolean;
  /** no_local_network = this till has no LAN address to look on */
  reason: string | null;
  notes: string[];
}

/**
 * Ask the till to look for printers on its own network.
 *
 * Takes a few seconds: it opens a connection to every address on the machine's
 * own network, on the three ports a receipt printer answers on, then reads the
 * printer's own page for a name. It writes nothing to any printer and changes
 * nothing, so it is safe to run again from the screen.
 */
export function discoverPrinters() {
  return apiFetch<PrinterDiscovery>('/api/v1/printer/discover');
}

export function configurePrinter(input: { printer_host: string; printer_port?: number }) {
  return apiFetch<{ printer_host: string; printer_port: number; label: string | null }>(
    '/api/v1/printer/configure',
    { method: 'POST', body: JSON.stringify(input) },
  );
}

export function testPrinter() {
  return apiFetch<{
    sent: boolean;
    bytes: number;
    arabic_mode: string;
    unsupported_chars: number;
    test: PrinterTestState;
  }>('/api/v1/printer/test', { method: 'POST' });
}

export function confirmPrinterTest(printedOk: boolean) {
  return apiFetch<{ test: PrinterTestState }>('/api/v1/printer/test/confirm', {
    method: 'POST',
    body: JSON.stringify({ printed_ok: printedOk }),
  });
}

export interface WorkbookImportCounts {
  rows_read?: number;
  accepted?: number;
  quarantined?: number;
  deduped?: number;
  gtin_nulled?: number;
  demo_stock_rows?: number;
  rows_duplicate?: number;
  facts_conflicting?: number;
  facts_ready?: number;
  quarantine_by_reason?: Record<string, number>;
  already_imported?: boolean;
  batches?: string[];
}

export interface WorkbookImportJob {
  id: string;
  file_name: string;
  status: 'queued' | 'running' | 'succeeded' | 'already_imported' | 'failed';
  stage: string | null;
  counts: WorkbookImportCounts;
  batch_code: string | null;
  error_code: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string | null;
  retryable: boolean;
  started?: boolean;
}

/** Upload the pharmacy's workbook. The import runs on the device, so the screen polls. */
export function startWorkbookImport(file: File) {
  const form = new FormData();
  form.set('file', file);
  return apiFetch<WorkbookImportJob>('/api/v1/catalog/workbook-imports', {
    method: 'POST',
    body: form,
  });
}

export function getWorkbookImport(jobId: string) {
  return apiFetch<WorkbookImportJob>(`/api/v1/catalog/workbook-imports/${jobId}`);
}

export function retryWorkbookImport(jobId: string) {
  return apiFetch<WorkbookImportJob>(`/api/v1/catalog/workbook-imports/${jobId}/retry`, {
    method: 'POST',
  });
}

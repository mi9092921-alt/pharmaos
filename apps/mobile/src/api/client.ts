/**
 * The ONE HTTP client for the app (plan §7.2).
 *
 * Bearer only — the mobile API refuses the web cookie. Base URL and token live in
 * SecureStore; nothing sensitive ever touches AsyncStorage.
 */
import * as SecureStore from 'expo-secure-store';

const BASE_URL_KEY = 'pharmaos.baseUrl';
const TOKEN_KEY = 'pharmaos.accessToken';

export class ApiFailure extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
    readonly details?: unknown,
  ) {
    super(code);
  }
}

export async function setSession(baseUrl: string, accessToken: string): Promise<void> {
  await SecureStore.setItemAsync(BASE_URL_KEY, baseUrl);
  await SecureStore.setItemAsync(TOKEN_KEY, accessToken);
}

export async function clearSession(): Promise<void> {
  await SecureStore.deleteItemAsync(TOKEN_KEY);
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const baseUrl = await SecureStore.getItemAsync(BASE_URL_KEY);
  const token = await SecureStore.getItemAsync(TOKEN_KEY);
  if (!baseUrl || !token) throw new ApiFailure('E-AUTH-001', 401);

  let res: Response;
  try {
    res = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        'Cache-Control': 'no-store',
        Authorization: `Bearer ${token}`,
        ...(init.headers ?? {}),
      },
    });
  } catch {
    // The LAN dropped or the host is unreachable. §9 keeps showing what is
    // already in memory and says so; a server error code here would be a lie.
    throw new ApiFailure('E-NET-001', 0);
  }

  const body = (await res.json().catch(() => ({
    success: false as const,
    error: { code: 'E-SYS-001', message: 'unreadable response', details: undefined },
  }))) as
    | { success: true; data: T }
    | { success: false; error: { code: string; message: string; details?: unknown } };
  if (!res.ok || body.success === false) {
    const error = body.success === false ? body.error : { code: 'E-SYS-001', details: undefined };
    throw new ApiFailure(error.code, res.status, error.details);
  }
  return body.data;
}

export interface BranchRef {
  branch_id?: string;
}

function qs(params: Record<string, string | number | undefined>): string {
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== '')
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  return parts.length ? `?${parts.join('&')}` : '';
}

export const api = {
  dashboard: (b: BranchRef) =>
    call<import('./types').Dashboard>(`/api/v1/mobile/dashboard${qs({ branch_id: b.branch_id })}`),
  overview: (b: BranchRef) =>
    call<import('./types').Overview>(`/api/v1/mobile/overview${qs({ branch_id: b.branch_id })}`),
  alerts: (b: BranchRef & { status?: string; severity?: string; limit?: number; skip?: number }) =>
    call<import('./types').Page<import('./types').AlertItem>>(
      `/api/v1/mobile/alerts${qs({ branch_id: b.branch_id, status: b.status, severity: b.severity, limit: b.limit, skip: b.skip })}`,
    ),
  alertsSummary: (b: BranchRef) =>
    call<{ by_severity: Record<string, number>; by_status: Record<string, number> }>(
      `/api/v1/mobile/alerts/summary${qs({ branch_id: b.branch_id })}`,
    ),
  expiry: (b: BranchRef & { bucket?: string; days?: number; limit?: number; skip?: number }) =>
    call<import('./types').Page<import('./types').ExpiryItem>>(
      `/api/v1/mobile/expiry${qs({ branch_id: b.branch_id, bucket: b.bucket, days: b.days, limit: b.limit, skip: b.skip })}`,
    ),
  inventory: (b: BranchRef & { status?: string; q?: string; limit?: number; skip?: number }) =>
    call<import('./types').Page<import('./types').InventoryItem>>(
      `/api/v1/mobile/inventory${qs({ branch_id: b.branch_id, status: b.status, q: b.q, limit: b.limit, skip: b.skip })}`,
    ),
  shortages: (b: BranchRef & { severity?: string; q?: string; limit?: number; skip?: number }) =>
    call<import('./types').Page<import('./types').ShortageItem>>(
      `/api/v1/mobile/shortages${qs({ branch_id: b.branch_id, severity: b.severity, q: b.q, limit: b.limit, skip: b.skip })}`,
    ),
  substitutes: (b: BranchRef & { shortageId: string }) =>
    call<{ items: import('./types').Substitute[] }>(
      `/api/v1/mobile/shortages/${b.shortageId}/substitutes${qs({ branch_id: b.branch_id })}`,
    ),
  notifications: (b: BranchRef & { limit?: number; skip?: number }) =>
    call<import('./types').Page<import('./types').NotificationItem>>(
      `/api/v1/mobile/notifications${qs({ branch_id: b.branch_id, limit: b.limit, skip: b.skip })}`,
    ),
  unreadCount: (b: BranchRef) =>
    call<{ count: number }>(
      `/api/v1/mobile/notifications/unread-count${qs({ branch_id: b.branch_id })}`,
    ),
  barcode: (body: { barcode: string; branch_id?: string }) =>
    call<import('./types').BarcodeCard>('/api/v1/mobile/barcode/lookup', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};

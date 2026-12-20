/**
 * Pairing client (plan §5.2). Deliberately standalone: pairing happens before
 * any token exists, so it cannot go through the authenticated client.
 */
export type PairCompleteBody = {
  pair_code: string;
  public_key: string;
  status_token: string;
  client_attempt_id: string;
  platform?: string;
  model?: string;
};

export type PairStatus = {
  state: 'pending' | 'approved' | 'rejected' | 'expired';
  verification_code?: string;
  device_id?: string;
};

export function apiBase(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, '')}${path}`;
}

async function post<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const json = (await res.json()) as { success: boolean; data?: T; error?: { code: string } };
  if (!res.ok || !json.success) {
    throw new Error(json.error?.code ?? `HTTP ${res.status}`);
  }
  return json.data as T;
}

export function completePairing(baseUrl: string, body: PairCompleteBody) {
  return post<{ device_id: string; state: PairStatus['state'] }>(
    apiBase(baseUrl, '/api/v1/mobile/pair/complete'),
    body,
  );
}

export function fetchPairStatus(baseUrl: string, statusToken: string) {
  return post<PairStatus>(apiBase(baseUrl, '/api/v1/mobile/pair/status'), {
    status_token: statusToken,
  });
}

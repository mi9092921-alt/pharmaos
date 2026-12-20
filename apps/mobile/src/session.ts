/**
 * Device session (plan §5.1, §5.5): pairing gives the device id, sign-in gives
 * the tokens. The refresh token lives in SecureStore; the access token is the
 * one the HTTP client sends. Nothing is cached across a sign-out.
 */
import * as SecureStore from 'expo-secure-store';

import { clearSession, setSession } from './api/client';
import { clearQueryCache } from './cache';
import { deviceKey } from './device/keystore';

const BASE_URL_KEY = 'pharmaos.baseUrl';
const DEVICE_ID_KEY = 'pharmaos.deviceId';
const REFRESH_KEY = 'pharmaos.refreshToken';
const USER_KEY = 'pharmaos.username';
const BRANCH_KEY = 'pharmaos.branchId';

export type Paired = { baseUrl: string; deviceId: string };

async function post<T>(baseUrl: string, path: string, body: unknown): Promise<T> {
  const res = await fetch(`${baseUrl.replace(/\/+$/, '')}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const json = (await res.json()) as
    | { success: true; data: T }
    | { success: false; error: { code: string } };
  if (!res.ok || json.success === false) {
    throw new Error(json.success === false ? json.error.code : `HTTP ${res.status}`);
  }
  return json.data;
}

export async function loadPaired(): Promise<Paired | null> {
  const [baseUrl, deviceId] = await Promise.all([
    SecureStore.getItemAsync(BASE_URL_KEY),
    SecureStore.getItemAsync(DEVICE_ID_KEY),
  ]);
  return baseUrl && deviceId ? { baseUrl, deviceId } : null;
}

export async function savePaired(baseUrl: string, deviceId: string): Promise<void> {
  await SecureStore.setItemAsync(BASE_URL_KEY, baseUrl);
  await SecureStore.setItemAsync(DEVICE_ID_KEY, deviceId);
}

/**
 * Sign in with the Keystore key: nonce -> signature -> tokens.
 *
 * A different username on this device is a user switch (§5.7): everything the
 * previous user loaded is dropped before the new session exists, so no screen
 * can show one user's pharmacy data under another's login.
 */
export async function signIn(username: string, password: string): Promise<void> {
  const previous = await SecureStore.getItemAsync(USER_KEY);
  if (previous && previous !== username) await clearLocalState();
  const paired = await loadPaired();
  if (!paired) throw new Error('E-MOB-008');
  const key = deviceKey();
  if (!key) throw new Error('E-MOB-002');
  const thumbprint = key.thumbprint();
  const { nonce } = await post<{ nonce: string }>(paired.baseUrl, '/api/v1/auth/mobile/nonce', {
    purpose: 'login',
    key_thumbprint: thumbprint,
    context_id: paired.deviceId,
  });
  const tokens = await post<{ access_token: string; refresh_token: string }>(
    paired.baseUrl,
    '/api/v1/auth/mobile/login',
    {
      username,
      password,
      device_id: paired.deviceId,
      nonce,
      signature: key.sign(nonce),
      app_version: '0.1.0',
    },
  );
  await SecureStore.setItemAsync(REFRESH_KEY, tokens.refresh_token);
  await SecureStore.setItemAsync(USER_KEY, username);
  await setSession(paired.baseUrl, tokens.access_token);
}

/**
 * Silent renewal (plan §5.5): rotate the refresh token and swap in the new
 * access token. Returns false when the server refuses — the caller then clears
 * everything and asks for a sign-in, which is what `E-MOB-001` means.
 */
export async function refreshSession(): Promise<boolean> {
  const paired = await loadPaired();
  const refresh = await SecureStore.getItemAsync(REFRESH_KEY);
  if (!paired || !refresh) return false;
  try {
    const tokens = await post<{ access_token: string; refresh_token: string }>(
      paired.baseUrl,
      '/api/v1/auth/mobile/refresh',
      { refresh_token: refresh, device_id: paired.deviceId },
    );
    await SecureStore.setItemAsync(REFRESH_KEY, tokens.refresh_token);
    await setSession(paired.baseUrl, tokens.access_token);
    return true;
  } catch {
    return false;
  }
}

/**
 * Everything this device remembers, gone (§5.7): cached rows, tokens, the
 * remembered user and the chosen branch. The pinned root certificate stays —
 * it is a public certificate, not a secret, and keeping it means re-pairing
 * does not need a new QR scan; a factory reset clears it.
 */
export async function clearLocalState(): Promise<void> {
  clearQueryCache();
  await SecureStore.deleteItemAsync(REFRESH_KEY);
  await SecureStore.deleteItemAsync(USER_KEY);
  await SecureStore.deleteItemAsync(BRANCH_KEY);
  await clearSession();
}

/**
 * Re-approval after a restore (plan §5.4): the desktop shows six digits, the
 * phone echoes them back signed with its own key. No session exists yet — the
 * device is parked precisely because its old one was revoked.
 */
export async function confirmReapproval(code: string): Promise<void> {
  const paired = await loadPaired();
  if (!paired) throw new Error('E-MOB-008');
  const key = deviceKey();
  if (!key) throw new Error('E-MOB-002');
  const { nonce } = await post<{ nonce: string }>(paired.baseUrl, '/api/v1/auth/mobile/nonce', {
    purpose: 'reapprove',
    key_thumbprint: key.thumbprint(),
    context_id: paired.deviceId,
  });
  await post(paired.baseUrl, '/api/v1/mobile/device/reapprove', {
    device_id: paired.deviceId,
    code,
    nonce,
    signature: key.sign(nonce),
  });
}

export async function signOut(): Promise<void> {
  const paired = await loadPaired();
  const refresh = await SecureStore.getItemAsync(REFRESH_KEY);
  if (paired && refresh) {
    try {
      await post(paired.baseUrl, '/api/v1/auth/mobile/logout', {
        refresh_token: refresh,
        device_id: paired.deviceId,
      });
    } catch {
      // a logout that cannot reach the server still clears this device
    }
  }
  await clearLocalState();
}

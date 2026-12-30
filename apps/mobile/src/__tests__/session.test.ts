const mockStore = new Map<string, string>();
const mockKey = {
  ensureKey: jest.fn(() => true),
  hasKey: jest.fn(() => true),
  publicKeySpki: jest.fn(() => 'spki'),
  thumbprint: jest.fn(() => 'thumb-1'),
  sign: jest.fn((msg: string) => `sig:${msg}`),
  deleteKey: jest.fn(),
  installRoot: jest.fn(() => true),
};

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async (key: string) => mockStore.get(key) ?? null),
  setItemAsync: jest.fn(async (key: string, value: string) => {
    mockStore.set(key, value);
  }),
  deleteItemAsync: jest.fn(async (key: string) => {
    mockStore.delete(key);
  }),
}));

jest.mock('../device/keystore', () => ({
  deviceKey: () => mockKey,
  deviceKeyAvailable: () => true,
}));

import { clearQueryCache, queryClient } from '../cache';
import { clearLocalState, refreshSession, savePaired, signIn, signOut } from '../session';

describe('mobile session and wipe invariants', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    mockStore.clear();
    clearQueryCache();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('wipes query cache, tokens, user, and branch on clearLocalState', async () => {
    queryClient.setQueryData(['dashboard', 'b1'], { total: 100 });
    mockStore.set('pharmaos.refreshToken', 'r1');
    mockStore.set('pharmaos.accessToken', 'a1');
    mockStore.set('pharmaos.username', 'pharmacist');
    mockStore.set('pharmaos.branchId', 'b1');
    mockStore.set('pharmaos.baseUrl', 'https://192.168.1.10:8443');

    await clearLocalState();

    expect(queryClient.getQueryData(['dashboard', 'b1'])).toBeUndefined();
    expect(mockStore.has('pharmaos.refreshToken')).toBe(false);
    expect(mockStore.has('pharmaos.accessToken')).toBe(false);
    expect(mockStore.has('pharmaos.username')).toBe(false);
    expect(mockStore.has('pharmaos.branchId')).toBe(false);
    expect(mockStore.get('pharmaos.baseUrl')).toBe('https://192.168.1.10:8443');
  });

  it('wipes previous user cache before signing in as a different user', async () => {
    await savePaired('https://192.168.1.10:8443', 'dev-1');
    mockStore.set('pharmaos.username', 'alice');
    mockStore.set('pharmaos.branchId', 'branch-alice');
    queryClient.setQueryData(['inventory', 'branch-alice'], [{ id: 1 }]);

    global.fetch = jest
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ success: true, data: { nonce: 'n-123' } }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          success: true,
          data: { access_token: 'acc-bob', refresh_token: 'ref-bob' },
        }),
      }) as unknown as typeof fetch;

    await signIn('bob', 'secret');

    expect(queryClient.getQueryData(['inventory', 'branch-alice'])).toBeUndefined();
    expect(mockStore.has('pharmaos.branchId')).toBe(false);
    expect(mockStore.get('pharmaos.username')).toBe('bob');
    expect(mockStore.get('pharmaos.accessToken')).toBe('acc-bob');
    expect(mockStore.get('pharmaos.refreshToken')).toBe('ref-bob');
  });

  it('rotates refresh and access tokens on refreshSession', async () => {
    await savePaired('https://192.168.1.10:8443', 'dev-1');
    mockStore.set('pharmaos.refreshToken', 'old-ref');

    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        success: true,
        data: { access_token: 'new-acc', refresh_token: 'new-ref' },
      }),
    }) as unknown as typeof fetch;

    await expect(refreshSession()).resolves.toBe(true);
    expect(mockStore.get('pharmaos.accessToken')).toBe('new-acc');
    expect(mockStore.get('pharmaos.refreshToken')).toBe('new-ref');
  });

  it('returns false when refreshSession cannot reach the server', async () => {
    await savePaired('https://192.168.1.10:8443', 'dev-1');
    mockStore.set('pharmaos.refreshToken', 'old-ref');
    global.fetch = jest.fn().mockRejectedValue(new Error('offline'));

    await expect(refreshSession()).resolves.toBe(false);
  });

  it('clears local state on signOut even when the server is unreachable', async () => {
    await savePaired('https://192.168.1.10:8443', 'dev-1');
    mockStore.set('pharmaos.refreshToken', 'r1');
    mockStore.set('pharmaos.accessToken', 'a1');
    queryClient.setQueryData(['alerts'], [{ id: 1 }]);
    global.fetch = jest.fn().mockRejectedValue(new Error('network down'));

    await signOut();

    expect(queryClient.getQueryData(['alerts'])).toBeUndefined();
    expect(mockStore.has('pharmaos.refreshToken')).toBe(false);
    expect(mockStore.has('pharmaos.accessToken')).toBe(false);
  });
});

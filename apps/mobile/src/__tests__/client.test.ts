const mockStore = new Map<string, string>();

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async (key: string) => mockStore.get(key) ?? null),
  setItemAsync: jest.fn(async (key: string, value: string) => {
    mockStore.set(key, value);
  }),
  deleteItemAsync: jest.fn(async (key: string) => {
    mockStore.delete(key);
  }),
}));

import { ApiFailure, api, clearSession, setSession } from '../api/client';

describe('mobile HTTP client', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    mockStore.clear();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('throws E-AUTH-001 when session is missing', async () => {
    await expect(api.dashboard({})).rejects.toMatchObject({
      code: 'E-AUTH-001',
      status: 401,
    });
  });

  it('sends Bearer token and Cache-Control: no-store with encoded branch query', async () => {
    await setSession('https://192.168.1.10:8443', 'access-123');
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: { cards: [] } }),
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    const data = await api.dashboard({ branch_id: 'branch 1' });
    expect(data).toEqual({ cards: [] });
    expect(fetchMock).toHaveBeenCalledWith(
      'https://192.168.1.10:8443/api/v1/mobile/dashboard?branch_id=branch%201',
      expect.objectContaining({
        headers: expect.objectContaining({
          Authorization: 'Bearer access-123',
          'Cache-Control': 'no-store',
          'Content-Type': 'application/json',
        }),
      }),
    );
  });

  it('maps network errors to E-NET-001', async () => {
    await setSession('https://192.168.1.10:8443', 'access-123');
    global.fetch = jest.fn().mockRejectedValue(new TypeError('Network request failed'));

    await expect(api.overview({})).rejects.toEqual(new ApiFailure('E-NET-001', 0));
  });

  it('preserves error code, status, and details from API envelopes', async () => {
    await setSession('https://192.168.1.10:8443', 'access-123');
    const details = { available_branches: [{ branch_id: 'b1', name: 'Main' }] };
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 409,
      json: async () => ({
        success: false,
        error: { code: 'E-MOB-006', message: 'pick branch', details },
      }),
    }) as unknown as typeof fetch;

    await expect(api.alerts({})).rejects.toMatchObject({
      code: 'E-MOB-006',
      status: 409,
      details,
    });
  });

  it('returns E-SYS-001 when response body is unreadable JSON', async () => {
    await setSession('https://192.168.1.10:8443', 'access-123');
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: async () => {
        throw new SyntaxError('invalid json');
      },
    }) as unknown as typeof fetch;

    await expect(api.unreadCount({})).rejects.toMatchObject({
      code: 'E-SYS-001',
      status: 502,
    });
  });

  it('removes access token on clearSession without losing baseUrl', async () => {
    await setSession('https://192.168.1.10:8443', 'access-123');
    await clearSession();
    expect(mockStore.get('pharmaos.baseUrl')).toBe('https://192.168.1.10:8443');
    expect(mockStore.has('pharmaos.accessToken')).toBe(false);
  });
});

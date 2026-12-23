import { apiBase, completePairing, fetchPairStatus } from '../api/pairing';

describe('pairing client', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('strips trailing slashes when building pairing URLs', () => {
    expect(apiBase('https://192.168.1.10:8443///', '/api/v1/mobile/pair/status')).toBe(
      'https://192.168.1.10:8443/api/v1/mobile/pair/status',
    );
  });

  it('posts completePairing and returns device_id and state', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: { device_id: 'dev-1', state: 'pending' } }),
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    const result = await completePairing('https://192.168.1.10:8443/', {
      pair_code: '123456',
      public_key: 'spki-base64',
      status_token: 'tok-1',
      client_attempt_id: 'att-1',
      platform: 'android',
    });

    expect(result).toEqual({ device_id: 'dev-1', state: 'pending' });
    expect(fetchMock).toHaveBeenCalledWith(
      'https://192.168.1.10:8443/api/v1/mobile/pair/complete',
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      }),
    );
  });

  it('throws the server error code when fetchPairStatus fails', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ success: false, error: { code: 'E-MOB-008' } }),
    }) as unknown as typeof fetch;

    await expect(fetchPairStatus('https://192.168.1.10:8443', 'expired-token')).rejects.toThrow(
      'E-MOB-008',
    );
  });
});

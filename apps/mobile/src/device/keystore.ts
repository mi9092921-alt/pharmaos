/**
 * Device key + trust anchor wrapper. On a build without the native module
 * (Expo Go, web, CI typecheck) every call reports unavailable instead of
 * pretending a key exists — pairing must fail loudly there.
 */
export type DeviceKeyApi = {
  ensureKey(): boolean;
  hasKey(): boolean;
  publicKeySpki(): string;
  thumbprint(): string;
  sign(message: string): string;
  deleteKey(): void;
  installRoot(rootPem: string): boolean;
};

let cached: DeviceKeyApi | null | undefined;

export function deviceKey(): DeviceKeyApi | null {
  if (cached !== undefined) return cached;
  try {
    cached = require('../../modules/pharmaos-device/src') as DeviceKeyApi;
  } catch {
    cached = null;
  }
  return cached;
}

export function deviceKeyAvailable(): boolean {
  return deviceKey() !== null;
}

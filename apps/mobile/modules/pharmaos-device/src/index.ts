import { requireNativeModule } from 'expo-modules-core';

/** The device key + trust anchor bridge. Present only in a real Android build. */
export type PharmaOsDeviceModule = {
  ensureKey(): boolean;
  hasKey(): boolean;
  publicKeySpki(): string;
  thumbprint(): string;
  sign(message: string): string;
  deleteKey(): void;
  installRoot(rootPem: string): boolean;
};

export default requireNativeModule<PharmaOsDeviceModule>('PharmaOsDevice');

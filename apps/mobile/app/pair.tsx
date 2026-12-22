import { useCallback, useState } from 'react';
import { ActivityIndicator, ScrollView, StyleSheet, Text, View } from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import * as Crypto from 'expo-crypto';

import { router } from 'expo-router';

import { completePairing, fetchPairStatus, type PairStatus } from '../src/api/pairing';
import { deviceKey, deviceKeyAvailable } from '../src/device/keystore';
import { t } from '../src/i18n';
import { savePaired } from '../src/session';

/**
 * Pairing (plan §5.2): scan the desktop QR, confirm the 6-digit code shown on
 * both screens, wait for the manager's approval. The QR carries the base URL,
 * the pair code, the root certificate and the root SPKI fingerprint.
 */
type QrPayload = {
  base_url: string;
  pair_code: string;
  root_pem: string;
  spki_sha256: string;
};

/** 32 random bytes, base64url without padding: the 43-char status token the
 *  phone owns for this pairing (plan §5.2). The desktop never sees it — the QR
 *  carries only the code, so a photographed QR is not a session. */
type ScannedPairing = QrPayload & { status_token: string };

function newStatusToken(): string {
  const bytes = Crypto.getRandomBytes(32);
  const b64 = btoa(String.fromCharCode(...bytes));
  return b64.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function parseQr(raw: string): QrPayload | null {
  try {
    const parsed = JSON.parse(raw) as Partial<QrPayload>;
    if (!parsed.base_url || !parsed.pair_code || !parsed.root_pem) return null;
    return parsed as QrPayload;
  } catch {
    return null;
  }
}

export default function PairScreen() {
  const [permission, requestPermission] = useCameraPermissions();
  const [scanned, setScanned] = useState<ScannedPairing | null>(null);
  const [status, setStatus] = useState<PairStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onScanned = useCallback(async ({ data }: { data: string }) => {
    const payload = parseQr(data);
    if (!payload) {
      setError(t('pair.invalid_qr'));
      return;
    }
    const key = deviceKey();
    if (!key) {
      setError(t('pair.no_key_module'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      key.ensureKey();
      key.installRoot(payload.root_pem);
      const publicKey = key.publicKeySpki();
      const statusToken = newStatusToken();
      setScanned({ ...payload, status_token: statusToken });
      const res = await completePairing(payload.base_url, {
        pair_code: payload.pair_code,
        public_key: publicKey,
        status_token: statusToken,
        client_attempt_id: Crypto.randomUUID(),
        platform: 'android',
      });
      setStatus({ state: res.state, device_id: res.device_id });
      await savePaired(payload.base_url, res.device_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : t('pair.failed'));
    } finally {
      setBusy(false);
    }
  }, []);

  const poll = useCallback(async () => {
    if (!scanned) return;
    setBusy(true);
    try {
      setStatus(await fetchPairStatus(scanned.base_url, scanned.status_token));
    } catch (e) {
      setError(e instanceof Error ? e.message : t('pair.poll_failed'));
    } finally {
      setBusy(false);
    }
  }, [scanned]);

  if (!permission)
    return (
      <View style={styles.center}>
        <ActivityIndicator />
      </View>
    );
  if (!permission.granted) {
    return (
      <View style={styles.center}>
        <Text style={styles.text}>{t('pair.camera_hint')}</Text>
        <Text style={styles.link} onPress={requestPermission}>
          {t('pair.allow_camera')}
        </Text>
      </View>
    );
  }

  return (
    <ScrollView contentContainerStyle={styles.center}>
      {!scanned ? (
        <CameraView
          style={styles.camera}
          barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
          onBarcodeScanned={busy ? undefined : onScanned}
        />
      ) : null}
      {!deviceKeyAvailable() ? <Text style={styles.warn}>{t('pair.no_key_banner')}</Text> : null}
      {status ? (
        <View style={styles.card}>
          <Text style={styles.text}>
            {t('pair.status')}: {status.state}
          </Text>
          {status.verification_code ? (
            <Text style={styles.code}>{status.verification_code}</Text>
          ) : null}
          <Text style={styles.link} onPress={poll}>
            {t('pair.refresh')}
          </Text>
          {status.state === 'approved' ? (
            <Text style={styles.link} onPress={() => router.replace('/login')}>
              {t('pair.continue')}
            </Text>
          ) : null}
        </View>
      ) : null}
      {error ? <Text style={styles.warn}>{error}</Text> : null}
      {busy ? <ActivityIndicator /> : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  center: { flexGrow: 1, alignItems: 'center', justifyContent: 'center', padding: 24, gap: 12 },
  camera: { width: '100%', aspectRatio: 1, borderRadius: 16, overflow: 'hidden' },
  card: { padding: 16, borderRadius: 12, backgroundColor: '#111827', gap: 8 },
  code: { fontSize: 32, letterSpacing: 6, color: '#f9fafb', textAlign: 'center' },
  text: { fontSize: 16, color: '#111827', textAlign: 'center' },
  link: { fontSize: 16, color: '#2563eb', textAlign: 'center' },
  warn: { fontSize: 14, color: '#b91c1c', textAlign: 'center' },
});

/** Root layout: RTL, Arabic, one QueryClient, in-memory cache only (D7). */
import { QueryClientProvider } from '@tanstack/react-query';
import { Stack, router, usePathname } from 'expo-router';
import * as SecureStore from 'expo-secure-store';
import { useEffect, useState } from 'react';
import { ActivityIndicator, I18nManager } from 'react-native';

import { hydrateBranch } from '../src/branch';
import { queryClient } from '../src/cache';
import { useFailureRouter } from '../src/failure-router';
import { t } from '../src/i18n';

I18nManager.allowRTL(true);
I18nManager.forceRTL(true);

/** Screens that exist before a session does; the gate must not bounce them. */
const PRE_SESSION = ['/login', '/pair', '/reapprove', '/pending', '/state'];

/** Gate: no device session means the app opens on sign-in, never on data. */
function Gate({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = useState(false);
  const pathname = usePathname();
  useEffect(() => {
    void hydrateBranch();
    SecureStore.getItemAsync('pharmaos.accessToken')
      .then((token) => {
        setReady(true);
        if (!token && !PRE_SESSION.includes(pathname)) router.replace('/login');
      })
      .catch(() => setReady(true));
    // once: the token is re-checked by the API on every request, not by the gate
  }, []);
  if (!ready) return <ActivityIndicator style={{ marginTop: 40 }} />;
  return <>{children}</>;
}

/** Applies the §5.6 error table to every failed query and mutation. */
function FailureRouter() {
  useFailureRouter();
  return null;
}

export default function RootLayout() {
  return (
    <QueryClientProvider client={queryClient}>
      <FailureRouter />
      <Gate>
        <Stack screenOptions={{ headerTitleAlign: 'center' }}>
          <Stack.Screen name="index" options={{ title: t('nav.dashboard') }} />
          <Stack.Screen name="alerts" options={{ title: t('nav.alerts') }} />
          <Stack.Screen name="inventory" options={{ title: t('nav.inventory') }} />
          <Stack.Screen name="expiry" options={{ title: t('nav.expiry') }} />
          <Stack.Screen name="shortages" options={{ title: t('nav.shortages') }} />
          <Stack.Screen name="shortage" options={{ title: t('shortage.title') }} />
          <Stack.Screen name="medication" options={{ title: t('med.title') }} />
          <Stack.Screen name="batch" options={{ title: t('batch.title') }} />
          <Stack.Screen name="notifications" options={{ title: t('nav.notifications') }} />
          <Stack.Screen name="barcode" options={{ title: t('nav.barcode') }} />
          <Stack.Screen name="settings" options={{ title: t('nav.settings') }} />
          <Stack.Screen
            name="login"
            options={{ title: t('nav.login'), headerBackVisible: false }}
          />
          <Stack.Screen name="pair" options={{ title: t('nav.pair') }} />
          <Stack.Screen name="reapprove" options={{ title: t('nav.reapprove') }} />
          <Stack.Screen name="pending" options={{ title: t('pending.title') }} />
          <Stack.Screen name="branch" options={{ title: t('branch.title') }} />
          <Stack.Screen name="state" options={{ title: t('nav.state') }} />
        </Stack>
      </Gate>
    </QueryClientProvider>
  );
}

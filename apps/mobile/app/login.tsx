import { Link, router } from 'expo-router';
import { useState } from 'react';
import { ActivityIndicator, ScrollView, Text, TextInput } from 'react-native';

import { t } from '../src/i18n';
import { loadPaired, signIn } from '../src/session';
import { styles } from '../src/ui';

export default function LoginScreen() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const paired = await loadPaired();
      if (!paired) {
        setError('اقترن الجهاز أولاً');
        return;
      }
      await signIn(username.trim(), password);
      router.replace('/');
    } catch (e) {
      const code = e instanceof Error ? e.message : '';
      // Each pre-session code has its own screen (§5.6): a restore parks the
      // device, an unapproved one waits, a dead pairing needs a new QR.
      if (code === 'E-MOB-009' || code === 'E-MOB-010') {
        router.replace('/reapprove');
        return;
      }
      if (code === 'E-MOB-003') {
        router.replace('/pending');
        return;
      }
      if (code === 'E-MOB-008' || code === 'E-MOB-004') {
        router.replace('/pair');
        return;
      }
      setError(code ? t(`err.${code}`) : 'فشل تسجيل الدخول');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Text style={styles.rowTitle}>تسجيل الدخول</Text>
      <TextInput
        style={input}
        value={username}
        onChangeText={setUsername}
        placeholder="اسم المستخدم"
        autoCapitalize="none"
        textContentType="username"
      />
      <TextInput
        style={input}
        value={password}
        onChangeText={setPassword}
        placeholder="كلمة المرور"
        secureTextEntry
        textContentType="password"
      />
      {busy ? (
        <ActivityIndicator />
      ) : (
        <Text style={styles.link} onPress={submit}>
          دخول
        </Text>
      )}
      {error ? <Text style={styles.warn}>{error}</Text> : null}
      <Link href="/pair" style={styles.link}>
        اقتران جهاز جديد
      </Link>
    </ScrollView>
  );
}

const input = {
  borderWidth: 1,
  borderColor: '#d1d5db',
  borderRadius: 10,
  padding: 12,
  fontSize: 16,
  textAlign: 'right' as const,
};

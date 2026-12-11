import { router } from 'expo-router';
import { useState } from 'react';
import { ActivityIndicator, ScrollView, Text, TextInput, View } from 'react-native';

import { confirmReapproval } from '../src/session';
import { styles } from '../src/ui';

/**
 * "A backup was restored — this device needs re-approval" (plan §5.4).
 *
 * The manager generates six digits on the desktop devices page; typing them here
 * re-approves the device without pairing again and without wiping app data.
 */
export default function ReapproveScreen() {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await confirmReapproval(code.trim());
      router.replace('/login');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'فشل إعادة الاعتماد');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Text style={styles.heading}>تمت استعادة نسخة احتياطية</Text>
      <Text style={styles.rowTitle}>
        يلزم إعادة اعتماد هذا الجهاز من سطح المكتب. اطلب من المدير توليد رمز من صفحة الأجهزة، ثم
        أدخله هنا.
      </Text>
      <TextInput
        style={input}
        value={code}
        onChangeText={setCode}
        keyboardType="number-pad"
        maxLength={6}
        placeholder="000000"
      />
      {busy ? (
        <ActivityIndicator />
      ) : (
        <Text style={styles.link} onPress={submit}>
          تأكيد
        </Text>
      )}
      {error ? <Text style={styles.warn}>{error}</Text> : null}
      <View style={{ height: 12 }} />
      <Text style={styles.link} onPress={() => router.replace('/login')}>
        رجوع إلى الدخول
      </Text>
    </ScrollView>
  );
}

const input = {
  borderWidth: 1,
  borderColor: '#d1d5db',
  borderRadius: 10,
  padding: 12,
  fontSize: 24,
  letterSpacing: 8,
  textAlign: 'center' as const,
  marginTop: 16,
};

import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { ScrollView, Text, View } from 'react-native';

import { useBranchId } from '../src/branch';
import { t } from '../src/i18n';
import { loadPaired, signOut, type Paired } from '../src/session';
import { styles } from '../src/ui';

export default function SettingsScreen() {
  const [paired, setPaired] = useState<Paired | null>(null);
  const branchId = useBranchId();
  useEffect(() => {
    loadPaired().then(setPaired);
  }, []);

  const out = async () => {
    await signOut();
    router.replace('/login');
  };

  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <View style={styles.row}>
        <Text style={styles.rowTitle}>{t('settings.server')}</Text>
        <Text style={styles.rowValue}>{paired?.baseUrl ?? '—'}</Text>
      </View>
      <View style={styles.row}>
        <Text style={styles.rowTitle}>{t('settings.device_id')}</Text>
        <Text style={styles.rowValue}>{paired?.deviceId ?? '—'}</Text>
      </View>
      <View style={styles.row}>
        <Text style={styles.rowTitle}>{t('settings.branch')}</Text>
        <Text style={styles.rowValue}>{branchId ?? '—'}</Text>
      </View>
      <Text
        style={styles.link}
        onPress={() => router.push({ pathname: '/branch', params: { branches: '[]' } })}
      >
        {t('branch.switch')}
      </Text>
      <Text style={styles.link} onPress={out}>
        {t('settings.sign_out')}
      </Text>
    </ScrollView>
  );
}

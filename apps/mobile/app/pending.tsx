/** `E-MOB-003`: paired, not yet approved by the manager (§5.2). */
import { router } from 'expo-router';
import { ScrollView, Text } from 'react-native';

import { t } from '../src/i18n';
import { styles } from '../src/ui';

export default function PendingScreen() {
  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Text style={styles.heading}>{t('pending.title')}</Text>
      <Text style={styles.rowTitle}>{t('pending.body')}</Text>
      <Text style={styles.link} onPress={() => router.replace('/login')}>
        {t('pending.continue')}
      </Text>
    </ScrollView>
  );
}

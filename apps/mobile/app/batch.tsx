/** Expiry batch detail: one batch, its date, what is left of it (§6.2). */
import { useLocalSearchParams } from 'expo-router';
import { ScrollView, Text } from 'react-native';

import { t } from '../src/i18n';
import { Row, styles } from '../src/ui';

type Batch = {
  batch_id: string;
  medication_name: string;
  expiry_date: string;
  days_left: number;
  quantity: string;
  bucket: 'expired' | 'critical' | 'warning';
};

function parse(raw?: string): Batch | null {
  if (!raw) return null;
  try {
    const b = JSON.parse(raw) as Batch;
    return b.batch_id ? b : null;
  } catch {
    return null;
  }
}

export default function BatchScreen() {
  const { batch } = useLocalSearchParams<{ batch?: string }>();
  const b = parse(batch);
  if (!b) {
    return (
      <ScrollView contentContainerStyle={styles.screen}>
        <Text style={styles.rowTitle}>{t('state.empty')}</Text>
      </ScrollView>
    );
  }
  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Text style={styles.heading}>{b.medication_name}</Text>
      <Row title={t('batch.expiry')} value={b.expiry_date} />
      <Row title={t('batch.days_left')} value={String(b.days_left)} />
      <Row title={t('batch.quantity')} value={b.quantity} />
      <Row title={t('batch.bucket')} value={t(`bucket.${b.bucket}`)} />
      {b.bucket === 'expired' ? <Text style={styles.warn}>{t('batch.not_sellable')}</Text> : null}
      <Text style={styles.badge}>{b.batch_id}</Text>
    </ScrollView>
  );
}

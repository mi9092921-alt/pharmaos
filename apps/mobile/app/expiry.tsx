/** Expiry buckets come from the server; the app never re-buckets. */
import { router } from 'expo-router';
import { FlatList, Text } from 'react-native';

import { useState } from 'react';

import { useExpiry } from '../src/api/queries';
import { t } from '../src/i18n';
import { Chips, DataState, label, LoadMore, Row, styles } from '../src/ui';

export default function ExpiryScreen() {
  const [bucket, setBucket] = useState<string | undefined>();
  const query = useExpiry(bucket);
  const { data, isPending, refetch } = query;
  return (
    <DataState query={query}>
      <Chips
        value={bucket}
        onChange={setBucket}
        options={[
          { value: 'expired', label: t('bucket.expired') },
          { value: 'critical', label: t('bucket.critical') },
          { value: 'warning', label: t('bucket.warning') },
        ]}
      />
      <FlatList
        contentContainerStyle={styles.screen}
        data={data?.items ?? []}
        onRefresh={refetch}
        refreshing={isPending}
        ListFooterComponent={<LoadMore query={query} />}
        keyExtractor={(item) => item.batch_id}
        ListEmptyComponent={<Text style={styles.rowTitle}>{t('state.empty')}</Text>}
        renderItem={({ item }) => (
          <Text
            onPress={() =>
              router.push({ pathname: '/batch', params: { batch: JSON.stringify(item) } })
            }
          >
            <Row
              title={item.medication_name}
              value={`${item.expiry_date} · ${item.days_left}${t('batch.days_short')} · ${label('bucket', item.bucket)}`}
            />
          </Text>
        )}
      />
    </DataState>
  );
}

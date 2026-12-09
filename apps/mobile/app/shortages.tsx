/** Shortages — the contract carries no customer name or phone (§6.2). */
import { router } from 'expo-router';
import { FlatList, Text } from 'react-native';

import { useShortages } from '../src/api/queries';
import { t } from '../src/i18n';
import { DataState, Row, styles } from '../src/ui';

export default function ShortagesScreen() {
  const query = useShortages();
  const { data, isPending, refetch } = query;
  return (
    <DataState query={query}>
      <FlatList
        contentContainerStyle={styles.screen}
        data={data?.items ?? []}
        onRefresh={refetch}
        refreshing={isPending}
        keyExtractor={(item) => item.shortage_id}
        ListEmptyComponent={<Text style={styles.rowTitle}>{t('state.empty')}</Text>}
        renderItem={({ item }) => (
          <Text
            onPress={() =>
              router.push({
                pathname: '/shortage',
                params: { shortageId: item.shortage_id, name: item.medication_name },
              })
            }
          >
            <Row
              title={item.medication_name}
              value={`${item.substitutes_count} ${t('shortage.substitutes')}`}
            />
          </Text>
        )}
      />
    </DataState>
  );
}

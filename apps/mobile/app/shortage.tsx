/**
 * Shortage detail: the substitutes the server offers for this item (§6.2).
 * Read-only, like everything in R1 — the pharmacist acts in the desktop app.
 */
import { useLocalSearchParams } from 'expo-router';
import { FlatList, Text } from 'react-native';

import { useSubstitutes } from '../src/api/queries';
import { t } from '../src/i18n';
import { DataState, Row, styles } from '../src/ui';

export default function ShortageScreen() {
  const { shortageId, name } = useLocalSearchParams<{ shortageId?: string; name?: string }>();
  const query = useSubstitutes(shortageId);
  const { data, isPending, refetch } = query;
  return (
    <DataState query={query}>
      <FlatList
        contentContainerStyle={styles.screen}
        data={data?.items ?? []}
        onRefresh={refetch}
        refreshing={isPending}
        keyExtractor={(item) => item.medication_id}
        ListHeaderComponent={name ? <Text style={styles.heading}>{name}</Text> : undefined}
        ListEmptyComponent={<Text style={styles.rowTitle}>{t('state.empty')}</Text>}
        renderItem={({ item }) => (
          <Row
            title={item.name}
            value={item.price ? `${item.stock} · ${item.price} ${t('currency.egp')}` : item.stock}
          />
        )}
      />
    </DataState>
  );
}

/** Inventory levels — valuation only appears when the server includes it. */
import { router } from 'expo-router';
import { FlatList, Text } from 'react-native';

import { useState } from 'react';

import { useInventory } from '../src/api/queries';
import { t } from '../src/i18n';
import { Chips, DataState, label, LoadMore, SearchBox, Row, styles } from '../src/ui';

export default function InventoryScreen() {
  const [status, setStatus] = useState<string | undefined>();
  const [q, setQ] = useState<string | undefined>();
  const query = useInventory(q, status);
  const { data, isPending, refetch } = query;
  return (
    <>
      <SearchBox onSearch={setQ} placeholder={t('search.placeholder')} />
      <DataState query={query}>
        <Chips
          value={status}
          onChange={setStatus}
          options={[
            { value: 'low', label: t('inv.low') },
            { value: 'out', label: t('inv.out') },
            { value: 'ok', label: t('inv.ok') },
          ]}
        />
        <FlatList
          contentContainerStyle={styles.screen}
          data={data?.items ?? []}
          onRefresh={refetch}
          refreshing={isPending}
          ListFooterComponent={<LoadMore query={query} />}
          keyExtractor={(item) => item.medication_id}
          ListEmptyComponent={<Text style={styles.rowTitle}>{t('state.empty')}</Text>}
          renderItem={({ item }) => (
            <Text
              onPress={() =>
                router.push({ pathname: '/medication', params: { item: JSON.stringify(item) } })
              }
            >
              <Row
                title={item.name}
                value={`${item.on_hand} · ${label('inv', item.status)}${item.valuation ? ` · ${item.valuation}` : ''}`}
              />
            </Text>
          )}
        />
      </DataState>
    </>
  );
}

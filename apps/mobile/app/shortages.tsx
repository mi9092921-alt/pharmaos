/** Shortages — the contract carries no customer name or phone (§6.2). */
import { router } from 'expo-router';
import { FlatList, Text } from 'react-native';

import { useShortages } from '../src/api/queries';
import { t } from '../src/i18n';
import { useState } from 'react';

import { Chips, DataState, LoadMore, Row, SearchBox, styles } from '../src/ui';

export default function ShortagesScreen() {
  const [q, setQ] = useState<string | undefined>();
  const [severity, setSeverity] = useState<string | undefined>();
  const query = useShortages(q, severity);
  const { data, isPending, refetch } = query;
  return (
    <>
      <SearchBox onSearch={setQ} placeholder={t('search.placeholder')} />
      <DataState query={query}>
        <Chips
          value={severity}
          onChange={setSeverity}
          options={[
            { value: 'critical', label: t('sev.critical') },
            { value: 'warning', label: t('sev.warning') },
            { value: 'info', label: t('sev.info') },
          ]}
        />
        <FlatList
          contentContainerStyle={styles.screen}
          data={data?.items ?? []}
          onRefresh={refetch}
          refreshing={isPending}
          ListFooterComponent={<LoadMore query={query} />}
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
    </>
  );
}

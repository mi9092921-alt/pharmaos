/** In-app notifications + unread count. */
import { FlatList, Text } from 'react-native';

import { useNotifications, useUnreadCount } from '../src/api/queries';
import { t } from '../src/i18n';
import { DataState, label, LoadMore, Row, styles } from '../src/ui';

export default function NotificationsScreen() {
  const query = useNotifications();
  const { data, isPending, refetch } = query;
  const unread = useUnreadCount();
  return (
    <DataState query={query}>
      <Text style={[styles.rowTitle, { padding: 16 }]}>
        {t('nav.notifications')} · {unread.data?.count ?? 0}
      </Text>
      <FlatList
        contentContainerStyle={styles.screen}
        data={data?.items ?? []}
        onRefresh={refetch}
        refreshing={isPending}
        ListFooterComponent={<LoadMore query={query} />}
        keyExtractor={(item) => item.id}
        ListEmptyComponent={<Text style={styles.rowTitle}>{t('state.empty')}</Text>}
        renderItem={({ item }) => (
          <Row title={t(item.title_key)} value={label('priority', item.priority)} />
        )}
      />
    </DataState>
  );
}

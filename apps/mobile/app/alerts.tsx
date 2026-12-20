/** Alerts list — read-only: no acknowledge/resolve in R1 (§3). */
import { FlatList, Text } from 'react-native';

import { useState } from 'react';

import { useAlerts, useAlertsSummary } from '../src/api/queries';
import { t } from '../src/i18n';
import { Chips, DataState, label, LoadMore, Row, styles } from '../src/ui';

export default function AlertsScreen() {
  const [severity, setSeverity] = useState<string | undefined>();
  const query = useAlerts({ severity });
  // Counts come from the server so the chips agree with the list underneath them.
  const summary = useAlertsSummary();
  const counts = summary.data?.by_severity ?? {};
  const { data, isPending, refetch } = query;
  return (
    <DataState query={query}>
      <Chips
        value={severity}
        onChange={setSeverity}
        options={[
          { value: 'critical', label: `${t('sev.critical')} ${counts.critical ?? 0}` },
          { value: 'warning', label: `${t('sev.warning')} ${counts.warning ?? 0}` },
          { value: 'info', label: `${t('sev.info')} ${counts.info ?? 0}` },
        ]}
      />
      <FlatList
        contentContainerStyle={styles.screen}
        data={data?.items ?? []}
        onRefresh={refetch}
        refreshing={isPending}
        ListFooterComponent={<LoadMore query={query} />}
        keyExtractor={(item) => item.id}
        ListEmptyComponent={<Text style={styles.rowTitle}>{t('state.empty')}</Text>}
        renderItem={({ item }) => (
          <Row
            title={t(item.message_key)}
            value={`${label('sev', item.severity)} · ${label('status', item.status)}`}
          />
        )}
      />
    </DataState>
  );
}

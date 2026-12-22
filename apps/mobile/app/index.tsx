/** Dashboard — cards are built server-side and already permission-filtered. */
import { Link } from 'expo-router';
import { ScrollView, Text, View } from 'react-native';

import { useDashboard, useOverview } from '../src/api/queries';
import { t } from '../src/i18n';
import { DataState, styles } from '../src/ui';

const NAV: {
  href:
    | '/alerts'
    | '/inventory'
    | '/expiry'
    | '/shortages'
    | '/notifications'
    | '/barcode'
    | '/settings';
  key: string;
}[] = [
  { href: '/alerts', key: 'nav.alerts' },
  { href: '/inventory', key: 'nav.inventory' },
  { href: '/expiry', key: 'nav.expiry' },
  { href: '/shortages', key: 'nav.shortages' },
  { href: '/notifications', key: 'nav.notifications' },
  { href: '/barcode', key: 'nav.barcode' },
  { href: '/settings', key: 'nav.settings' },
];

export default function DashboardScreen() {
  const query = useDashboard();
  const overview = useOverview();
  return (
    <DataState query={query}>
      <ScrollView contentContainerStyle={styles.screen}>
        {query.data?.cards.map((card) => (
          <View key={card.key} style={styles.row}>
            <Text style={styles.rowTitle}>{t(card.title_key)}</Text>
            <Text style={styles.rowValue}>
              {String(card.value)} {card.unit === 'EGP' ? t('currency.egp') : ''}
            </Text>
          </View>
        ))}
        {overview.data ? (
          <View style={styles.row}>
            <Text style={styles.rowTitle}>{t('overview.counts')}</Text>
            <Text style={styles.rowValue}>
              {`${t('nav.alerts')} ${overview.data.alerts_open} · ${t('nav.expiry')} ${overview.data.expiring_soon} · ${t('inv.low')} ${overview.data.low_stock} · ${t('nav.shortages')} ${overview.data.shortages_open}`}
            </Text>
          </View>
        ) : null}
        {NAV.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            style={{ paddingVertical: 12, textAlign: 'right' }}
          >
            {t(item.key)}
          </Link>
        ))}
      </ScrollView>
    </DataState>
  );
}

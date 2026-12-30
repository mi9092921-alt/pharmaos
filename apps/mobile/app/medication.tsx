/**
 * Medication detail. There is no per-medication route in R1 (§6.2 keeps the
 * mobile surface to eleven reads), so the row carries its own data here and,
 * when it arrives from the barcode screen with only an id, it resolves through
 * the inventory search instead of inventing a route.
 */
import { useLocalSearchParams } from 'expo-router';
import { ScrollView, Text } from 'react-native';

import { useInventory } from '../src/api/queries';
import { t } from '../src/i18n';
import { DataState, Row, styles } from '../src/ui';

type Item = {
  medication_id: string;
  name: string;
  on_hand: string;
  reorder_point: string | null;
  is_low_stock: boolean;
  status: 'low' | 'out' | 'ok';
  valuation?: string;
};

function parse(raw?: string): Item | null {
  if (!raw) return null;
  try {
    const item = JSON.parse(raw) as Item;
    return item.medication_id ? item : null;
  } catch {
    return null;
  }
}

export default function MedicationScreen() {
  const { item, medicationId, name } = useLocalSearchParams<{
    item?: string;
    medicationId?: string;
    name?: string;
  }>();
  const direct = parse(item);
  const id = direct?.medication_id ?? medicationId;
  const search = useInventory(direct ? undefined : (name ?? undefined));
  const found = direct ?? (search.data?.items ?? []).find((i) => i.medication_id === id) ?? null;

  // Only wait on the search when there was no row to render.
  if (!direct) {
    return (
      <DataState query={search}>
        <Body found={found} fallbackName={name} />
      </DataState>
    );
  }
  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Body found={found} fallbackName={name} />
    </ScrollView>
  );
}

function Body({ found, fallbackName }: { found: Item | null; fallbackName?: string }) {
  if (!found) {
    return <Text style={styles.rowTitle}>{fallbackName ?? t('state.empty')}</Text>;
  }
  return (
    <>
      <Text style={styles.heading}>{found.name}</Text>
      <Row title={t('med.on_hand')} value={found.on_hand} />
      <Row title={t('med.reorder')} value={found.reorder_point ?? '—'} />
      <Row title={t('med.status')} value={t(`inv.${found.status}`)} />
      {found.is_low_stock ? <Text style={styles.warn}>{t('inv.low')}</Text> : null}
      {found.valuation ? (
        <Row title={t('med.valuation')} value={`${found.valuation} ${t('currency.egp')}`} />
      ) : null}
      <Text style={styles.badge}>{found.medication_id}</Text>
    </>
  );
}

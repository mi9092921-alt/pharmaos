/** Barcode → item card. No cart, no sale; the code is never logged (§12.4 #5). */
import { router } from 'expo-router';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { useState } from 'react';
import { Button, Text, View } from 'react-native';

import { useBarcodeLookup } from '../src/api/queries';
import { t } from '../src/i18n';
import { ErrorText, Row, styles } from '../src/ui';

export default function BarcodeScreen() {
  const [permission, requestPermission] = useCameraPermissions();
  const [scanned, setScanned] = useState<string | null>(null);
  const lookup = useBarcodeLookup();

  if (!permission?.granted) {
    return (
      <View style={styles.screen}>
        <Button title={t('barcode.scan')} onPress={requestPermission} />
      </View>
    );
  }
  const card = lookup.data;
  return (
    <View style={styles.screen}>
      {scanned === null ? (
        <CameraView
          style={{ flex: 1 }}
          barcodeScannerSettings={{ barcodeTypes: ['ean13', 'ean8', 'code128'] }}
          onBarcodeScanned={({ data }) => {
            setScanned(data);
            lookup.mutate({ barcode: data });
          }}
        />
      ) : (
        <>
          <ErrorText code={(lookup.error as { code?: string } | null)?.code} />
          {card && (
            <>
              <Text style={styles.heading}>
                {card.names.trade_name_ar ?? card.names.trade_name}
              </Text>
              <Row title={t('barcode.sellable')} value={card.sellable_stock} />
              <Row title={t('barcode.nearest')} value={card.nearest_expiry ?? '—'} />
              <Row title={t('barcode.shelf')} value={card.shelf_location ?? '—'} />
              <Row
                title={t('barcode.price')}
                value={card.selling_price ? `${card.selling_price} ${t('currency.egp')}` : '—'}
              />
              <Row title={t('barcode.batches')} value={String(card.expiring_batches_count)} />
              {card.packaging.length > 0 ? (
                <Row
                  title={t('barcode.packaging')}
                  value={card.packaging.map((p) => p.name_ar).join(' · ')}
                />
              ) : null}
              {card.requires_prescription ? (
                <Text style={styles.warn}>{t('barcode.rx')}</Text>
              ) : null}
              {card.controlled_substance ? (
                <Text style={styles.warn}>{t('barcode.controlled')}</Text>
              ) : null}
              {card.is_low_stock ? <Text style={styles.warn}>{t('inv.low')}</Text> : null}
              {card.expired_line && <Text style={styles.error}>{t('barcode.expired')}</Text>}
              <Text
                style={styles.link}
                onPress={() =>
                  router.push({
                    pathname: '/medication',
                    params: {
                      medicationId: card.identity.medication_id,
                      name: card.names.trade_name_ar ?? card.names.trade_name,
                    },
                  })
                }
              >
                {t('barcode.open_stock')}
              </Text>
            </>
          )}
          <Button
            title={t('state.retry')}
            onPress={() => {
              setScanned(null);
              lookup.reset();
            }}
          />
        </>
      )}
    </View>
  );
}

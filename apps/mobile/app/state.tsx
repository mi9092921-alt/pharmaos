/**
 * The state screen for the codes that need words, not a form (plan §5.6).
 * One screen, driven by the same table the failure router uses, so a code can
 * never mean one thing here and another thing when it is routed automatically.
 */
import { router, useLocalSearchParams } from 'expo-router';
import { ScrollView, Text } from 'react-native';

import { planFor } from '../src/errors';
import { t } from '../src/i18n';
import { styles } from '../src/ui';

export default function StateScreen() {
  const { code } = useLocalSearchParams<{ code?: string }>();
  const plan = planFor(code);

  const act = () => {
    if (!plan) return;
    if (plan.action === 'repair' || plan.action === 'pairing') {
      router.replace('/pair');
    } else if (plan.action === 'reapprove' || plan.action === 'reapprove_code') {
      router.replace('/reapprove');
    } else if (plan.action === 'wait_approval') {
      router.replace('/pending');
    } else {
      router.replace('/login');
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Text style={styles.heading}>{t(plan?.titleKey ?? 'err.default')}</Text>
      <Text style={styles.rowTitle}>{t(plan?.bodyKey ?? 'err.default')}</Text>
      {plan?.buttonKey ? (
        <Text style={styles.link} onPress={act}>
          {t(plan.buttonKey)}
        </Text>
      ) : null}
    </ScrollView>
  );
}

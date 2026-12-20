/**
 * `E-MOB-006`: the user works in more than one branch, so the server refuses to
 * guess. The list comes in the error's `details.available_branches`, already
 * limited to the branches this user may see (§6.2) — no extra route needed.
 */
import { router, useLocalSearchParams } from 'expo-router';
import { ScrollView, Text } from 'react-native';

import { setBranch } from '../src/branch';
import { queryClient } from '../src/cache';
import { branchesFrom } from '../src/errors';
import { t } from '../src/i18n';
import { styles } from '../src/ui';

export default function BranchScreen() {
  const { branches } = useLocalSearchParams<{ branches?: string }>();
  let list = branchesFrom({ available_branches: safeParse(branches) });

  const choose = async (id: string) => {
    await setBranch(id);
    // Cached rows belong to the branch that loaded them.
    queryClient.clear();
    router.replace('/');
  };

  return (
    <ScrollView contentContainerStyle={styles.screen}>
      <Text style={styles.heading}>{t('branch.title')}</Text>
      <Text style={styles.rowTitle}>{t('branch.body')}</Text>
      {list.length === 0 ? <Text style={styles.warn}>{t('branch.empty')}</Text> : null}
      {list.map((b) => (
        <Text key={b.branch_id} style={styles.link} onPress={() => choose(b.branch_id)}>
          {b.name || b.branch_id}
        </Text>
      ))}
    </ScrollView>
  );
}

function safeParse(raw?: string): unknown {
  if (!raw) return [];
  try {
    return JSON.parse(raw);
  } catch {
    return [];
  }
}

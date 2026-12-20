/** Small shared pieces: stale badge, offline banner, error text, list scaffolding (plan §9). */
import { useEffect, useState } from 'react';
import { ActivityIndicator, StyleSheet, Text, TextInput, View } from 'react-native';

import { isOffline, planFor } from './errors';
import { t } from './i18n';

export const STALE_MS = 60_000;

/**
 * Search box that reports the typed text after the user pauses. It lives OUTSIDE DataState on
 * purpose: a new query key puts the list back into its loading state, and a box inside it would
 * unmount and drop the keyboard on every keystroke.
 */
/** Footer for paged lists: shows only while the server says more rows exist. */
export function LoadMore({
  query,
}: {
  query: {
    data?: { has_more?: boolean };
    fetchNextPage?: () => unknown;
    isFetchingNextPage?: boolean;
  };
}) {
  if (!query.data?.has_more) return null;
  if (query.isFetchingNextPage) return <ActivityIndicator style={{ margin: 16 }} />;
  return (
    <Text
      style={[styles.link, { textAlign: 'center', padding: 16 }]}
      onPress={() => query.fetchNextPage?.()}
    >
      {t('list.load_more')}
    </Text>
  );
}

/** Arabic label for a server enum value; an unknown value shows as-is rather than as a key. */
export function label(prefix: string, value: string): string {
  const key = `${prefix}.${value}`;
  const text = t(key);
  return text === key ? value : text;
}

export function SearchBox({
  onSearch,
  placeholder,
}: {
  onSearch: (q?: string) => void;
  placeholder: string;
}) {
  const [text, setText] = useState('');
  useEffect(() => {
    const id = setTimeout(() => {
      const q = text.trim();
      onSearch(q.length > 0 ? q : undefined);
    }, 350);
    return () => clearTimeout(id);
  }, [text, onSearch]);
  return (
    <TextInput
      value={text}
      onChangeText={setText}
      placeholder={placeholder}
      autoCorrect={false}
      autoCapitalize="none"
      returnKeyType="search"
      style={styles.search}
    />
  );
}

function clock(ts: number): string {
  return new Date(ts).toLocaleTimeString('ar-EG', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

function age(ts: number): string {
  const mins = Math.max(0, Math.round((Date.now() - ts) / 60_000));
  if (mins < 1) return t('state.just_now');
  return t('state.minutes_ago').replace('{n}', String(mins));
}

/** Last-fetch time, plus the over-60s stale marker the plan requires (§9). */
export function StaleBadge({ fetchedAt }: { fetchedAt?: number }) {
  if (!fetchedAt) return null;
  const stale = Date.now() - fetchedAt > STALE_MS;
  return (
    <Text style={[styles.badge, stale && styles.stale]}>
      {stale ? t('state.stale') : t('state.updated')} · {clock(fetchedAt)}
      {stale ? ` · ${age(fetchedAt)}` : ''}
    </Text>
  );
}

/** Shown above cached data when the last request failed for want of a network. */
export function OfflineBanner({ fetchedAt }: { fetchedAt?: number }) {
  return (
    <View style={styles.banner}>
      <Text style={styles.bannerText}>{t('state.offline')}</Text>
      {fetchedAt ? (
        <Text style={styles.bannerMeta}>{`${t('state.last_fetch')} ${clock(fetchedAt)}`}</Text>
      ) : null}
    </View>
  );
}

export function ErrorText({ code }: { code?: string }) {
  if (!code) return null;
  return <Text style={styles.error}>{t(`err.${code}`)}</Text>;
}

type QueryLike = {
  isPending: boolean;
  error: unknown;
  data: unknown;
  dataUpdatedAt: number;
  refetch?: () => void;
};

/**
 * The one data-state view every screen uses: spinner, offline-or-error state
 * with the last attempt time, otherwise the cached content with its stale badge.
 * Rendering cached rows while offline is deliberate (§9); hiding them behind an
 * error would make the app useless exactly when the pharmacy LAN is down.
 */
export function DataState({ query, children }: { query: QueryLike; children: React.ReactNode }) {
  const code = (query.error as { code?: string } | null | undefined)?.code;
  const plan = planFor(code);

  if (query.isPending && !query.data) {
    return <ActivityIndicator style={{ marginTop: 40 }} />;
  }

  if (query.error && !query.data) {
    return (
      <View style={styles.screen}>
        <Text style={styles.heading}>
          {isOffline(code) ? t('state.offline_title') : t(plan?.titleKey ?? 'err.default')}
        </Text>
        <Text style={styles.rowTitle}>
          {isOffline(code) ? t('state.offline_body') : t(plan?.bodyKey ?? 'err.default')}
        </Text>
        {query.dataUpdatedAt ? (
          <Text
            style={styles.badge}
          >{`${t('state.last_fetch')} ${clock(query.dataUpdatedAt)}`}</Text>
        ) : null}
        {query.refetch ? (
          <Text style={styles.link} onPress={() => query.refetch?.()}>
            {t('state.retry')}
          </Text>
        ) : null}
      </View>
    );
  }

  return (
    <View style={{ flex: 1 }}>
      {isOffline(code) ? <OfflineBanner fetchedAt={query.dataUpdatedAt} /> : null}
      <StaleBadge fetchedAt={query.dataUpdatedAt} />
      {children}
    </View>
  );
}

/** A row of filter chips. Selecting the active one clears the filter. */
export function Chips({
  options,
  value,
  onChange,
}: {
  options: { value: string; label: string }[];
  value?: string;
  onChange: (next?: string) => void;
}) {
  return (
    <View style={styles.chips}>
      {options.map((o) => {
        const active = o.value === value;
        return (
          <Text
            key={o.value}
            onPress={() => onChange(active ? undefined : o.value)}
            style={[styles.chip, active && styles.chipActive]}
          >
            {o.label}
          </Text>
        );
      })}
    </View>
  );
}

export function Row({ title, value }: { title: string; value: string }) {
  return (
    <View style={styles.row}>
      <Text style={styles.rowTitle}>{title}</Text>
      <Text style={styles.rowValue}>{value}</Text>
    </View>
  );
}

export const styles = StyleSheet.create({
  screen: { flex: 1, padding: 16, backgroundColor: '#fff' },
  heading: { fontSize: 22, fontWeight: '700', marginBottom: 12, textAlign: 'right' },
  row: {
    flexDirection: 'row-reverse',
    justifyContent: 'space-between',
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: '#ddd',
  },
  rowTitle: { fontSize: 16, textAlign: 'right' },
  rowValue: { fontSize: 16, fontWeight: '600' },
  badge: { fontSize: 12, color: '#666', textAlign: 'right', marginBottom: 8 },
  stale: { color: '#b26a00' },
  banner: {
    backgroundColor: '#fef3c7',
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: '#f59e0b',
    paddingHorizontal: 16,
    paddingVertical: 8,
  },
  bannerText: { color: '#92400e', textAlign: 'right' },
  bannerMeta: { color: '#92400e', fontSize: 12, textAlign: 'right' },
  error: { color: '#b00020', textAlign: 'right', marginVertical: 8 },
  link: { color: '#2563eb', fontSize: 16, textAlign: 'right', marginTop: 14 },
  search: {
    marginHorizontal: 16,
    marginTop: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderWidth: 1,
    borderColor: '#d0d5dd',
    borderRadius: 8,
    textAlign: 'right',
    writingDirection: 'rtl',
  },
  chips: {
    flexDirection: 'row-reverse',
    flexWrap: 'wrap',
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 8,
  },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: '#d1d5db',
    color: '#374151',
    overflow: 'hidden',
  },
  chipActive: { backgroundColor: '#1d4ed8', borderColor: '#1d4ed8', color: '#fff' },
  warn: { color: '#b00020', textAlign: 'right', marginTop: 10 },
});

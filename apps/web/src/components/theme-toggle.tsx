'use client';

import { Icon } from '@pharmaos/ui';

import { t } from '@/lib/i18n';
import { useThemeStore } from '@/lib/theme-store';

export function ThemeToggle() {
  const theme = useThemeStore((state) => state.theme);
  const toggle = useThemeStore((state) => state.toggle);
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={t('theme.toggle')}
      title={t('theme.toggle')}
      className="flex size-9 items-center justify-center rounded-[var(--radius-md)] border border-border bg-surface-elevated text-muted-text transition-colors hover:bg-primary-50 hover:text-primary-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
    >
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={17} />
    </button>
  );
}

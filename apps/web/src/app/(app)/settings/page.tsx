'use client';

import { Badge, Card, CardContent, CardHeader, CardTitle, Spinner } from '@pharmaos/ui';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { useEffect, useState } from 'react';

import {
  LicenseUploadButton,
  licenseStatusLabel,
  licenseStatusTone,
} from '@/components/license-upload';
import { LocaleToggle } from '@/components/locale-toggle';
import { ThemeToggle } from '@/components/theme-toggle';
import { getLicenseStatus } from '@/lib/api';
import { getLocale } from '@/lib/format';
import { useLocaleStore } from '@/lib/locale-store';
import { t } from '@/lib/i18n';
import { useThemeStore, type Theme } from '@/lib/theme-store';
import { toast } from '@/lib/toast-store';

import { ACCENTS, ACCENT_STORAGE_KEY, applyAccent, type Accent } from '@/lib/accent-store';

export default function ApplicationSettingsPage() {
  const theme = useThemeStore((state) => state.theme);
  const setTheme = useThemeStore((state) => state.setTheme);
  const locale = useLocaleStore((state) => state.locale);
  const [accent, setAccent] = useState<Accent>('blue');

  useEffect(() => {
    const saved = window.localStorage.getItem(ACCENT_STORAGE_KEY) as Accent | null;
    const next = saved && saved in ACCENTS ? saved : 'blue';
    setAccent(next);
    applyAccent(next);
  }, []);

  const selectAccent = (next: Accent) => {
    setAccent(next);
    window.localStorage.setItem(ACCENT_STORAGE_KEY, next);
    applyAccent(next);
    toast.success(t('app_settings.saved'));
  };

  const selectTheme = (next: Theme) => {
    setTheme(next);
    toast.success(t('app_settings.saved'));
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{t('app_settings.title')}</h1>
          <p className="mt-1 text-sm text-slate-500">{t('app_settings.subtitle')}</p>
        </div>
        <Link
          href="/settings/branch"
          className="inline-flex h-9 items-center rounded-[var(--radius-md)] border border-border bg-surface-elevated px-3 text-sm font-semibold text-primary-700 transition-colors hover:bg-primary-50"
        >
          {t('app_settings.branch_link')}
        </Link>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('app_settings.appearance')}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-6 pt-0">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-sm font-semibold text-slate-800">{t('app_settings.theme')}</h2>
              <p className="mt-1 text-xs text-slate-500">{t('app_settings.theme_hint')}</p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => selectTheme('light')}
                className={`rounded-[var(--radius-md)] border px-3 py-2 text-sm font-semibold transition-colors ${
                  theme === 'light'
                    ? 'border-primary-500 bg-primary-50 text-primary-700'
                    : 'border-border bg-surface-elevated text-slate-600 hover:bg-primary-50'
                }`}
              >
                {t('app_settings.theme_light')}
              </button>
              <button
                type="button"
                onClick={() => selectTheme('dark')}
                className={`rounded-[var(--radius-md)] border px-3 py-2 text-sm font-semibold transition-colors ${
                  theme === 'dark'
                    ? 'border-primary-500 bg-primary-50 text-primary-700'
                    : 'border-border bg-surface-elevated text-slate-600 hover:bg-primary-50'
                }`}
              >
                {t('app_settings.theme_dark')}
              </button>
              <ThemeToggle />
            </div>
          </div>

          <div className="border-t border-border pt-5">
            <h2 className="text-sm font-semibold text-slate-800">{t('app_settings.colors')}</h2>
            <p className="mt-1 text-xs text-slate-500">{t('app_settings.colors_hint')}</p>
            <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
              {(Object.keys(ACCENTS) as Accent[]).map((item) => {
                const selected = item === accent;
                return (
                  <button
                    key={item}
                    type="button"
                    onClick={() => selectAccent(item)}
                    className={`flex items-center gap-2 rounded-[var(--radius-md)] border p-3 text-start text-sm font-semibold transition-colors ${
                      selected
                        ? 'border-primary-500 bg-primary-50 text-primary-700'
                        : 'border-border bg-surface-elevated text-slate-600 hover:bg-primary-50'
                    }`}
                    aria-pressed={selected}
                  >
                    <span
                      className="size-5 shrink-0 rounded-full border-2 border-white shadow-sm"
                      style={{ backgroundColor: ACCENTS[item].color }}
                    />
                    {t(ACCENTS[item].label)}
                  </button>
                );
              })}
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('app_settings.language')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center justify-between gap-4 pt-0">
          <div>
            <h2 className="text-sm font-semibold text-slate-800">
              {locale === 'ar' ? t('app_settings.arabic') : t('app_settings.english')}
            </h2>
            <p className="mt-1 text-xs text-slate-500">{t('app_settings.language_hint')}</p>
          </div>
          <LocaleToggle />
        </CardContent>
      </Card>

      <SoftwareLicenseCard />
    </div>
  );
}

function SoftwareLicenseCard() {
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ['license-status'], queryFn: getLicenseStatus, retry: false });
  const status = query.data?.status ?? null;
  const daysLeft = query.data?.days_left ?? null;
  const showExpiring = status === 'active' && daysLeft !== null && daysLeft <= 14;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('settings.software_license.title')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4 pt-0">
        {query.isLoading ? (
          <div className="flex justify-center py-4">
            <Spinner />
          </div>
        ) : query.isError || !query.data ? (
          <p className="text-sm text-danger">{t('app_settings.license_load_error')}</p>
        ) : (
          <>
            {(status !== 'active' || showExpiring) && (
              <div
                role="alert"
                className={`rounded-[var(--radius-md)] border p-3 text-sm ${
                  status === 'grace' || showExpiring
                    ? 'border-warning/40 bg-amber-50 text-slate-700'
                    : 'border-danger/30 bg-red-50 text-danger'
                }`}
              >
                {status === 'grace'
                  ? t('settings.software_license.grace_banner')
                  : showExpiring
                    ? t('settings.software_license.expiring_soon')
                    : licenseStatusLabel(status)}
              </div>
            )}
            <div className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
              <div>
                <div className="text-xs text-slate-500">
                  {t('settings.software_license.status')}
                </div>
                <div className="mt-1">
                  <Badge tone={licenseStatusTone(status)}>{licenseStatusLabel(status)}</Badge>
                </div>
              </div>
              <LicenseInfo
                label={t('settings.software_license.hwid')}
                value={query.data.hwid ?? t('settings.software_license.na')}
              />
              <LicenseInfo
                label={t('settings.software_license.valid_until')}
                value={formatLicenseDate(query.data.valid_until)}
              />
              <LicenseInfo
                label={t('settings.software_license.days_left')}
                value={
                  daysLeft !== null
                    ? `${daysLeft} ${t('settings.software_license.days_unit')}`
                    : t('settings.software_license.na')
                }
              />
            </div>
          </>
        )}

        <div className="space-y-2">
          <p className="text-xs text-slate-500">{t('settings.software_license.hint')}</p>
          <LicenseUploadButton
            onActivated={() => qc.invalidateQueries({ queryKey: ['license-status'] })}
          />
        </div>
      </CardContent>
    </Card>
  );
}

function LicenseInfo({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="font-medium text-slate-800">{value}</div>
    </div>
  );
}

function formatLicenseDate(iso: string | null): string {
  if (!iso) return t('settings.software_license.na');
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return t('settings.software_license.na');
  return date.toLocaleDateString(`${getLocale()}-u-nu-latn`, {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  });
}

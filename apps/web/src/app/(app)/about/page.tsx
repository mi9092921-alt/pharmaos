'use client';

import { Card, CardContent, CardHeader, CardTitle, PageHeader } from '@pharmaos/ui';

import { t } from '@/lib/i18n';

export default function AboutPage() {
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <PageHeader title={t('about.title')} description={t('about.subtitle')} />
      <Card>
        <CardHeader>
          <CardTitle>{t('about.scope_title')}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm leading-7 text-text-secondary">
          <p>{t('about.scope_body')}</p>
          <p className="rounded-[var(--radius-md)] border border-warning/40 bg-warning-soft p-3 font-semibold">
            {t('about.limitations')}
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

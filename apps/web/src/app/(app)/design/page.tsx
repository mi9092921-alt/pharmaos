'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  Icon,
  Input,
  Ltr,
  PageHeader,
  SearchField,
  Stat,
  Tabs,
} from '@pharmaos/ui';
import { useState } from 'react';

import { RequirePermission } from '@/components/require-permission';
import { LocaleToggle } from '@/components/locale-toggle';
import { ThemeToggle } from '@/components/theme-toggle';
import { t } from '@/lib/i18n';

export default function DesignPreviewPage() {
  const [tab, setTab] = useState<'foundation' | 'components'>('foundation');
  return (
    <RequirePermission permission="settings.view">
      <div className="mx-auto max-w-6xl space-y-8">
        <PageHeader
          eyebrow="PharmaOS / UI"
          title={t('design.title')}
          description={t('design.description')}
          actions={
            <>
              <LocaleToggle />
              <ThemeToggle />
            </>
          }
        />
        <Tabs
          value={tab}
          onChange={setTab}
          items={[
            { value: 'foundation', label: t('design.tokens') },
            { value: 'components', label: t('design.components') },
          ]}
        />
        {tab === 'foundation' ? <Foundation /> : <Components />}
      </div>
    </RequirePermission>
  );
}

function Foundation() {
  return (
    <div className="space-y-6">
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label={t('design.success')}
          value="١٢٨"
          detail={<Ltr>128 units</Ltr>}
          tone="success"
        />
        <Stat
          label={t('design.warning')}
          value="٠٧"
          detail={<Ltr>07 batches</Ltr>}
          tone="warning"
        />
        <Stat label={t('design.danger')} value="٠٣" detail={<Ltr>03 batches</Ltr>} tone="danger" />
        <Stat label="Info" value="٩٩٫٥٪" detail={<Ltr>99.5% uptime</Ltr>} tone="info" />
      </section>
      <Card>
        <CardHeader>
          <CardTitle>{t('design.tokens')}</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[
            ['Primary', 'bg-primary-600', 'var(--primary-600)'],
            ['Surface', 'bg-surface-elevated', 'var(--surface-elevated)'],
            ['Success', 'bg-success', 'var(--success)'],
            ['Warning', 'bg-warning', 'var(--warning)'],
            ['Danger', 'bg-danger', 'var(--danger)'],
            ['Info', 'bg-info', 'var(--info)'],
            ['Border', 'bg-border', 'var(--border)'],
            ['Focus', 'bg-focus', 'var(--focus)'],
          ].map(([label, cls, value]) => (
            <div
              key={label}
              className="flex items-center gap-3 rounded-[var(--radius-md)] border border-border p-3"
            >
              <span className={`size-8 rounded-full border border-border ${cls}`} />
              <span className="min-w-0">
                <span className="block text-sm font-semibold text-text">{label}</span>
                <span className="block truncate font-mono text-[11px] text-muted-text">
                  {value}
                </span>
              </span>
            </div>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardContent className="grid gap-4 md:grid-cols-2">
          <div>
            <h2 className="text-sm font-bold text-text">RTL text + numeric isolation</h2>
            <p className="mt-2 text-sm text-muted-text">
              إجمالي المبيعات <Ltr>EGP 12,450.75</Ltr> بتاريخ <Ltr>2026-12-20</Ltr>
            </p>
          </div>
          <div
            dir="ltr"
            className="rounded-[var(--radius-md)] bg-surface p-3 text-sm text-muted-text"
          >
            Latin labels stay readable inside Arabic layouts without leaking bidi order.
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function Components() {
  return (
    <div className="grid gap-6 lg:grid-cols-[1.1fr_.9fr]">
      <Card>
        <CardHeader>
          <CardTitle>{t('design.components')}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="flex flex-wrap gap-2">
            <Button>{t('design.primary_action')}</Button>
            <Button variant="outline">{t('design.secondary_action')}</Button>
            <Badge tone="success">{t('design.success')}</Badge>
            <Badge tone="warning">{t('design.warning')}</Badge>
            <Badge tone="danger">{t('design.danger')}</Badge>
          </div>
          <SearchField placeholder={t('design.search')} aria-label={t('design.search')} />
          <Field label="اسم الصنف" hint="هذا الحقل يقبل العربية واللاتينية" required>
            <Input placeholder="مثال: Paracetamol" />
          </Field>
        </CardContent>
      </Card>
      <EmptyState
        icon={<Icon name="catalog" size={21} />}
        title={t('design.empty_title')}
        description={t('design.empty_body')}
        action={
          <Button variant="outline">
            <Icon name="health" size={16} />
            {t('design.primary_action')}
          </Button>
        }
      />
    </div>
  );
}

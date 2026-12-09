'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  QueryState,
  Select,
  Spinner,
} from '@pharmaos/ui';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { getHealthDetails, type HealthStatus, listInventoryBranches } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';

const TONE: Record<HealthStatus, 'success' | 'warning' | 'danger' | 'neutral'> = {
  ok: 'success',
  warning: 'warning',
  critical: 'danger',
  unknown: 'neutral',
};

const GIB = 1024 ** 3;

function StatusBadge({ status }: { status: HealthStatus }) {
  return <Badge tone={TONE[status]}>{t(`health.status_${status}`)}</Badge>;
}

function Section({
  title,
  status,
  children,
}: {
  title: string;
  status: HealthStatus;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle>{title}</CardTitle>
        <StatusBadge status={status} />
      </CardHeader>
      <CardContent className="space-y-1 text-sm text-slate-700">{children}</CardContent>
    </Card>
  );
}

/** Operational health for the owner (WAVE 1 / R-07). Everything shown comes
 * from GET /system/health-details; a section the API could not measure says
 * "unknown" — it is never painted green, and the printer is only ever
 * "configured", never "working". */
export default function SystemHealthPage() {
  const [branchId, setBranchId] = useState('');
  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  const branches = branchesQuery.data ?? [];
  useEffect(() => {
    const first = branches[0];
    if (!branchId && first) setBranchId(first.id);
  }, [branches, branchId]);

  const healthQuery = useQuery({
    queryKey: ['system-health', branchId],
    queryFn: () => getHealthDetails(branchId),
    enabled: !!branchId,
    refetchInterval: 60_000,
  });

  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }
  if (branches.length === 0) {
    return <p className="py-10 text-center text-slate-500">{t('inventory.no_branch')}</p>;
  }

  const data = healthQuery.data;

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{t('health.title')}</h1>
          <p className="text-sm text-slate-500">{t('health.subtitle')}</p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void healthQuery.refetch()}
            disabled={healthQuery.isFetching}
          >
            {t('health.refresh')}
          </Button>
          <Select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <QueryState
        isLoading={healthQuery.isLoading}
        isError={healthQuery.isError}
        onRetry={() => void healthQuery.refetch()}
        errorText={healthQuery.error ? formatApiErrorMessage(healthQuery.error) : ''}
        retryLabel={t('common.retry')}
        isEmpty={!data}
        emptyText={t('health.status_unknown')}
      >
        {data && (
          <div className="space-y-4">
            <Card>
              <CardContent className="flex flex-wrap items-center gap-4 pt-4">
                <span className="font-semibold">{t('health.overall')}</span>
                <StatusBadge status={data.overall} />
                <span className="text-xs text-slate-500">
                  {t('health.version')}: {data.app_version} · {t('health.generated')}:{' '}
                  {formatDateTime(data.generated_at)}
                </span>
              </CardContent>
            </Card>

            <Section title={t('health.sec_database')} status={data.sections.database.status}>
              {data.sections.database.latency_ms !== null && (
                <p>{t('health.db_latency', { ms: data.sections.database.latency_ms })}</p>
              )}
              {data.sections.database.schema_version && (
                <p dir="ltr" className="text-start">
                  {t('health.db_schema', { version: data.sections.database.schema_version })}
                </p>
              )}
              {data.sections.database.schema_matches_app === false && (
                <p className="font-semibold text-danger">{t('health.db_schema_mismatch')}</p>
              )}
            </Section>

            <Section title={t('health.sec_backup')} status={data.sections.backup.status}>
              {data.sections.backup.newest_verified_file ? (
                <>
                  <p dir="ltr" className="text-start">
                    {t('health.backup_newest', { file: data.sections.backup.newest_verified_file })}
                  </p>
                  {data.sections.backup.newest_age_hours !== null && (
                    <p>
                      {t('health.backup_age', { hours: data.sections.backup.newest_age_hours })}
                    </p>
                  )}
                </>
              ) : (
                <p className="font-semibold text-danger">{t('health.backup_never')}</p>
              )}
              {data.sections.backup.last_job?.status === 'failure' && (
                <p className="text-danger">
                  {t('health.backup_last_failed', {
                    error: data.sections.backup.last_job.error ?? '—',
                  })}
                </p>
              )}
              <p>
                {t(
                  data.sections.backup.secondary_configured
                    ? 'health.backup_secondary_yes'
                    : 'health.backup_secondary_no',
                )}
              </p>
            </Section>

            <Section title={t('health.sec_disk')} status={data.sections.disk.status}>
              {data.sections.disk.volumes.map((v) => (
                <p key={v.path} dir="ltr" className="text-start">
                  {v.free_bytes === undefined
                    ? t('health.disk_unreadable', { path: v.path })
                    : t('health.disk_free', {
                        path: v.path,
                        free_gb: (v.free_bytes / GIB).toFixed(1),
                        percent: (v.free_percent ?? 0).toFixed(1),
                      })}
                </p>
              ))}
              <p className="text-xs text-slate-500">
                {t('health.disk_limit', {
                  gb: (data.sections.disk.min_free_bytes / GIB).toFixed(0),
                  percent: data.sections.disk.min_free_percent,
                })}
              </p>
            </Section>

            <Section title={t('health.sec_compliance')} status={data.sections.compliance.status}>
              {(['ereceipt', 'tt'] as const).map((key) => {
                const q = data.sections.compliance[key];
                if (!q) return null;
                return (
                  <p key={key}>
                    <span className="font-semibold">{t(`health.${key}`)}:</span>{' '}
                    {t('health.queue_line', { pending: q.pending, failed: q.failed })}
                    {q.simulated && (
                      <Badge tone="warning" className="ms-2">
                        {t('health.simulated')}
                      </Badge>
                    )}
                  </p>
                );
              })}
            </Section>

            <Section title={t('health.sec_alerts')} status={data.sections.alerts.status}>
              {Object.keys(data.sections.alerts.active_by_severity ?? {}).length === 0 ? (
                <p>{t('health.alerts_none')}</p>
              ) : (
                Object.entries(data.sections.alerts.active_by_severity ?? {}).map(
                  ([severity, count]) => (
                    <p key={severity}>
                      {t(`alerts.severity_${severity}`)}: {count}
                    </p>
                  ),
                )
              )}
            </Section>

            <Section title={t('health.sec_printer')} status={data.sections.printer.status}>
              <p>
                {t(
                  data.sections.printer.configured
                    ? 'health.printer_configured'
                    : 'health.printer_not_configured',
                )}
              </p>
            </Section>
          </div>
        )}
      </QueryState>
    </div>
  );
}

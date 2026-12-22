'use client';

import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Spinner } from '@pharmaos/ui';
import { useQuery } from '@tanstack/react-query';

import { getOperationalHealth, type OperationalHealth } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { t } from '@/lib/i18n';

/** Owner-facing operational health (Wave 1 §5).
 *
 * Every number here comes from one read-only API call that needs no internet:
 * database state, both backup destinations, disk, the two external queues (ETA
 * e-receipts, EDA track & trace), the printer, the app version and the newest
 * operational errors. The point is that the owner can answer "is my pharmacy's
 * system healthy?" without calling support. */

function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function formatHours(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  if (value < 1) return `${Math.round(value * 60)} ${t('health.minutes_short')}`;
  return `${value.toFixed(1)} ${t('health.hours_short')}`;
}

function StateBadge({ ok, label }: { ok: boolean; label: string }) {
  return <Badge tone={ok ? 'success' : 'danger'}>{label}</Badge>;
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-border-subtle py-2 text-sm last:border-0">
      <span className="text-muted-text">{label}</span>
      <span className="text-end font-medium text-text">{value}</span>
    </div>
  );
}

function BackupCard({ data }: { data: OperationalHealth['backup'] }) {
  const primary = data.primary;
  const secondary = data.secondary;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('health.backup')}</CardTitle>
        <StateBadge ok={data.state === 'ok'} label={t(`health.backup_state_${data.state}`)} />
      </CardHeader>
      <CardContent>
        <Row
          label={t('health.backup_last_job')}
          value={
            data.last_job?.completed_at
              ? `${formatDateTime(data.last_job.completed_at)} (${data.last_job.status ?? '—'})`
              : t('health.backup_never')
          }
        />
        <Row
          label={t('health.backup_newest')}
          value={primary.newest_file ? primary.newest_file : t('health.backup_never')}
        />
        <Row label={t('health.backup_age')} value={formatHours(primary.newest_age_hours)} />
        <Row
          label={t('health.backup_checksum')}
          value={
            primary.newest_checksum_ok === null ? (
              '—'
            ) : (
              <StateBadge
                ok={primary.newest_checksum_ok}
                label={t(primary.newest_checksum_ok ? 'health.ok' : 'health.corrupt')}
              />
            )
          }
        />
        <Row
          label={t('health.backup_secondary')}
          value={
            secondary
              ? `${secondary.path} — ${secondary.backup_count} (${formatHours(
                  secondary.newest_age_hours,
                )})`
              : t('health.backup_secondary_none')
          }
        />
        {data.issues.length > 0 && (
          <ul className="mt-3 space-y-1 rounded-[var(--radius-md)] bg-warning-soft p-3 text-xs text-warning-text">
            {data.issues.map((issue) => (
              <li key={issue.code}>
                <span className="font-semibold">{t(`health.issue_${issue.code}`)}</span>
                {issue.detail ? ` — ${issue.detail}` : ''}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export default function SystemHealthPage() {
  const query = useQuery({
    queryKey: ['operational-health'],
    queryFn: getOperationalHealth,
    refetchInterval: 60_000,
  });

  if (query.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <div className="space-y-4 py-10 text-center">
        <p className="text-text-secondary">{t('health.load_error')}</p>
        <Button onClick={() => void query.refetch()}>{t('health.refresh')}</Button>
      </div>
    );
  }

  const data = query.data;
  const dbOk = data.database.status === 'ready';
  const external = data.external_operations;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-text">{t('health.title')}</h1>
          <p className="text-sm text-muted-text">{t('health.subtitle')}</p>
        </div>
        <div className="flex items-center gap-3">
          <StateBadge ok={data.overall === 'ok'} label={t(`health.overall_${data.overall}`)} />
          <Button variant="outline" onClick={() => void query.refetch()}>
            {t('health.refresh')}
          </Button>
        </div>
      </div>

      {data.verdicts.length > 0 && (
        <div className="rounded-[var(--radius-md)] border border-warning/40 bg-warning-soft p-3 text-sm text-warning-text">
          <p className="mb-1 font-semibold">{t('health.attention')}</p>
          <ul className="space-y-1">
            {data.verdicts.map((verdict, index) => (
              <li key={`${verdict.code}-${index}`}>
                {t(`health.verdict_${verdict.code}`)} {verdict.detail ? `— ${verdict.detail}` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>{t('health.database')}</CardTitle>
            <StateBadge
              ok={dbOk}
              label={t(dbOk ? 'health.database_ready' : 'health.database_unavailable')}
            />
          </CardHeader>
          <CardContent>
            <Row
              label={t('health.schema')}
              value={`${data.database.schema_version ?? '—'} / ${
                data.database.expected_schema ?? '—'
              }`}
            />
            <Row
              label={t('health.latency')}
              value={data.database.latency_ms === null ? '—' : `${data.database.latency_ms} ms`}
            />
            {data.database.reason && (
              <Row label={t('health.reason')} value={data.database.reason} />
            )}
          </CardContent>
        </Card>

        <BackupCard data={data.backup} />

        <Card>
          <CardHeader>
            <CardTitle>{t('health.disk')}</CardTitle>
            <StateBadge
              ok={(data.disk.backups.free_bytes ?? 0) >= data.disk.min_free_bytes}
              label={t('health.disk_state')}
            />
          </CardHeader>
          <CardContent>
            <Row
              label={t('health.disk_data')}
              value={`${formatBytes(data.disk.data.free_bytes)} / ${formatBytes(
                data.disk.data.total_bytes,
              )} (${data.disk.data.free_percent ?? '—'}%)`}
            />
            <Row
              label={t('health.disk_backups')}
              value={`${formatBytes(data.disk.backups.free_bytes)} / ${formatBytes(
                data.disk.backups.total_bytes,
              )} (${data.disk.backups.free_percent ?? '—'}%)`}
            />
            {data.disk.secondary && (
              <Row
                label={t('health.disk_secondary')}
                value={`${formatBytes(data.disk.secondary.free_bytes)} (${
                  data.disk.secondary.free_percent ?? '—'
                }%)`}
              />
            )}
            <Row label={t('health.disk_minimum')} value={formatBytes(data.disk.min_free_bytes)} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t('health.external_ops')}</CardTitle>
            <StateBadge
              ok={external.total_pending === 0}
              label={t('health.external_pending', { count: external.total_pending })}
            />
          </CardHeader>
          <CardContent>
            <Row
              label={t('health.eta_queue')}
              value={`${external.ereceipt.pending} / ${external.ereceipt.failed}`}
            />
            <Row
              label={t('health.eda_queue')}
              value={`${external.tt_events.pending} / ${external.tt_events.failed}`}
            />
            {external.ereceipt.last_error && (
              <Row label={t('health.last_error')} value={external.ereceipt.last_error} />
            )}
            {external.tt_events.last_error && (
              <Row label={t('health.last_error')} value={external.tt_events.last_error} />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t('health.services')}</CardTitle>
          </CardHeader>
          <CardContent>
            <Row
              label="ETA"
              value={
                <span className="flex items-center gap-2">
                  {t(`health.mode_${data.services.eta.mode}`)}
                  {data.services.eta.fail_closed_active && (
                    <Badge tone="danger">{t('health.fail_closed')}</Badge>
                  )}
                </span>
              }
            />
            <Row
              label="EDA"
              value={
                <span className="flex items-center gap-2">
                  {t(`health.mode_${data.services.eda.mode}`)}
                  {data.services.eda.fail_closed_active && (
                    <Badge tone="danger">{t('health.fail_closed')}</Badge>
                  )}
                </span>
              }
            />
            <p className="pt-2 text-xs leading-6 text-muted-text">{data.services.eta.detail}</p>
            <p className="text-xs leading-6 text-muted-text">{data.services.eda.detail}</p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t('health.printer')}</CardTitle>
            <StateBadge
              ok={!data.printer.configured || data.printer.reachable === true}
              label={t(
                !data.printer.configured
                  ? 'health.printer_not_configured'
                  : data.printer.reachable
                    ? 'health.reachable'
                    : 'health.unreachable',
              )}
            />
          </CardHeader>
          <CardContent>
            <Row
              label={t('health.printer_address')}
              value={data.printer.configured ? `${data.printer.host}:${data.printer.port}` : '—'}
            />
            {data.printer.detail && <Row label={t('health.detail')} value={data.printer.detail} />}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t('health.app')}</CardTitle>
          </CardHeader>
          <CardContent>
            <Row label={t('health.version')} value={data.app.version} />
            <Row label={t('health.environment')} value={data.app.environment} />
            <Row label={t('health.uptime')} value={formatHours(data.app.uptime_seconds / 3600)} />
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('health.recent_errors')}</CardTitle>
        </CardHeader>
        <CardContent>
          {data.recent_errors.length === 0 ? (
            <p className="text-sm text-muted-text">{t('health.no_errors')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="text-xs text-muted-text">
                  <th className="py-1 text-start">{t('health.error_time')}</th>
                  <th className="py-1 text-start">{t('health.error_action')}</th>
                  <th className="py-1 text-start">{t('health.error_message')}</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_errors.map((row, index) => (
                  <tr key={`${row.at}-${index}`} className="border-t border-border-subtle">
                    <td className="py-1 text-muted-text">
                      {row.at ? formatDateTime(row.at) : '—'}
                    </td>
                    <td className="py-1 font-medium">{row.action}</td>
                    <td className="py-1 text-text-secondary">{row.message ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

'use client';

import { Card, CardContent, PageHeader, Spinner } from '@pharmaos/ui';
import { useQuery } from '@tanstack/react-query';

import { RequirePermission } from '@/components/require-permission';
import { ApiRequestError, listAccessAuditEvents } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { localizedErrorMessage, t } from '@/lib/i18n';

export default function AccessAuditPage() {
  return (
    <RequirePermission permission={['reports.audit', 'audit.view']}>
      <AccessAuditPageContent />
    </RequirePermission>
  );
}

function AccessAuditPageContent() {
  const eventsQuery = useQuery({
    queryKey: ['access-audit-events'],
    queryFn: () => listAccessAuditEvents(),
  });

  return (
    <div className="mx-auto max-w-[1600px] space-y-6">
      <PageHeader title={t('audit.title')} />
      <Card>
        <CardContent className="pt-6">
          {eventsQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : eventsQuery.isError ? (
            <p role="alert" className="py-8 text-center text-sm text-danger">
              {localizedErrorMessage(
                eventsQuery.error instanceof ApiRequestError ? eventsQuery.error.code : 'E-SYS-001',
                t('errors.E-SYS-001'),
              )}
            </p>
          ) : (
            <div className="data-grid-container rounded-[var(--radius-md)] border border-border">
              <table className="data-grid-spreadsheet w-full min-w-[48rem] text-sm">
                <thead>
                  <tr className="border-b border-border text-start text-xs text-muted-text">
                    <th className="p-2 text-start">{t('audit.time')}</th>
                    <th className="p-2 text-start">{t('audit.action')}</th>
                    <th className="p-2 text-start">{t('audit.actor')}</th>
                    <th className="p-2 text-start">{t('audit.user_id')}</th>
                    <th className="p-2 text-start">{t('audit.entity_type')}</th>
                    <th className="p-2 text-start">{t('audit.entity_id')}</th>
                    <th className="p-2 text-start">{t('audit.details')}</th>
                  </tr>
                </thead>
                <tbody>
                  {(eventsQuery.data ?? []).map((event) => (
                    <tr key={event.id} className="border-b border-border/60 align-top">
                      <td className="p-2 whitespace-nowrap text-xs text-muted-text">
                        {formatDateTime(event.created_at)}
                      </td>
                      <td className="p-2 font-mono text-xs">{event.action}</td>
                      <td className="p-2">{event.actor_username || event.actor_user_id || '—'}</td>
                      <td className="p-2 font-mono text-xs text-muted-text">
                        {event.actor_user_id || '—'}
                      </td>
                      <td className="p-2 font-mono text-xs">{event.entity_type || '—'}</td>
                      <td className="p-2 font-mono text-xs">{event.entity_id || '—'}</td>
                      <td
                        dir="ltr"
                        className="max-w-[32rem] whitespace-normal break-all p-2 text-start font-mono text-xs text-muted-text"
                      >
                        {event.metadata ? JSON.stringify(event.metadata) : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!eventsQuery.isLoading && (eventsQuery.data ?? []).length === 0 && (
                <p className="py-8 text-center text-sm text-muted-text">{t('audit.empty')}</p>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

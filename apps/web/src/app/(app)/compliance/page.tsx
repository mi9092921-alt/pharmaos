'use client';

import { Tabs } from '@pharmaos/ui';
import { Badge, Button, Card, CardContent, Label, PageHeader, Select, Spinner } from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import {
  ApiRequestError,
  drainEreceipts,
  drainTtEvents,
  type EReceiptRow,
  getComplianceServices,
  listEreceipts,
  listInventoryBranches,
  listTtEvents,
  type TtEventRow,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

const errCode = (e: unknown) => (e instanceof ApiRequestError ? e.code : 'E-SYS-001');
const onErr = (e: unknown) => toast.error(t(`errors.${errCode(e)}`));

const STATUS_TONE: Record<string, 'neutral' | 'warning' | 'success' | 'danger' | 'primary'> = {
  pending: 'warning',
  submitted: 'primary',
  accepted: 'success',
  reported: 'success',
  rejected: 'danger',
  failed: 'danger',
};

function statusBadge(status: string) {
  return <Badge tone={STATUS_TONE[status] ?? 'neutral'}>{t(`compliance.st_${status}`)}</Badge>;
}

export default function CompliancePage() {
  const canEreceipt = useAuth((s) => s.hasPermission('compliance.ereceipt'));
  const [tab, setTab] = useState<'ereceipts' | 'tt'>(canEreceipt ? 'ereceipts' : 'tt');
  const [branchId, setBranchId] = useState('');
  const canTt = useAuth((s) => s.hasPermission('compliance.tt_report'));

  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  const branches = branchesQuery.data ?? [];
  useEffect(() => {
    const first = branches[0];
    if (!branchId && first) setBranchId(first.id);
  }, [branches, branchId]);

  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }
  if (branches.length === 0) {
    return <p className="py-10 text-center text-muted-text">{t('compliance.no_branch')}</p>;
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader
        title={t('compliance.title')}
        actions={
          <div className="flex items-center gap-2">
            <Label className="text-xs">{t('inventory.branch')}</Label>
            <Select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          </div>
        }
      />

      <p className="rounded-[var(--radius-md)] border border-warning-border bg-warning-soft px-4 py-2 text-xs text-warning-text">
        {t('compliance.simulator_note')}
      </p>

      <ComplianceServiceBanner />

      <div className="flex gap-1 border-b border-border">
        <Tabs
          value={tab}
          onChange={setTab}
          items={[
            { value: 'ereceipts', label: t('compliance.tab_ereceipts'), hidden: !canEreceipt },
            { value: 'tt', label: t('compliance.tab_tt'), hidden: !canTt },
          ]}
        />
      </div>

      {tab === 'ereceipts' && canEreceipt ? (
        <EreceiptsTab branchId={branchId} />
      ) : canTt ? (
        <TtEventsTab branchId={branchId} />
      ) : (
        <p className="py-10 text-center text-sm text-muted-text">{t('errors.E-AUTH-002')}</p>
      )}
    </div>
  );
}

/** Wave 1 §1: ETA/EDA service state, said out loud.
 *
 * The queue can fill silently when credentials are missing or the connection
 * is down, and the pharmacy only finds out at an audit. This banner states the
 * mode (local simulator vs real credentials), whether production fail-closed
 * is holding rows back, and how much work is waiting — and it renders nothing
 * at all when the state cannot be read, so it can never break the page.
 */
function ComplianceServiceBanner() {
  const stateQuery = useQuery({
    queryKey: ['compliance-services'],
    queryFn: getComplianceServices,
    staleTime: 30_000,
  });
  const state = stateQuery.data;
  if (!state) return null;
  const blocked = state.eta.fail_closed_active || state.eda.fail_closed_active;
  const pending = state.queues?.total_pending ?? 0;
  const failed = state.queues?.total_failed ?? 0;
  return (
    <div
      className={
        blocked
          ? 'rounded-[var(--radius-md)] border border-danger-border bg-danger-soft px-4 py-2 text-xs text-danger-text'
          : 'rounded-[var(--radius-md)] border border-border bg-surface px-4 py-2 text-xs text-text-secondary'
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{t('compliance.services_title')}</span>
        <Badge tone={state.eta.state === 'ready' ? 'success' : 'warning'}>
          ETA: {t(`health.mode_${state.eta.mode}`)}
        </Badge>
        <Badge tone={state.eda.state === 'ready' ? 'success' : 'warning'}>
          EDA: {t(`health.mode_${state.eda.mode}`)}
        </Badge>
        <Badge tone={pending === 0 ? 'success' : 'warning'}>
          {t('compliance.services_pending', { count: pending })}
        </Badge>
        {failed > 0 && <Badge tone="danger">{failed}</Badge>}
      </div>
      {blocked && <p className="pt-1">{t('compliance.services_blocked')}</p>}
    </div>
  );
}

function EreceiptsTab({ branchId }: { branchId: string }) {
  const canDrain = useAuth((s) => s.hasPermission('compliance.ereceipt'));
  const qc = useQueryClient();
  const listQuery = useQuery({
    queryKey: ['ereceipts', branchId],
    queryFn: () => listEreceipts(branchId),
    enabled: !!branchId,
  });
  const rows: EReceiptRow[] = listQuery.data ?? [];

  const drainMut = useMutation({
    mutationFn: () => drainEreceipts(branchId),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['ereceipts', branchId] });
      // Fail-closed honesty: on a production device without real ETA
      // credentials the drain SKIPS every row (nothing is sent, nothing is
      // marked) — a plain "done" toast would lie that the backlog cleared.
      if ((res.skipped_fail_closed ?? 0) > 0 && res.accepted === 0 && res.failed === 0) {
        toast.info(
          t('compliance.drained_skipped').replace('{count}', String(res.skipped_fail_closed)),
        );
      } else {
        toast.success(t('compliance.drained_ok'));
      }
    },
    onError: onErr,
  });

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        {canDrain && (
          <Button onClick={() => drainMut.mutate()} disabled={drainMut.isPending}>
            {drainMut.isPending ? t('compliance.draining') : t('compliance.drain')}
          </Button>
        )}
      </div>
      <Card>
        <CardContent className="pt-6">
          {listQuery.isError ? (
            <p className="py-6 text-center text-sm text-danger">
              {formatApiErrorMessage(listQuery.error)}
            </p>
          ) : listQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : rows.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-text">
              {t('compliance.empty_ereceipts')}
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('compliance.invoice')}</th>
                  <th className="p-2 text-start">{t('compliance.status')}</th>
                  <th className="p-2 text-start">{t('compliance.eta_uuid')}</th>
                  <th className="p-2 text-start">{t('compliance.attempts')}</th>
                  <th className="p-2 text-start">{t('compliance.created')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-border/60">
                    <td className="p-2 font-mono text-xs text-text">
                      {r.invoice_number ?? r.invoice_id.slice(0, 8)}
                    </td>
                    <td className="p-2">{statusBadge(r.status)}</td>
                    <td className="p-2 font-mono text-xs text-text-secondary">
                      {r.eta_uuid ?? '—'}
                    </td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {r.submission_attempts}
                    </td>
                    <td className="p-2 text-xs text-text-subtle">
                      {r.created_at.slice(0, 16).replace('T', ' ')}
                    </td>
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

function TtEventsTab({ branchId }: { branchId: string }) {
  const qc = useQueryClient();
  const listQuery = useQuery({
    queryKey: ['tt-events', branchId],
    queryFn: () => listTtEvents(branchId),
    enabled: !!branchId,
  });
  const rows: TtEventRow[] = listQuery.data ?? [];

  const drainMut = useMutation({
    mutationFn: () => drainTtEvents(branchId),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['tt-events', branchId] });
      if ((res.skipped_fail_closed ?? 0) > 0 && res.reported === 0 && res.failed === 0) {
        toast.info(
          t('compliance.drained_skipped').replace('{count}', String(res.skipped_fail_closed)),
        );
      } else {
        toast.success(t('compliance.drained_ok'));
      }
    },
    onError: onErr,
  });

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={() => drainMut.mutate()} disabled={drainMut.isPending}>
          {drainMut.isPending ? t('compliance.draining') : t('compliance.drain')}
        </Button>
      </div>
      <Card>
        <CardContent className="pt-6">
          {listQuery.isError ? (
            <p className="py-6 text-center text-sm text-danger">
              {formatApiErrorMessage(listQuery.error)}
            </p>
          ) : listQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : rows.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-text">{t('compliance.empty_tt')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('compliance.event_type')}</th>
                  <th className="p-2 text-start">{t('compliance.serial')}</th>
                  <th className="p-2 text-start">{t('compliance.status')}</th>
                  <th className="p-2 text-start">{t('compliance.attempts')}</th>
                  <th className="p-2 text-start">{t('compliance.created')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-border/60">
                    <td className="p-2">
                      <Badge tone="neutral">{t(`compliance.evt_${r.event_type}`)}</Badge>
                    </td>
                    <td className="p-2 font-mono text-xs text-text-secondary">{r.serial_number}</td>
                    <td className="p-2">{statusBadge(r.status)}</td>
                    <td className="p-2 tabular-nums text-text-secondary">{r.report_attempts}</td>
                    <td className="p-2 text-xs text-text-subtle">
                      {r.created_at.slice(0, 16).replace('T', ' ')}
                    </td>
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

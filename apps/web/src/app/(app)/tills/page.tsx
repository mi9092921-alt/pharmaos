'use client';

/**
 * Tills and the gateway (multi-till design §6-§7).
 *
 * One screen for the counters this device serves. Everything about the gateway
 * is computed by the API on the request that loads this page: the file the edge
 * reads, whether the reload helper is there, the switch, and the two allowlists
 * compared. Nothing here is a stored badge, and a value the device cannot know
 * shows as "unknown" rather than as a pass.
 *
 * The two consequences this screen exists for:
 *   - deactivating a till withdraws its address at the edge in the same request,
 *     so the confirmation says what stops working, and the last active till says
 *     why the API refuses (409) instead of offering a button that cannot work;
 *   - turning LAN access off is the only way to serve nobody, so it is a switch
 *     of its own with its own confirmation, never a side effect of an edit.
 */
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  Input,
  Label,
  Modal,
  QueryState,
  Spinner,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { RequirePermission } from '@/components/require-permission';
import {
  clearTillPrinter,
  createTill,
  getTillStatus,
  listBranches,
  setLanAccess,
  setTillPrinter,
  testTillPrinter,
  updateTill,
  type TillGatewayStatus,
  type TillPrinterTestResult,
  type TillStatusRow,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatDateTime } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { canTestPrinter, printerMovedFrom, testVerdict } from '@/lib/till-printer';
import { toast } from '@/lib/toast-store';
import {
  admittedCount,
  configStateOf,
  deactivationOf,
  divergenceOf,
  edgeStateOf,
  helperStateOf,
  reasonOf,
  registryStateOf,
  secretStateOf,
  stateOf,
  toneOf,
  type DeactivationKind,
  type GatewayState,
  type Tone,
} from '@/lib/till-status';

const BADGE_TONE: Record<Tone, 'success' | 'warning' | 'danger' | 'neutral'> = {
  ok: 'success',
  warn: 'warning',
  danger: 'danger',
  muted: 'neutral',
};

function stateTitle(state: GatewayState): string {
  switch (state) {
    case 'RUNNING':
      return t('tills.state_running');
    case 'DEGRADED':
      return t('tills.state_degraded');
    case 'STOPPED':
      return t('tills.state_stopped');
    case 'UNKNOWN':
      return t('tills.state_unknown');
  }
}

function stateDetail(state: GatewayState): string {
  switch (state) {
    case 'RUNNING':
      return t('tills.state_running_detail');
    case 'DEGRADED':
      return t('tills.state_degraded_detail');
    case 'STOPPED':
      return t('tills.state_stopped_detail');
    case 'UNKNOWN':
      return t('tills.state_unknown_detail');
  }
}

/** Why the state is not RUNNING. Never a raw code on screen. */
function reasonText(reason: string | null): string {
  switch (reason) {
    case null:
      return t('tills.reason_none');
    case 'gateway_off':
      return t('tills.reason_gateway_off');
    case 'helper_missing':
      return t('tills.reason_helper_missing');
    case 'helper_not_executable':
      return t('tills.reason_helper_not_executable');
    case 'state_missing':
      return t('tills.reason_state_missing');
    case 'state_unreadable':
      return t('tills.reason_state_unreadable');
    case 'state_invalid':
      return t('tills.reason_state_invalid');
    case 'config_missing':
      return t('tills.reason_config_missing');
    case 'config_unreadable':
      return t('tills.reason_config_unreadable');
    case 'last_apply_failed':
      return t('tills.reason_last_apply_failed');
    case 'process_stopped':
      return t('tills.reason_process_stopped');
    case 'config_changed_since_start':
      return t('tills.reason_config_changed_since_start');
    case 'diverged':
      return t('tills.reason_diverged');
    case 'validation_failed':
      return t('tills.reason_validation_failed');
    case 'secret_too_open':
      return t('tills.reason_secret_too_open');
    case 'secret_unverified':
      return t('tills.reason_secret_unverified');
    default:
      return t('tills.reason_none');
  }
}

/** The Caddy process, as the helper last saw it. Facts, not a verdict. */
function processText(status: TillGatewayStatus): string {
  const process = status.process;
  if (!process.known) return t('tills.line_process_unknown');
  switch (process.phase) {
    case 'running':
      return t('tills.line_process_running', { pid: process.pid ?? '—' });
    case 'stopped':
      return t('tills.line_process_stopped');
    case 'failed':
      return t('tills.line_process_failed');
    default:
      return t('tills.line_process_unknown');
  }
}

function validationText(status: TillGatewayStatus): string {
  const validation = status.process.last_validation;
  if (!validation) return t('tills.line_validation_never');
  const at = formatDateTime(validation.at);
  return validation.ok
    ? t('tills.line_validation_ok', { at })
    : t('tills.line_validation_failed', { at });
}

function helperText(status: TillGatewayStatus): string {
  switch (helperStateOf(status)) {
    case 'installed':
      return t('tills.line_helper_installed');
    case 'missing':
      return t('tills.line_helper_missing');
    case 'not_executable':
      return t('tills.line_helper_not_executable');
  }
}

function configText(status: TillGatewayStatus): string {
  switch (configStateOf(status)) {
    case 'allowlist':
      return t('tills.line_config_allowlist', { count: admittedCount(status) });
    case 'serve_nobody':
      return t('tills.line_config_serve_nobody');
    case 'missing':
      return t('tills.line_config_missing');
    case 'unreadable':
      return t('tills.line_config_unreadable');
  }
}

function registryText(status: TillGatewayStatus): string {
  const active = status.registry.admits.length;
  const invalid = status.registry.invalid.length;
  if (registryStateOf(status) === 'invalid') {
    return t('tills.line_registry_invalid', { count: active, invalid });
  }
  return t('tills.line_registry_ok', { count: active });
}

function lastApplyText(status: TillGatewayStatus): string {
  const apply = status.last_apply;
  if (!apply) return t('tills.line_apply_never');
  return t('tills.line_apply_value', {
    at: formatDateTime(apply.at),
    count: apply.addresses.length,
  });
}

function secretText(status: TillGatewayStatus): string {
  switch (secretStateOf(status)) {
    case 'ok':
      return t('tills.line_secret_ok');
    case 'too_open':
      return t('tills.line_secret_too_open');
    case 'unknown':
      return t('tills.line_secret_unknown');
  }
}

function edgeText(state: ReturnType<typeof edgeStateOf>): string {
  switch (state) {
    case 'admitted':
      return t('tills.edge_admitted');
    case 'not_admitted':
      return t('tills.edge_not_admitted');
    case 'unknown':
      return t('tills.edge_unknown');
  }
}

function EdgeBadge({ state }: { state: ReturnType<typeof edgeStateOf> }) {
  const tone = state === 'admitted' ? 'success' : state === 'unknown' ? 'neutral' : 'warning';
  return <Badge tone={tone}>{edgeText(state)}</Badge>;
}

function AddressList({ title, addresses }: { title: string; addresses: string[] }) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-xs font-medium text-muted-text">{title}</span>
      {addresses.length === 0 ? (
        <span className="text-sm text-text-subtle">{t('tills.none')}</span>
      ) : (
        <ul className="flex flex-col gap-1">
          {addresses.map((address) => (
            <li key={address} dir="ltr" className="font-mono text-sm">
              {address}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TillsScreen() {
  const qc = useQueryClient();
  const canEdit = useAuth((s) => s.hasPermission('settings.edit'));

  const statusQuery = useQuery({ queryKey: ['tills', 'status'], queryFn: getTillStatus });
  const branchesQuery = useQuery({ queryKey: ['branches'], queryFn: listBranches });

  const [addOpen, setAddOpen] = useState(false);
  const [addLabel, setAddLabel] = useState('');
  const [addAddress, setAddAddress] = useState('');
  const [editTarget, setEditTarget] = useState<TillStatusRow | null>(null);
  const [editLabel, setEditLabel] = useState('');
  const [deactivateTarget, setDeactivateTarget] = useState<TillStatusRow | null>(null);
  const [lanConfirm, setLanConfirm] = useState(false);
  // The printer editor. One till at a time, opened from that till's row.
  const [printerTarget, setPrinterTarget] = useState<TillStatusRow | null>(null);
  const [printerHost, setPrinterHost] = useState('');
  const [printerPort, setPrinterPort] = useState('9100');
  const [printerLabel, setPrinterLabel] = useState('');
  const [printerClearConfirm, setPrinterClearConfirm] = useState(false);
  const [printerTest, setPrinterTest] = useState<TillPrinterTestResult | null>(null);
  const [editAddress, setEditAddress] = useState('');

  const refresh = () => qc.invalidateQueries({ queryKey: ['tills', 'status'] });

  const addMut = useMutation({
    mutationFn: () =>
      createTill({
        label: addLabel.trim(),
        ...(addAddress.trim() ? { client_address: addAddress.trim() } : {}),
      }),
    onSuccess: () => {
      setAddOpen(false);
      setAddLabel('');
      setAddAddress('');
      toast.success(t('tills.add_ok'));
      void refresh();
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const editMut = useMutation({
    mutationFn: () =>
      updateTill(editTarget!.id, {
        label: editLabel.trim(),
        // Only sent when it changed: re-pointing a counter re-syncs the gateway
        // allowlist, and there is no reason to touch the edge for a rename.
        ...(editAddress.trim() && editAddress.trim() !== editTarget!.client_address
          ? { client_address: editAddress.trim() }
          : {}),
      }),
    onSuccess: (_data, _vars) => {
      const moved = editAddress.trim() && editAddress.trim() !== editTarget?.client_address;
      setEditTarget(null);
      toast.success(t(moved ? 'tills.address_updated' : 'tills.saved_ok'));
      void refresh();
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const openPrinter = (till: TillStatusRow) => {
    setPrinterTarget(till);
    setPrinterHost(till.printer?.host ?? '');
    setPrinterPort(String(till.printer?.port ?? 9100));
    setPrinterLabel(till.printer?.label ?? '');
    setPrinterTest(null);
  };

  const printerMut = useMutation({
    mutationFn: () =>
      setTillPrinter(printerTarget!.client_address, {
        printer_host: printerHost.trim(),
        printer_port: Number(printerPort) || 9100,
        label: printerLabel.trim() || null,
      }),
    onSuccess: () => {
      setPrinterTarget(null);
      toast.success(t('tills.printer_saved'));
      void refresh();
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const printerClearMut = useMutation({
    mutationFn: () => clearTillPrinter(printerTarget!.client_address),
    onSuccess: () => {
      setPrinterClearConfirm(false);
      setPrinterTarget(null);
      toast.success(t('tills.printer_cleared'));
      void refresh();
    },
    onError: (e) => {
      setPrinterClearConfirm(false);
      toast.error(formatApiErrorMessage(e));
    },
  });

  const printerTestMut = useMutation({
    mutationFn: () => testTillPrinter(printerTarget!.client_address),
    onSuccess: (result) => {
      setPrinterTest(result);
      toast.success(t('tills.printer_test_ok', { bytes: String(result.bytes) }));
    },
    onError: (e) => {
      setPrinterTest(null);
      toast.error(formatApiErrorMessage(e));
    },
  });

  const activeMut = useMutation({
    mutationFn: ({ id, isActive }: { id: string; isActive: boolean }) =>
      updateTill(id, { is_active: isActive }),
    onSuccess: (_data, vars) => {
      setDeactivateTarget(null);
      toast.success(t(vars.isActive ? 'tills.reactivated_ok' : 'tills.deactivated_ok'));
      void refresh();
    },
    onError: (e) => {
      // A refusal (409 last active till, 503 gateway did not reload) leaves the
      // row as it was; the dialog closes so the toast is what the operator sees.
      setDeactivateTarget(null);
      toast.error(formatApiErrorMessage(e));
    },
  });

  const lanMut = useMutation({
    mutationFn: (enabled: boolean) => setLanAccess(enabled),
    onSuccess: (_data, enabled) => {
      setLanConfirm(false);
      toast.success(t(enabled ? 'tills.lan_on_ok' : 'tills.lan_off_ok'));
      void refresh();
    },
    onError: (e) => {
      setLanConfirm(false);
      toast.error(formatApiErrorMessage(e));
    },
  });

  const status = statusQuery.data;
  const branchName = (id: string) =>
    branchesQuery.data?.find((branch) => branch.id === id)?.name ?? t('tills.branch_default');

  const deactivationBody = (kind: DeactivationKind): string =>
    kind === 'last_active' ? t('tills.deactivate_last_body') : t('tills.deactivate_confirm_body');

  if (statusQuery.isLoading) {
    return (
      <div className="flex justify-center py-12">
        <Spinner />
      </div>
    );
  }

  if (statusQuery.isError || !status) {
    return (
      <div className="mx-auto max-w-md space-y-4 py-12 text-center">
        <p className="font-medium text-danger">{formatApiErrorMessage(statusQuery.error)}</p>
        <Button variant="outline" onClick={() => statusQuery.refetch()}>
          {t('common.retry')}
        </Button>
      </div>
    );
  }

  const gatewayState = stateOf(status);
  const gatewayReason = reasonOf(status);
  const divergence = divergenceOf(status);
  const lanOn = status.gateway.lan_access === 'on';
  const deactivationKind = deactivateTarget
    ? deactivationOf(status, deactivateTarget)
    : ('allowed' as DeactivationKind);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">{t('tills.title')}</h1>
          <p className="max-w-3xl text-sm opacity-70">{t('tills.subtitle')}</p>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone="neutral">
            {t('tills.counts', { active: status.counts.active, total: status.counts.total })}
          </Badge>
          <Button variant="outline" size="sm" onClick={() => void statusQuery.refetch()}>
            {t('tills.refresh')}
          </Button>
        </div>
      </div>

      {/* The verdict, and the facts it was decided from. */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <span>{t('tills.gateway_card_title')}</span>
            <Badge tone={BADGE_TONE[toneOf(gatewayState)]}>{stateTitle(gatewayState)}</Badge>
          </CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <p className="text-sm text-text-secondary">{stateDetail(gatewayState)}</p>
          {gatewayState === 'RUNNING' ? null : (
            <p className="text-sm font-medium text-text">
              {t('tills.state_reason')}
              {': '}
              {reasonText(gatewayReason)}
            </p>
          )}

          <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_gateway')}</dt>
              <dd className="text-start">
                {status.gateway.enabled
                  ? t('tills.line_gateway_on', { listen: status.gateway.listen ?? '—' })
                  : t('tills.line_gateway_off')}
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_lan')}</dt>
              <dd>{t(lanOn ? 'tills.line_lan_on' : 'tills.line_lan_off')}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_helper')}</dt>
              <dd className="text-start">{helperText(status)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_config')}</dt>
              <dd className="text-start">{configText(status)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_registry')}</dt>
              <dd className="text-start">{registryText(status)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_apply')}</dt>
              <dd className="text-start">{lastApplyText(status)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_process')}</dt>
              <dd className="text-start">{processText(status)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_validation')}</dt>
              <dd className="text-start">{validationText(status)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-text">{t('tills.line_secret')}</dt>
              <dd className="text-start">
                {secretText(status)}
                {status.secret?.path ? (
                  <span dir="ltr" className="mt-1 block font-mono text-xs text-muted-text">
                    {status.secret.path}
                  </span>
                ) : null}
              </dd>
            </div>
          </dl>

          {divergence ? (
            <div className="rounded-md border border-warning-border bg-warning-soft p-3">
              <p className="mb-2 text-sm font-medium text-warning-text">
                {t('tills.divergence_title')}
              </p>
              <div className="grid items-start gap-4 sm:grid-cols-2">
                <AddressList title={t('tills.divergence_stray')} addresses={divergence.stray} />
                <AddressList title={t('tills.divergence_missing')} addresses={divergence.missing} />
              </div>
            </div>
          ) : null}

          {divergence === null &&
          (status.divergence.state === 'in_sync' || status.config.mode === 'allowlist') ? (
            <div className="grid items-start gap-4 sm:grid-cols-2">
              <AddressList
                title={t('tills.divergence_admitted')}
                addresses={status.config.admits ?? []}
              />
              <AddressList
                title={t('tills.divergence_expected')}
                addresses={status.registry.admits}
              />
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* The administrative switch: the only supported way to serve nobody. */}
      <Card>
        <CardHeader>
          <CardTitle>{t('tills.lan_title')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center justify-between gap-3">
          <div className="max-w-xl">
            <Badge tone={lanOn ? 'success' : 'neutral'}>
              {t(lanOn ? 'tills.line_lan_on' : 'tills.line_lan_off')}
            </Badge>
            <p className="mt-2 text-sm text-text-secondary">{t('tills.lan_hint')}</p>
          </div>
          {canEdit ? (
            <Button
              variant={lanOn ? 'outline' : 'primary'}
              disabled={lanMut.isPending}
              onClick={() => (lanOn ? setLanConfirm(true) : lanMut.mutate(true))}
            >
              {lanMut.isPending
                ? t('tills.saving')
                : t(lanOn ? 'tills.lan_turn_off' : 'tills.lan_turn_on')}
            </Button>
          ) : null}
        </CardContent>
      </Card>

      {/* The registry itself. */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center justify-between gap-3">
            <span>{t('tills.list_title')}</span>
            {canEdit ? (
              <Button size="sm" onClick={() => setAddOpen(true)}>
                {t('tills.add')}
              </Button>
            ) : null}
          </CardTitle>
        </CardHeader>
        <CardContent>
          <QueryState
            isLoading={false}
            isError={false}
            onRetry={() => void statusQuery.refetch()}
            isEmpty={status.tills.length === 0}
            emptyText={t('tills.empty')}
            emptyAction={
              canEdit ? (
                <Button size="sm" onClick={() => setAddOpen(true)}>
                  {t('tills.empty_action')}
                </Button>
              ) : undefined
            }
            errorText={formatApiErrorMessage(statusQuery.error)}
            retryLabel={t('common.retry')}
          >
            <div className="overflow-x-auto">
              <table className="w-full text-start text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-text">
                    <th className="p-2 text-start">{t('tills.col_label')}</th>
                    <th className="p-2 text-start">{t('tills.col_code')}</th>
                    <th className="p-2 text-start">{t('tills.col_branch')}</th>
                    <th className="p-2 text-start">{t('tills.col_address')}</th>
                    <th className="p-2 text-start">{t('tills.col_state')}</th>
                    <th className="p-2 text-start">{t('tills.col_edge')}</th>
                    <th className="p-2 text-start">{t('tills.col_printer')}</th>
                    <th className="p-2 text-start">{t('tills.col_last_seen')}</th>
                    <th className="p-2" />
                  </tr>
                </thead>
                <tbody>
                  {status.tills.map((till) => (
                    <tr key={till.id} className="border-b border-border/60">
                      <td className="p-2 font-medium">{till.label}</td>
                      <td className="p-2 font-mono text-xs">{till.code}</td>
                      <td className="p-2">{branchName(till.branch_id)}</td>
                      <td className="p-2 font-mono text-xs" dir="ltr">
                        {till.client_address}
                      </td>
                      <td className="p-2">
                        <Badge tone={till.is_active ? 'success' : 'neutral'}>
                          {t(till.is_active ? 'tills.state_active' : 'tills.state_inactive')}
                        </Badge>
                      </td>
                      <td className="p-2">
                        <EdgeBadge state={edgeStateOf(status, till)} />
                      </td>
                      <td className="p-2 text-xs">
                        <div className="flex flex-col gap-1">
                          <span dir="ltr">
                            {till.printer
                              ? t('tills.printer_value', {
                                  host: till.printer.host,
                                  port: till.printer.port,
                                })
                              : t('tills.printer_unset')}
                          </span>
                          {printerMovedFrom(till.printer, till.client_address) ? (
                            <span className="text-[11px] text-muted-text">
                              {t('tills.printer_moved', {
                                address: printerMovedFrom(till.printer, till.client_address) ?? '',
                              })}
                            </span>
                          ) : null}
                          {canEdit ? (
                            <Button size="sm" variant="outline" onClick={() => openPrinter(till)}>
                              {t('tills.printer_action')}
                            </Button>
                          ) : null}
                        </div>
                      </td>
                      <td className="p-2 text-xs">
                        {till.last_activity
                          ? t('tills.last_seen_value', {
                              at: formatDateTime(till.last_activity.at),
                            })
                          : '—'}
                      </td>
                      <td className="p-2">
                        {canEdit ? (
                          <div className="flex justify-end gap-2">
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => {
                                setEditTarget(till);
                                setEditLabel(till.label);
                                setEditAddress(till.client_address);
                              }}
                            >
                              {t('tills.edit')}
                            </Button>
                            {till.is_active ? (
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => setDeactivateTarget(till)}
                              >
                                {t('tills.deactivate')}
                              </Button>
                            ) : (
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={activeMut.isPending}
                                onClick={() => activeMut.mutate({ id: till.id, isActive: true })}
                              >
                                {t('tills.reactivate')}
                              </Button>
                            )}
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </QueryState>
        </CardContent>
      </Card>

      <Modal open={addOpen} onClose={() => setAddOpen(false)} title={t('tills.add_title')}>
        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="till-label">{t('tills.add_label')}</Label>
            <Input
              id="till-label"
              value={addLabel}
              onChange={(e) => setAddLabel(e.target.value)}
              maxLength={60}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="till-address">{t('tills.add_address')}</Label>
            <Input
              id="till-address"
              value={addAddress}
              onChange={(e) => setAddAddress(e.target.value)}
              dir="ltr"
              maxLength={64}
            />
            <p className="text-xs text-muted-text">{t('tills.add_address_hint')}</p>
          </div>
          {!addLabel.trim() ? (
            <p className="text-xs text-muted-text">{t('tills.add_need_label')}</p>
          ) : null}
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              {t('tills.cancel')}
            </Button>
            <Button disabled={addMut.isPending || !addLabel.trim()} onClick={() => addMut.mutate()}>
              {addMut.isPending ? t('tills.saving') : t('tills.add')}
            </Button>
          </div>
        </div>
      </Modal>

      <Modal
        open={editTarget !== null}
        onClose={() => setEditTarget(null)}
        title={t('tills.edit_title')}
      >
        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="till-edit-label">{t('tills.add_label')}</Label>
            <Input
              id="till-edit-label"
              value={editLabel}
              onChange={(e) => setEditLabel(e.target.value)}
              maxLength={60}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="till-edit-address">{t('tills.edit_address')}</Label>
            <Input
              id="till-edit-address"
              value={editAddress}
              onChange={(e) => setEditAddress(e.target.value)}
              dir="ltr"
              maxLength={64}
            />
            <p className="text-xs text-muted-text">{t('tills.edit_address_hint')}</p>
          </div>
          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button variant="outline" onClick={() => setEditTarget(null)}>
              {t('tills.cancel')}
            </Button>
            <Button
              disabled={editMut.isPending || !editLabel.trim()}
              onClick={() => editMut.mutate()}
            >
              {editMut.isPending ? t('tills.saving') : t('common.save')}
            </Button>
          </div>
        </div>
      </Modal>

      <Modal
        open={printerTarget !== null}
        onClose={() => setPrinterTarget(null)}
        title={t('tills.printer_title', { label: printerTarget?.label ?? '' })}
      >
        <div className="space-y-4">
          <p className="text-xs text-muted-text">{t('tills.printer_hint')}</p>
          <div className="space-y-2">
            <Label htmlFor="printer-host">{t('tills.printer_host')}</Label>
            <Input
              id="printer-host"
              value={printerHost}
              onChange={(e) => setPrinterHost(e.target.value)}
              dir="ltr"
              maxLength={255}
              placeholder="192.168.1.60"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-2">
              <Label htmlFor="printer-port">{t('tills.printer_port')}</Label>
              <Input
                id="printer-port"
                value={printerPort}
                onChange={(e) => setPrinterPort(e.target.value)}
                dir="ltr"
                inputMode="numeric"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="printer-label">{t('tills.printer_label')}</Label>
              <Input
                id="printer-label"
                value={printerLabel}
                onChange={(e) => setPrinterLabel(e.target.value)}
                maxLength={60}
              />
            </div>
          </div>
          <p className="text-xs text-muted-text">
            {status?.device_default.printer_host
              ? `${t('tills.printer_device_default')}: ${status.device_default.printer_host}:${status.device_default.printer_port}`
              : t('tills.printer_device_default_unset')}
          </p>
          <p className="text-xs text-muted-text">{t('tills.printer_discovery_note')}</p>
          {printerTest ? (
            <div className="space-y-1 rounded-md border border-border p-3 text-xs">
              <p className="font-medium">
                {t('tills.printer_test_ok', { bytes: String(printerTest.bytes) })}
              </p>
              {testVerdict(printerTest) === 'boxes' ? (
                <p className="text-warning">
                  {t('tills.printer_test_boxes', { count: String(printerTest.unsupported_chars) })}
                </p>
              ) : null}
            </div>
          ) : null}
          {!printerHost.trim() ? (
            <p className="text-xs text-muted-text">{t('tills.printer_need_host')}</p>
          ) : null}
          <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-4">
            {canTestPrinter(printerTarget?.printer) ? (
              <Button
                variant="outline"
                disabled={printerTestMut.isPending}
                onClick={() => printerTestMut.mutate()}
              >
                {printerTestMut.isPending ? t('tills.printer_testing') : t('tills.printer_test')}
              </Button>
            ) : null}
            {printerTarget?.printer ? (
              <Button variant="outline" onClick={() => setPrinterClearConfirm(true)}>
                {t('tills.printer_clear')}
              </Button>
            ) : null}
            <Button variant="outline" onClick={() => setPrinterTarget(null)}>
              {t('tills.cancel')}
            </Button>
            <Button
              disabled={printerMut.isPending || !printerHost.trim()}
              onClick={() => printerMut.mutate()}
            >
              {printerMut.isPending ? t('tills.saving') : t('common.save')}
            </Button>
          </div>
        </div>
      </Modal>

      <ConfirmDialog
        open={printerClearConfirm}
        onClose={() => setPrinterClearConfirm(false)}
        onConfirm={() => printerClearMut.mutate()}
        title={t('tills.printer_clear_title', { label: printerTarget?.label ?? '' })}
        message={t('tills.printer_clear_body')}
        confirmLabel={t('tills.printer_clear')}
        cancelLabel={t('tills.cancel')}
        pending={printerClearMut.isPending}
        danger
      />

      <ConfirmDialog
        open={deactivateTarget !== null}
        onClose={() => setDeactivateTarget(null)}
        onConfirm={() =>
          deactivateTarget && activeMut.mutate({ id: deactivateTarget.id, isActive: false })
        }
        title={
          deactivationKind === 'last_active'
            ? t('tills.deactivate_last_title')
            : t('tills.deactivate_confirm_title', { label: deactivateTarget?.label ?? '' })
        }
        message={deactivateTarget ? deactivationBody(deactivationKind) : ''}
        confirmLabel={t('tills.deactivate')}
        cancelLabel={t('tills.cancel')}
        pending={activeMut.isPending}
        danger={deactivationKind !== 'last_active'}
      />

      <ConfirmDialog
        open={lanConfirm}
        onClose={() => setLanConfirm(false)}
        onConfirm={() => lanMut.mutate(false)}
        title={t('tills.lan_confirm_title')}
        message={t('tills.lan_confirm_body')}
        confirmLabel={t('tills.lan_turn_off')}
        cancelLabel={t('tills.cancel')}
        pending={lanMut.isPending}
      />
    </div>
  );
}

export default function TillsPage() {
  return (
    <RequirePermission permission="settings.view">
      <TillsScreen />
    </RequirePermission>
  );
}

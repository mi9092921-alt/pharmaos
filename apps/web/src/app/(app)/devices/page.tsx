'use client';

/**
 * Desktop pairing + device administration (plan §5.2).
 *
 * The manager starts a pairing, the phone scans the QR, both screens show the
 * same six digits, and only a decision made here makes the handset trusted.
 * The QR carries the LAN address, the pairing code and the PharmaOS root the
 * phone will pin; when the gateway is not provisioned yet the page says so
 * instead of drawing a QR that leads nowhere.
 */
import {
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  PageHeader,
  Spinner,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import QRCode from 'qrcode';
import { useEffect, useState } from 'react';

import {
  approvePairing,
  listMobileDevices,
  listPendingPairings,
  rejectPairing,
  revokeAllMobileDevices,
  revokeMobileDevice,
  startDeviceReapproval,
  startPairing,
  type MobileDevice,
  type PairingStart,
} from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

function stateKey(state: MobileDevice['state']) {
  return `devices.state.${state}`;
}

function QrImage({ payload }: { payload: PairingStart['qr'] }) {
  const [svg, setSvg] = useState<string | null>(null);
  useEffect(() => {
    if (!payload) {
      setSvg(null);
      return;
    }
    let alive = true;
    QRCode.toString(JSON.stringify(payload), { type: 'svg', margin: 1, width: 240 })
      .then((out) => alive && setSvg(out))
      .catch(() => alive && setSvg(null));
    return () => {
      alive = false;
    };
  }, [payload]);
  if (!svg) return <Spinner />;
  // The SVG is generated locally from our own payload — no user input is rendered.
  return <div dangerouslySetInnerHTML={{ __html: svg }} />;
}

export default function DevicesPage() {
  const qc = useQueryClient();
  const [started, setStarted] = useState<PairingStart | null>(null);
  const [pendingRevoke, setPendingRevoke] = useState<
    { kind: 'one'; deviceId: string } | { kind: 'all' } | null
  >(null);

  const pending = useQuery({
    queryKey: ['devices', 'pending'],
    queryFn: listPendingPairings,
    refetchInterval: 3000,
  });
  const devices = useQuery({ queryKey: ['devices', 'list'], queryFn: listMobileDevices });

  const start = useMutation({
    mutationFn: startPairing,
    onSuccess: (data) => {
      setStarted(data);
      toast.success(t('devices.started_ok'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const decide = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      approve ? approvePairing(id) : rejectPairing(id),
    onSuccess: (_data, vars) => {
      toast.success(t(vars.approve ? 'devices.approved_ok' : 'devices.rejected_ok'));
      void qc.invalidateQueries({ queryKey: ['devices'] });
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const revoke = useMutation({
    mutationFn: (deviceId: string) => revokeMobileDevice(deviceId),
    onSuccess: () => {
      toast.success(t('devices.revoked_ok'));
      void qc.invalidateQueries({ queryKey: ['devices'] });
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const reapprove = useMutation({
    mutationFn: (deviceId: string) => startDeviceReapproval(deviceId),
    onSuccess: () => toast.success(t('devices.reapprove_ok')),
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const revokeAll = useMutation({
    mutationFn: revokeAllMobileDevices,
    onSuccess: () => {
      toast.success(t('devices.revoked_ok'));
      void qc.invalidateQueries({ queryKey: ['devices'] });
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title={t('devices.title')} description={t('devices.subtitle')} />

      <Card>
        <CardHeader>
          <CardTitle>{t('devices.start')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <Button onClick={() => start.mutate()} disabled={start.isPending}>
            {start.isPending ? t('devices.starting') : t('devices.start')}
          </Button>

          {started ? (
            <div className="flex flex-col gap-3 md:flex-row md:items-start">
              {started.qr_ready && started.qr ? (
                <QrImage payload={started.qr} />
              ) : (
                <p className="max-w-md text-sm text-warning">{t('devices.qr_not_ready')}</p>
              )}
              <div className="flex flex-col gap-2">
                <span className="text-sm opacity-70">{t('devices.code_label')}</span>
                <code className="rounded bg-surface-subtle px-3 py-2 text-lg tracking-widest">
                  {started.pair_code}
                </code>
                <span className="text-xs opacity-60">
                  {t('devices.expires_at')} {formatDateTime(started.expires_at)}
                </span>
                {started.qr_ready ? (
                  <span className="text-xs opacity-60">{t('devices.qr_hint')}</span>
                ) : null}
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('devices.pending_title')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {pending.isPending ? <Spinner /> : null}
          {pending.data?.items.length === 0 ? (
            <p className="text-sm opacity-70">{t('devices.pending_empty')}</p>
          ) : null}
          {pending.data?.items.map((item) => (
            <div
              key={item.pairing_id}
              className="flex flex-col gap-2 rounded border border-border p-3"
            >
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-2xl font-bold tracking-[0.3em]">
                  {item.verification_code}
                </span>
                <span className="text-sm opacity-70">
                  {item.platform ?? '—'} {item.model ? `· ${item.model}` : ''}
                </span>
              </div>
              <p className="text-xs opacity-60">{t('devices.verify_hint')}</p>
              <p className="text-xs opacity-60">
                {t('devices.thumbprint')}: <code>{item.key_thumbprint.slice(0, 16)}…</code>
              </p>
              <div className="flex gap-2">
                <Button
                  onClick={() => decide.mutate({ id: item.pairing_id, approve: true })}
                  disabled={decide.isPending}
                >
                  {t('devices.approve')}
                </Button>
                <Button
                  variant="outline"
                  onClick={() => decide.mutate({ id: item.pairing_id, approve: false })}
                  disabled={decide.isPending}
                >
                  {t('devices.reject')}
                </Button>
              </div>
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('devices.devices_title')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {devices.isPending ? <Spinner /> : null}
          {devices.data?.items.length === 0 ? (
            <p className="text-sm opacity-70">{t('devices.devices_empty')}</p>
          ) : null}
          {devices.data?.items.map((device) => (
            <div
              key={device.device_id}
              className="flex flex-wrap items-center justify-between gap-2 rounded border border-border p-3"
            >
              <div className="flex flex-col">
                <span className="font-semibold">
                  {device.label ?? device.model ?? device.platform ?? device.device_id.slice(0, 8)}
                </span>
                <span className="text-xs opacity-60">
                  {t('devices.thumbprint')}: <code>{device.key_thumbprint.slice(0, 16)}…</code>
                </span>
                {device.approved_by ? (
                  <span className="text-xs opacity-60">
                    {t('devices.approved_by')}: {device.approved_by}
                  </span>
                ) : null}
                {device.last_seen_at ? (
                  <span className="text-xs opacity-60">
                    {t('devices.last_seen')}: {formatDateTime(device.last_seen_at)}
                  </span>
                ) : null}
              </div>
              <div className="flex items-center gap-2">
                <span
                  className={
                    device.state === 'approved'
                      ? 'rounded bg-success-soft-strong px-2 py-1 text-xs text-success-text'
                      : 'rounded bg-surface-muted px-2 py-1 text-xs'
                  }
                >
                  {t(stateKey(device.state))}
                </span>
                {device.state === 'pending_reapproval' ? (
                  <Button
                    variant="outline"
                    onClick={() => reapprove.mutate(device.device_id)}
                    disabled={reapprove.isPending}
                  >
                    {t('devices.reapprove')}
                  </Button>
                ) : null}
                {device.state !== 'revoked' ? (
                  <Button
                    variant="outline"
                    onClick={() => setPendingRevoke({ kind: 'one', deviceId: device.device_id })}
                    disabled={revoke.isPending}
                  >
                    {t('devices.revoke')}
                  </Button>
                ) : null}
              </div>
            </div>
          ))}
          {reapprove.data ? (
            <div className="flex flex-col gap-1 rounded border border-warning-border bg-warning-soft p-3">
              <span className="text-2xl font-bold tracking-[0.3em]">{reapprove.data.code}</span>
              <span className="text-xs opacity-70">{t('devices.reapprove_hint')}</span>
            </div>
          ) : null}
          {devices.data && devices.data.items.length > 0 ? (
            <Button
              variant="outline"
              onClick={() => setPendingRevoke({ kind: 'all' })}
              disabled={revokeAll.isPending}
            >
              {t('devices.revoke_all')}
            </Button>
          ) : null}
        </CardContent>
      </Card>

      <ConfirmDialog
        open={pendingRevoke !== null}
        onClose={() => setPendingRevoke(null)}
        onConfirm={() => {
          const target = pendingRevoke;
          setPendingRevoke(null);
          if (!target) return;
          if (target.kind === 'all') revokeAll.mutate();
          else revoke.mutate(target.deviceId);
        }}
        title={pendingRevoke?.kind === 'all' ? t('devices.revoke_all') : t('devices.revoke')}
        message={t('devices.revoke_confirm')}
        confirmLabel={pendingRevoke?.kind === 'all' ? t('devices.revoke_all') : t('devices.revoke')}
        cancelLabel={t('tills.cancel')}
        pending={revoke.isPending || revokeAll.isPending}
      />
    </div>
  );
}

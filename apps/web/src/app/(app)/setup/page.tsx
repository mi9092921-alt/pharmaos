'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Spinner,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';

import { LicenseUploadButton } from '@/components/license-upload';
import {
  ApiRequestError,
  configurePrinter,
  discoverPrinters,
  confirmPrinterTest,
  createTill,
  finishSetup,
  getCurrentTill,
  getPrinterState,
  getSetupReadiness,
  getWorkbookImport,
  retryWorkbookImport,
  startWorkbookImport,
  testPrinter,
  type DiscoveredPrinter,
  type PrinterTestState,
  type ReadinessCheck,
  type WorkbookImportJob,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { listSeparator } from '@/lib/format';
import { t } from '@/lib/i18n';
import { SETUP_STEP_KEYS, stepForNextAction, stepIndex } from '@/lib/setup-steps';
import { toast } from '@/lib/toast-store';

/**
 * Counter setup — the screen a pharmacy owner runs once, with no developer.
 *
 * Design rules from the brief, applied literally:
 *   * Arabic first, one action per step. The step shown is the FIRST thing the
 *     device says is missing, so nobody has to work out the order.
 *   * No codes, no file paths, no commands on screen. Errors are sentences that
 *     say what to do next (the code only goes to the console).
 *   * No green unless the device verified it. The last step reads the same
 *     readiness report the finish gate uses, and "finish" is refused while
 *     anything blocking is open — the button and the server agree.
 *
 * The printer step is the one that cannot be finished by software: it prints a
 * real Arabic sheet and asks the person holding it. That answer is recorded, and
 * a new test clears it, because a confirmation is about the paper it was given.
 */

function errorText(error: unknown): string {
  if (error instanceof ApiRequestError) {
    const key = `errors.${error.code}`;
    const translated = t(key);
    // t() returns the key itself when it has no entry.
    return translated === key ? t('setup.errors.generic') : translated;
  }
  return t('setup.errors.generic');
}

function StatusBadge({ status }: { status: ReadinessCheck['status'] }) {
  const tone =
    status === 'verified'
      ? 'success'
      : status === 'warning'
        ? 'warning'
        : status === 'failed'
          ? 'danger'
          : 'neutral';
  return <Badge tone={tone}>{t(`setup.status.${status}`)}</Badge>;
}

export default function SetupPage() {
  const qc = useQueryClient();
  const canFinish = useAuth((s) => s.hasPermission('settings.users'));
  const [label, setLabel] = useState('');
  const [host, setHost] = useState('');
  const [port, setPort] = useState('9100');
  const [job, setJob] = useState<WorkbookImportJob | null>(null);
  // The address fields are the fallback, not the first thing on screen: they
  // open only when the scan did not find the printer.
  const [manualPrinter, setManualPrinter] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const readinessQuery = useQuery({ queryKey: ['setup-readiness'], queryFn: getSetupReadiness });
  const printerQuery = useQuery({ queryKey: ['printer-state'], queryFn: getPrinterState });
  const tillQuery = useQuery({ queryKey: ['current-till'], queryFn: getCurrentTill });
  // The scan takes a few seconds and changes nothing, so it is cached and re-run
  // only when the person asks. Nothing is marked ready from it: finding a printer
  // is not printing on it.
  const discovery = useQuery({
    queryKey: ['printer-discovery'],
    queryFn: discoverPrinters,
    staleTime: 60_000,
  });

  const report = readinessQuery.data;
  const step = stepForNextAction(report?.next_action);
  const current = stepIndex(step) + 1;

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['setup-readiness'] });
    void qc.invalidateQueries({ queryKey: ['printer-state'] });
    void qc.invalidateQueries({ queryKey: ['current-till'] });
  };

  // Prefill the printer fields with what the device already has, so a person
  // fixing a typo does not retype the address.
  const printer = printerQuery.data;
  useEffect(() => {
    if (printer?.target.configured && !host) {
      setHost(printer.target.host ?? '');
      setPort(String(printer.target.port ?? 9100));
    }
  }, [printer, host]);

  // Poll the import while it runs: it is a device job, not a request.
  useEffect(() => {
    if (!job || (job.status !== 'queued' && job.status !== 'running')) return;
    const id = window.setInterval(async () => {
      try {
        const next = await getWorkbookImport(job.id);
        setJob(next);
        if (next.status !== 'queued' && next.status !== 'running') {
          refresh();
        }
      } catch {
        // A failed poll is not a failed import; the next tick tries again.
      }
    }, 1500);
    return () => window.clearInterval(id);
  }, [job, qc]);

  const saveTill = useMutation({
    mutationFn: () => createTill({ label: label.trim() || undefined }),
    onSuccess: () => {
      toast.success(t('setup.till.saved'));
      setLabel('');
      refresh();
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const savePrinter = useMutation({
    mutationFn: () =>
      configurePrinter({ printer_host: host.trim(), printer_port: Number(port) || 9100 }),
    onSuccess: () => {
      toast.success(t('setup.printer.saved'));
      refresh();
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const choosePrinter = useMutation({
    mutationFn: (found: DiscoveredPrinter) => {
      const target = found.raw_port ?? 9100;
      setHost(found.host);
      setPort(String(target));
      return configurePrinter({ printer_host: found.host, printer_port: target });
    },
    onSuccess: () => {
      toast.success(t('setup.printer.saved'));
      refresh();
      void qc.invalidateQueries({ queryKey: ['printer-discovery'] });
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const printTest = useMutation({
    mutationFn: testPrinter,
    onSuccess: (result) => {
      toast.success(t('setup.printer.sent'));
      if (result.unsupported_chars > 0) {
        // Characters the printer has no glyph for print as boxes: the sheet is
        // not right even though the bytes went out.
        toast.error(t('setup.printer.why.owner_said_no'));
      }
      refresh();
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const confirm = useMutation({
    mutationFn: (printedOk: boolean) => confirmPrinterTest(printedOk),
    onSuccess: (_result, printedOk) => {
      if (printedOk) {
        toast.success(t('setup.printer.verified'));
      } else {
        toast.error(t('setup.printer.why.owner_said_no'));
      }
      refresh();
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const upload = useMutation({
    mutationFn: (file: File) => startWorkbookImport(file),
    onSuccess: (result) => {
      setJob(result);
      if (!result.started) toast.success(t('setup.catalog.already'));
    },
    onError: (e) => toast.error(errorText(e)),
  });

  const retry = useMutation({
    mutationFn: (id: string) => retryWorkbookImport(id),
    onSuccess: (result) => setJob(result),
    onError: (e) => toast.error(errorText(e)),
  });

  const finish = useMutation({
    mutationFn: finishSetup,
    onSuccess: () => {
      toast.success(t('setup.ready.finished'));
      refresh();
    },
    onError: (e) => {
      // The server refuses to finish while something blocking is open, and says
      // which keys. A generic "something went wrong" would leave the owner with
      // no idea what to do, so name the open items in his own words instead.
      const open = (report?.checks ?? []).filter(
        (check) => check.blocking && (check.status === 'pending' || check.status === 'failed'),
      );
      if (open.length > 0) {
        toast.error(
          t('setup.ready.not_yet', {
            items: open.map((check) => t(`setup.check.${check.key}`)).join(listSeparator()),
          }),
        );
        return;
      }
      toast.error(errorText(e));
    },
  });

  const onFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (file) upload.mutate(file);
  };

  const test = printer?.test;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-text">{t('setup.title')}</h1>
        <p className="mt-1 text-sm text-muted-text">{t('setup.intro')}</p>
      </div>

      <ol className="flex flex-wrap items-center gap-2 text-xs text-muted-text">
        {SETUP_STEP_KEYS.map((key, index) => {
          const done = index < stepIndex(step);
          const active = index === stepIndex(step);
          return (
            <li key={key} className="flex items-center gap-2">
              <span
                className={
                  'flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-bold ' +
                  (done
                    ? 'border-success bg-success-soft text-success'
                    : active
                      ? 'border-primary-500 bg-primary-50 text-primary-700'
                      : 'border-border bg-surface-elevated text-text-subtle')
                }
              >
                {done ? '✓' : index + 1}
              </span>
              <span className={active ? 'font-semibold text-text' : ''}>
                {t(`setup.step.${key}`)}
              </span>
              {index < SETUP_STEP_KEYS.length - 1 && <span className="text-border-strong">—</span>}
            </li>
          );
        })}
      </ol>

      {readinessQuery.isPending && (
        <Card>
          <CardContent className="flex items-center gap-3 pt-6 text-sm text-muted-text">
            <Spinner /> {t('setup.loading')}
          </CardContent>
        </Card>
      )}

      {/* 1 — the licence */}
      {step === 'license' && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              {t('setup.step_of', { n: current, total: SETUP_STEP_KEYS.length })} ·{' '}
              {t('setup.step.license')}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 pt-0">
            <p className="text-sm text-text-secondary">{t('setup.license.body')}</p>
            <LicenseUploadButton onActivated={refresh} />
          </CardContent>
        </Card>
      )}

      {/* 2 — the counter */}
      {step === 'till' && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              {t('setup.step_of', { n: current, total: SETUP_STEP_KEYS.length })} ·{' '}
              {t('setup.step.till')}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 pt-0">
            <p className="text-sm text-text-secondary">{t('setup.till.body')}</p>
            {tillQuery.data?.till ? (
              <p className="text-sm text-success">
                {t('setup.till.exists', { label: tillQuery.data.till.label })}
              </p>
            ) : (
              <>
                <div className="space-y-2">
                  <Label htmlFor="till-label">{t('setup.till.label')}</Label>
                  <Input
                    id="till-label"
                    value={label}
                    placeholder={t('setup.till.placeholder')}
                    onChange={(e) => setLabel(e.target.value)}
                  />
                </div>
                <Button size="lg" disabled={saveTill.isPending} onClick={() => saveTill.mutate()}>
                  {saveTill.isPending ? <Spinner /> : null}
                  {t('setup.till.save')}
                </Button>
              </>
            )}
          </CardContent>
        </Card>
      )}

      {/* 3 — the printer: found, not typed */}
      {step === 'printer' && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              {t('setup.step_of', { n: current, total: SETUP_STEP_KEYS.length })} ·{' '}
              {t('setup.step.printer')}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 pt-0">
            <p className="text-sm text-text-secondary">{t('setup.printer.find_body')}</p>

            {discovery.isPending ? (
              <p className="flex items-center gap-2 text-sm text-text-secondary">
                <Spinner /> {t('setup.printer.searching')}
              </p>
            ) : null}

            {discovery.data ? (
              discovery.data.reason === 'no_local_network' ? (
                <p className="rounded-md bg-warning-soft p-3 text-sm text-warning-text">
                  {t('setup.printer.no_network')}
                </p>
              ) : discovery.data.printers.length === 0 ? (
                <div className="rounded-md bg-warning-soft p-3 text-sm text-warning-text">
                  <p className="font-medium">{t('setup.printer.none_title')}</p>
                  <p className="mt-1">{t('setup.printer.none_help')}</p>
                </div>
              ) : (
                <ul className="divide-y divide-border-subtle">
                  {discovery.data.printers.map((found) => (
                    <li
                      key={found.host}
                      className="flex flex-wrap items-center justify-between gap-3 py-3"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-medium text-text">
                          {found.name ?? t('setup.printer.unnamed', { host: found.host })}
                        </p>
                        <p className="text-xs text-muted-text">
                          {found.state === 'ready'
                            ? t('setup.printer.state_ready')
                            : t('setup.printer.state_needs_driver')}
                          {found.is_configured ? ` · ${t('setup.printer.current')}` : ''}
                        </p>
                      </div>
                      <Button
                        size="sm"
                        variant={found.is_configured ? 'outline' : 'primary'}
                        disabled={
                          found.state !== 'ready' || choosePrinter.isPending || found.is_configured
                        }
                        onClick={() => choosePrinter.mutate(found)}
                      >
                        {choosePrinter.isPending && choosePrinter.variables?.host === found.host ? (
                          <Spinner />
                        ) : null}
                        {found.is_configured
                          ? t('setup.printer.chosen')
                          : t('setup.printer.choose')}
                      </Button>
                    </li>
                  ))}
                </ul>
              )
            ) : null}

            {discovery.data ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={discovery.isFetching}
                onClick={() => void discovery.refetch()}
              >
                {discovery.isFetching ? <Spinner /> : null}
                {t('setup.printer.rescan')}
              </Button>
            ) : null}

            {manualPrinter ? (
              <div className="space-y-3 border-t border-border-subtle pt-4">
                <p className="text-sm text-text-secondary">{t('setup.printer.manual_help')}</p>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div className="space-y-2 sm:col-span-2">
                    <Label htmlFor="printer-host">{t('setup.printer.host')}</Label>
                    <Input
                      id="printer-host"
                      value={host}
                      dir="ltr"
                      placeholder="192.168.1.50"
                      onChange={(e) => setHost(e.target.value)}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="printer-port">{t('setup.printer.port')}</Label>
                    <Input
                      id="printer-port"
                      value={port}
                      dir="ltr"
                      onChange={(e) => setPort(e.target.value)}
                    />
                  </div>
                </div>
                <Button
                  variant="outline"
                  disabled={savePrinter.isPending || !host.trim()}
                  onClick={() => savePrinter.mutate()}
                >
                  {savePrinter.isPending ? <Spinner /> : null}
                  {t('setup.printer.save')}
                </Button>
              </div>
            ) : (
              <Button variant="ghost" size="sm" onClick={() => setManualPrinter(true)}>
                {t('setup.printer.not_found')}
              </Button>
            )}

            <div className="border-t border-border-subtle pt-4">
              <Button
                size="lg"
                disabled={printTest.isPending || !printer?.target.configured}
                onClick={() => printTest.mutate()}
              >
                {printTest.isPending ? <Spinner /> : null}
                {printTest.isPending ? t('setup.printer.testing') : t('setup.printer.test')}
              </Button>

              {test && (
                <TestOutcome
                  test={test}
                  onAnswer={(ok) => confirm.mutate(ok)}
                  busy={confirm.isPending}
                />
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* 4 — the item file */}
      {step === 'catalog' && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              {t('setup.step_of', { n: current, total: SETUP_STEP_KEYS.length })} ·{' '}
              {t('setup.step.catalog')}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 pt-0">
            <p className="text-sm text-text-secondary">{t('setup.catalog.body')}</p>
            <input ref={fileRef} type="file" accept=".xlsx" className="hidden" onChange={onFile} />
            <Button
              size="lg"
              disabled={
                upload.isPending ||
                (job !== null && (job.status === 'queued' || job.status === 'running'))
              }
              onClick={() => fileRef.current?.click()}
            >
              {upload.isPending ? <Spinner /> : null}
              {t('setup.catalog.choose')}
            </Button>

            {job && (job.status === 'queued' || job.status === 'running') && (
              <p className="flex items-center gap-2 text-sm text-text-secondary">
                <Spinner /> {t('setup.catalog.running')}
              </p>
            )}

            {job && job.status !== 'queued' && job.status !== 'running' && (
              <ImportOutcome
                job={job}
                onRetry={() => retry.mutate(job.id)}
                busy={retry.isPending}
              />
            )}
          </CardContent>
        </Card>
      )}

      {/* 5 — the verdict */}
      {step === 'ready' && report && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              {t('setup.step_of', { n: current, total: SETUP_STEP_KEYS.length })} ·{' '}
              {t('setup.step.ready')}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 pt-0">
            <p
              className={
                'text-lg font-bold ' +
                (report.overall === 'ready'
                  ? 'text-success'
                  : report.overall === 'ready_with_warnings'
                    ? 'text-warning'
                    : 'text-danger')
              }
            >
              {report.overall === 'ready'
                ? t('setup.ready.all_good')
                : report.overall === 'ready_with_warnings'
                  ? t('setup.ready.with_warnings')
                  : t('setup.ready.not_ready')}
            </p>

            <ul className="divide-y divide-border-subtle">
              {report.checks.map((check) => (
                <li
                  key={check.key}
                  className="flex items-center justify-between gap-3 py-2 text-sm"
                >
                  <span className="text-text-secondary">{t(`setup.check.${check.key}`)}</span>
                  <StatusBadge status={check.status} />
                </li>
              ))}
            </ul>

            {report.warnings.includes('tax_credentials') && (
              <p className="rounded-[var(--radius-md)] bg-warning-soft p-3 text-xs text-warning">
                {t('setup.warn.tax')}
              </p>
            )}
            {report.checks.some((c) => c.key === 'license' && c.status === 'warning') && (
              <p className="rounded-[var(--radius-md)] bg-warning-soft p-3 text-xs text-warning">
                {t('setup.warn.license_expiring')}
              </p>
            )}
            {report.open_blocking.includes('backup_key') && (
              <div className="space-y-2">
                <p className="text-sm text-text-secondary">{t('setup.backup_key.hint')}</p>
                <Link href="/settings" className="text-sm font-semibold text-primary-700 underline">
                  {t('setup.backup_key.open')}
                </Link>
              </div>
            )}

            {canFinish ? (
              <Button
                size="lg"
                // Pressable even while something is open: a dead button tells the
                // owner nothing, while a refused press answers him in plain Arabic
                // with the exact items still missing (and the server refuses
                // anyway, so this cannot produce a green state).
                disabled={finish.isPending || report.setup_complete}
                onClick={() => finish.mutate()}
              >
                {finish.isPending ? <Spinner /> : null}
                {report.setup_complete ? t('setup.ready.finished') : t('setup.ready.finish')}
              </Button>
            ) : (
              <p className="text-sm text-muted-text">{t('setup.ready.blocked')}</p>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/** What the device knows about the last test sheet, and the one question left. */
function TestOutcome({
  test,
  onAnswer,
  busy,
}: {
  test: PrinterTestState;
  onAnswer: (ok: boolean) => void;
  busy: boolean;
}) {
  if (test.verified) {
    return (
      <p className="mt-4 flex items-center gap-2 text-sm text-success">
        <Badge tone="success">{t('setup.status.verified')}</Badge>
        {t('setup.printer.verified')}
        {test.arabic_mode && (
          <span className="text-xs text-text-subtle">
            {t(`setup.printer.mode.${test.arabic_mode}`)}
          </span>
        )}
      </p>
    );
  }
  const reason = test.reason ?? 'never_tested';
  return (
    <div className="mt-4 space-y-3 rounded-[var(--radius-md)] bg-surface p-3">
      <p className="text-sm text-text-secondary">
        {t('setup.printer.not_verified')} — {t(`setup.printer.why.${reason}`)}
      </p>
      {test.sent_at && (
        <>
          <p className="text-sm font-semibold text-text">{t('setup.printer.ask')}</p>
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy} onClick={() => onAnswer(true)}>
              {t('setup.printer.yes')}
            </Button>
            <Button variant="outline" disabled={busy} onClick={() => onAnswer(false)}>
              {t('setup.printer.no')}
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

/** The import report, in the owner's words: how many items, how many held back. */
function ImportOutcome({
  job,
  onRetry,
  busy,
}: {
  job: WorkbookImportJob;
  onRetry: () => void;
  busy: boolean;
}) {
  if (job.status === 'failed') {
    return (
      <div className="space-y-3">
        <p className="text-sm text-danger">{t('setup.catalog.failed')}</p>
        {job.retryable && (
          <Button variant="outline" disabled={busy} onClick={onRetry}>
            {busy ? <Spinner /> : null}
            {t('setup.catalog.retry')}
          </Button>
        )}
      </div>
    );
  }
  if (job.status === 'already_imported') {
    return <p className="text-sm text-text-secondary">{t('setup.catalog.already')}</p>;
  }
  const counts = job.counts ?? {};
  return (
    <ul className="space-y-1 text-sm text-text-secondary">
      <li className="font-semibold text-success">
        {t('setup.catalog.done', { accepted: counts.accepted ?? 0 })}
      </li>
      {(counts.quarantined ?? 0) > 0 && (
        <li className="text-warning">
          {t('setup.catalog.quarantined', { count: counts.quarantined ?? 0 })}
        </li>
      )}
      {(counts.deduped ?? 0) > 0 && (
        <li className="text-muted-text">
          {t('setup.catalog.deduped', { count: counts.deduped ?? 0 })}
        </li>
      )}
      {(counts.facts_conflicting ?? 0) > 0 && (
        <li className="text-muted-text">
          {t('setup.catalog.conflicts', { count: counts.facts_conflicting ?? 0 })}
        </li>
      )}
    </ul>
  );
}

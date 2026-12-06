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
  Select,
  Spinner,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import {
  ApiRequestError,
  createBranch,
  createManualBackup,
  exportBackupKey,
  getLicenseStatus,
  getSettings,
  getTaxProfile,
  listBranches,
  putSettings,
  restoreBackup,
  updateTaxProfile,
  type BranchSettings,
} from '@/lib/api';
import {
  LicenseUploadButton,
  licenseStatusLabel,
  licenseStatusTone,
} from '@/components/license-upload';
import { useAuth } from '@/lib/auth-store';
import { getLocale } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

type Form = Omit<BranchSettings, 'id' | 'branch_id'>;

const BLANK: Form = {
  pharmacy_name: '',
  pharmacy_logo: null,
  license_number: '',
  address: '',
  phone: '',
  tax_registration_no: '',
  return_policy: '',
  thank_you_message: '',
  paper_size: '80mm',
  show_pharmacist_signature: false,
  show_qr_code: false,
  max_discount_percent: '0',
};

export default function SettingsPage() {
  const qc = useQueryClient();
  const canEdit = useAuth((s) => s.hasPermission('settings.edit'));
  const [form, setForm] = useState<Form>(BLANK);
  const [newBranchName, setNewBranchName] = useState('');

  const branchesQuery = useQuery({ queryKey: ['branches'], queryFn: listBranches });
  const branch = branchesQuery.data?.[0]; // Phase 1: single branch
  const branchId = branch?.id;

  const createBranchMut = useMutation({
    mutationFn: () => createBranch(newBranchName.trim()),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['branches'] });
      setNewBranchName('');
      toast.success(t('common.saved'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const settingsQuery = useQuery({
    queryKey: ['settings', branchId],
    queryFn: () => getSettings(branchId as string),
    enabled: !!branchId,
  });

  useEffect(() => {
    if (settingsQuery.data) {
      const { id: _id, branch_id: _b, ...rest } = settingsQuery.data;
      setForm({ ...BLANK, ...rest });
    }
  }, [settingsQuery.data]);

  const saveMut = useMutation({
    mutationFn: () => putSettings(branchId as string, form as unknown as Record<string, unknown>),
    onSuccess: () => {
      toast.success(t('common.saved'));
      qc.invalidateQueries({ queryKey: ['settings', branchId] });
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-12">
        <Spinner />
      </div>
    );
  }

  if (branchesQuery.isError) {
    return (
      <div className="mx-auto max-w-md py-12 text-center space-y-4">
        <p className="text-danger font-medium">{formatApiErrorMessage(branchesQuery.error)}</p>
        <Button variant="outline" onClick={() => branchesQuery.refetch()}>
          {t('common.retry')}
        </Button>
      </div>
    );
  }

  if (!branch) {
    return (
      <div className="mx-auto max-w-md py-12 text-center space-y-4">
        <p className="text-slate-600 font-medium">{t('settings.no_branch')}</p>
        {canEdit ? (
          <div className="flex flex-col gap-3 max-w-xs mx-auto">
            <Input
              value={newBranchName}
              placeholder={t('settings.branch_placeholder')}
              onChange={(e) => setNewBranchName(e.target.value)}
            />
            <Button
              disabled={createBranchMut.isPending || !newBranchName.trim()}
              onClick={() => createBranchMut.mutate()}
            >
              {createBranchMut.isPending ? t('users.creating') : t('settings.create_branch')}
            </Button>
          </div>
        ) : (
          <p className="text-xs text-slate-400">{t('settings.readonly')}</p>
        )}
      </div>
    );
  }

  // Settings load FAILED for an existing branch: never offer the save form on
  // BLANK defaults — an editor hitting Save here would wipe real settings.
  if (settingsQuery.isError) {
    return (
      <div className="mx-auto max-w-md py-12 text-center space-y-4">
        <p className="text-danger font-medium">{formatApiErrorMessage(settingsQuery.error)}</p>
        <Button variant="outline" onClick={() => void settingsQuery.refetch()}>
          {t('common.retry')}
        </Button>
      </div>
    );
  }

  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => ({ ...f, [k]: v }));

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold text-slate-900">{t('settings.title')}</h1>
        {!canEdit && <span className="text-sm text-warning">{t('settings.readonly')}</span>}
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('settings.branch')}</CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-2 gap-4 pt-0 text-sm">
          <Info label={t('settings.branch_name')} value={branch.name} />
          <Info label={t('settings.currency')} value={branch.currency_code} />
          <Info label={t('settings.country')} value={branch.country_code} />
        </CardContent>
      </Card>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          saveMut.mutate();
        }}
      >
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('settings.invoice_template')}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 pt-0 sm:grid-cols-2">
            <FieldInput
              label={t('settings.pharmacy_name')}
              value={form.pharmacy_name}
              onChange={(v) => set('pharmacy_name', v)}
              disabled={!canEdit}
              required
            />
            <FieldInput
              label={t('settings.license_number')}
              value={form.license_number ?? ''}
              onChange={(v) => set('license_number', v)}
              disabled={!canEdit}
            />
            <FieldInput
              label={t('settings.address')}
              value={form.address ?? ''}
              onChange={(v) => set('address', v)}
              disabled={!canEdit}
            />
            <FieldInput
              label={t('settings.phone')}
              value={form.phone ?? ''}
              onChange={(v) => set('phone', v)}
              disabled={!canEdit}
              numeric
            />
            <FieldInput
              label={t('settings.tax_registration_no')}
              value={form.tax_registration_no ?? ''}
              onChange={(v) => set('tax_registration_no', v)}
              disabled={!canEdit}
              numeric
            />
            <FieldInput
              label={t('settings.thank_you_message')}
              value={form.thank_you_message ?? ''}
              onChange={(v) => set('thank_you_message', v)}
              disabled={!canEdit}
            />
            <div className="flex flex-col gap-1.5">
              <Label>{t('settings.paper_size')}</Label>
              <Select
                value={form.paper_size}
                disabled={!canEdit}
                onChange={(e) => set('paper_size', e.target.value as Form['paper_size'])}
              >
                <option value="80mm">80mm</option>
                <option value="A4">A4</option>
                <option value="A5">A5</option>
              </Select>
            </div>
          </CardContent>
        </Card>

        <Card className="mt-6">
          <CardHeader>
            <CardTitle className="text-base">{t('settings.pos_options')}</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 pt-0 sm:grid-cols-2">
            <FieldInput
              label={t('settings.max_discount')}
              value={form.max_discount_percent}
              onChange={(v) => set('max_discount_percent', v)}
              disabled={!canEdit}
              numeric
            />
            <Checkbox
              label={t('settings.show_qr_code')}
              checked={form.show_qr_code}
              onChange={(v) => set('show_qr_code', v)}
              disabled={!canEdit}
            />
            <Checkbox
              label={t('settings.show_signature')}
              checked={form.show_pharmacist_signature}
              onChange={(v) => set('show_pharmacist_signature', v)}
              disabled={!canEdit}
            />
          </CardContent>
        </Card>

        {canEdit && (
          <div className="mt-6 flex justify-end">
            <Button type="submit" disabled={saveMut.isPending}>
              {t('common.save')}
            </Button>
          </div>
        )}
      </form>

      <TaxProfileCard branchId={branch.id} canEdit={canEdit} />

      <BackupManagementCard
        pharmacyName={form.pharmacy_name || branch.name}
        branchName={branch.name}
      />

      <SoftwareLicenseCard />
    </div>
  );
}

function BackupManagementCard({
  pharmacyName,
  branchName,
}: {
  pharmacyName: string;
  branchName: string;
}) {
  const qc = useQueryClient();
  const canBackup = useAuth((s) => s.hasPermission('settings.backup'));
  const [showRestore, setShowRestore] = useState(false);
  const [restoreFile, setRestoreFile] = useState<File | null>(null);
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [showExportKey, setShowExportKey] = useState(false);
  const [keyPassword, setKeyPassword] = useState('');
  const [revealedKey, setRevealedKey] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      setRevealedKey(null);
      setKeyPassword('');
    };
  }, []);

  const createMut = useMutation({
    mutationFn: createManualBackup,
    onSuccess: (result) => toast.success(t('settings.backup.created', { file: result.file_name })),
    onError: (e) => toast.error(backupErrorMessage(e)),
  });

  const restoreMut = useMutation({
    mutationFn: () => {
      if (!restoreFile) throw new Error(t('settings.backup.no_file'));
      return restoreBackup(restoreFile, password, confirmation);
    },
    onSuccess: () => {
      window.location.assign('/login');
    },
    onError: (e) => toast.error(backupErrorMessage(e)),
  });

  const exportKeyMut = useMutation({
    mutationFn: () => exportBackupKey(keyPassword),
    onSuccess: (result) => {
      setRevealedKey(result.backup_key);
      setKeyPassword('');
      void qc.invalidateQueries({ queryKey: ['setup-status'] });
    },
    onError: (e) => toast.error(backupErrorMessage(e)),
  });

  if (!canBackup) return null;

  return (
    <Card className="mt-6 border-primary-200">
      <CardHeader>
        <CardTitle className="text-base">{t('settings.backup.title')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4 pt-0">
        <p className="text-sm text-slate-500">{t('settings.backup.hint')}</p>
        <div className="flex flex-wrap gap-3">
          <Button
            type="button"
            disabled={createMut.isPending || restoreMut.isPending}
            onClick={() => createMut.mutate()}
          >
            {createMut.isPending ? t('settings.backup.creating') : t('settings.backup.create')}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={createMut.isPending || restoreMut.isPending}
            onClick={() => setShowRestore((value) => !value)}
          >
            {t('settings.backup.restore')}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={createMut.isPending || restoreMut.isPending}
            onClick={() => {
              setShowExportKey((value) => {
                if (value) {
                  setRevealedKey(null);
                  setKeyPassword('');
                }
                return !value;
              });
            }}
          >
            {t('settings.backup.export_key')}
          </Button>
        </div>

        {showExportKey && (
          <div className="space-y-4 rounded-[var(--radius-md)] border border-slate-200 bg-slate-50 p-4">
            <p className="text-sm text-slate-600">{t('settings.backup.export_key_hint')}</p>
            {!revealedKey ? (
              <form
                className="space-y-3"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (!keyPassword) return;
                  exportKeyMut.mutate();
                }}
              >
                <FieldInput
                  label={t('settings.backup.password')}
                  value={keyPassword}
                  onChange={setKeyPassword}
                  disabled={exportKeyMut.isPending}
                  type="password"
                  required
                />
                <div className="flex justify-end">
                  <Button type="submit" disabled={exportKeyMut.isPending || !keyPassword}>
                    {exportKeyMut.isPending
                      ? t('settings.backup.export_key_loading')
                      : t('settings.backup.export_key_submit')}
                  </Button>
                </div>
              </form>
            ) : (
              <div className="space-y-3">
                <div
                  dir="ltr"
                  className="break-all rounded-[var(--radius-md)] bg-slate-900 p-3 font-mono text-xs text-emerald-300 select-all"
                >
                  {revealedKey}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" onClick={() => window.print()}>
                    {t('settings.backup.print_key')}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                      void navigator.clipboard.writeText(revealedKey).then(
                        () => toast.success(t('settings.backup.copied')),
                        () => toast.error(t('errors.E-SYS-001')),
                      );
                    }}
                  >
                    {t('settings.backup.copy_key')}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => {
                      setRevealedKey(null);
                      setShowExportKey(false);
                    }}
                  >
                    {t('settings.backup.hide_key')}
                  </Button>
                </div>

                {/* Printable recovery sheet (visible only inside @media print via .receipt-print). */}
                <div className="receipt-print rounded-lg border-2 border-slate-800 p-6 text-slate-900">
                  <h2 className="text-xl font-bold">{t('settings.backup.key_sheet_title')}</h2>
                  <p className="mt-1 text-sm text-slate-600">
                    {pharmacyName} — {branchName}
                  </p>
                  <p className="mt-1 text-xs text-slate-500">
                    {t('settings.backup.printed_at')}{' '}
                    {new Date().toLocaleString(`${getLocale()}-u-nu-latn`)}
                  </p>
                  <p className="mt-4 text-sm font-medium">{t('settings.backup.key_sheet_note')}</p>
                  <p className="mt-4 text-xs font-semibold text-slate-700">
                    {t('settings.backup.key_label')}
                  </p>
                  <div
                    dir="ltr"
                    className="mt-2 break-all rounded border border-slate-400 bg-slate-50 p-4 font-mono text-sm tracking-wider"
                  >
                    {revealedKey}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {showRestore && (
          <form
            className="space-y-4 rounded-[var(--radius-md)] border border-danger/30 bg-red-50 p-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!restoreFile || confirmation !== 'RESTORE_BACKUP') return;
              restoreMut.mutate();
            }}
          >
            <p className="text-sm font-medium text-danger">
              {t('settings.backup.restore_warning')}
            </p>
            <div className="flex flex-col gap-1.5">
              <Label>{t('settings.backup.choose_file')}</Label>
              <Input
                type="file"
                accept=".pharmaos-backup"
                onChange={(event) => setRestoreFile(event.target.files?.[0] ?? null)}
                disabled={restoreMut.isPending}
              />
            </div>
            <FieldInput
              label={t('settings.backup.password')}
              value={password}
              onChange={setPassword}
              disabled={restoreMut.isPending}
            />
            <div className="flex flex-col gap-1.5">
              <Label>{t('settings.backup.confirmation')}</Label>
              <Input
                value={confirmation}
                onChange={(event) => setConfirmation(event.target.value)}
                disabled={restoreMut.isPending}
                autoComplete="off"
                dir="ltr"
              />
              <span className="text-xs text-slate-500">
                {t('settings.backup.confirmation_hint')}
              </span>
            </div>
            <div className="flex justify-end">
              <Button
                type="submit"
                variant="danger"
                disabled={
                  restoreMut.isPending ||
                  !restoreFile ||
                  !password ||
                  confirmation !== 'RESTORE_BACKUP'
                }
              >
                {restoreMut.isPending
                  ? t('settings.backup.restoring')
                  : t('settings.backup.restore_confirm')}
              </Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

function backupErrorMessage(error: unknown): string {
  return error instanceof ApiRequestError
    ? t(`errors.${error.code}`)
    : formatApiErrorMessage(error);
}

function TaxProfileCard({ branchId, canEdit }: { branchId: string; canEdit: boolean }) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ['tax-profile', branchId],
    queryFn: () => getTaxProfile(branchId),
  });

  const [name, setName] = useState('');
  const [vatRate, setVatRate] = useState('');
  const [medicineRate, setMedicineRate] = useState('');
  const [einvoice, setEinvoice] = useState('');
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    if (!loaded && query.data) {
      setName(query.data.name);
      setVatRate(query.data.vat_rate);
      setMedicineRate(query.data.medicine_vat_rate ?? '');
      setEinvoice(query.data.einvoice_system ?? '');
      setLoaded(true);
    }
  }, [loaded, query.data]);

  const saveMut = useMutation({
    mutationFn: () =>
      updateTaxProfile(query.data?.id ?? '', {
        name: name.trim(),
        vat_rate: vatRate.trim(),
        medicine_vat_rate: medicineRate.trim() || null,
        einvoice_system: einvoice || null,
      }),
    onSuccess: () => {
      toast.success(t('common.saved'));
      qc.invalidateQueries({ queryKey: ['tax-profile', branchId] });
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  if (query.isLoading) return null;
  const profile = query.data;

  return (
    <Card className="mt-6">
      <CardHeader>
        <CardTitle className="text-base">{t('settings.tax_profile')}</CardTitle>
      </CardHeader>
      <CardContent className="pt-0">
        {!profile ? (
          <p className="text-sm text-slate-500">{t('settings.tax_none')}</p>
        ) : (
          <form
            className="grid grid-cols-1 gap-4 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim() && vatRate.trim()) saveMut.mutate();
            }}
          >
            <FieldInput
              label={t('settings.tax_name')}
              value={name}
              onChange={setName}
              disabled={!canEdit}
              required
            />
            <FieldInput
              label={t('settings.vat_rate')}
              value={vatRate}
              onChange={setVatRate}
              disabled={!canEdit}
              numeric
              required
            />
            <FieldInput
              label={t('settings.medicine_vat_rate')}
              value={medicineRate}
              onChange={setMedicineRate}
              disabled={!canEdit}
              numeric
            />
            <div className="flex flex-col gap-1.5">
              <Label>{t('settings.einvoice_system')}</Label>
              <Select
                value={einvoice}
                disabled={!canEdit}
                onChange={(e) => setEinvoice(e.target.value)}
              >
                <option value="">{t('settings.einvoice_none')}</option>
                <option value="eta_ereceipt">{t('settings.einvoice_eta')}</option>
                <option value="zatca">{t('settings.einvoice_zatca')}</option>
              </Select>
            </div>
            <p className="text-xs text-slate-500 sm:col-span-2">
              {t('settings.medicine_vat_hint')}
            </p>
            {canEdit && (
              <div className="flex justify-end sm:col-span-2">
                <Button type="submit" disabled={saveMut.isPending}>
                  {t('common.save')}
                </Button>
              </div>
            )}
          </form>
        )}
      </CardContent>
    </Card>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="font-medium text-slate-800">{value}</div>
    </div>
  );
}

/** P4 device-licensing card: status display + .license upload + alerts.
 *  Visible to everyone holding settings.view (same gate as this page).
 *  Distinct from settings.license_number (the pharmacy's own license no.). */
function SoftwareLicenseCard() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ['license-status'],
    queryFn: getLicenseStatus,
    retry: false,
  });

  const status = query.data?.status ?? null;
  const daysLeft = query.data?.days_left ?? null;
  const showExpiring = status === 'active' && daysLeft !== null && daysLeft <= 14;

  return (
    <Card className="mt-6">
      <CardHeader>
        <CardTitle className="text-base">{t('settings.software_license.title')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4 pt-0">
        {query.isLoading ? (
          <div className="flex justify-center py-4">
            <Spinner />
          </div>
        ) : query.isError || !query.data ? (
          <p className="text-sm text-danger">{formatApiErrorMessage(query.error)}</p>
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
              <Info
                label={t('settings.software_license.hwid')}
                value={query.data.hwid ?? t('settings.software_license.na')}
              />
              <Info
                label={t('settings.software_license.valid_until')}
                value={formatLicenseDate(query.data.valid_until)}
              />
              <div>
                <div className="text-xs text-slate-500">
                  {t('settings.software_license.days_left')}
                </div>
                <div className="font-medium text-slate-800 tabular-nums">
                  {daysLeft !== null ? (
                    <>
                      {daysLeft} {t('settings.software_license.days_unit')}
                    </>
                  ) : (
                    t('settings.software_license.na')
                  )}
                </div>
              </div>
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

function formatLicenseDate(iso: string | null): string {
  if (!iso) return t('settings.software_license.na');
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return t('settings.software_license.na');
  return d.toLocaleDateString(`${getLocale()}-u-nu-latn`, {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  });
}
function FieldInput({
  label,
  value,
  onChange,
  disabled,
  required,
  numeric,
  type = 'text',
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  required?: boolean;
  numeric?: boolean;
  type?: string;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label>{label}</Label>
      <Input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        required={required}
        className={numeric ? 'numeric' : undefined}
      />
    </div>
  );
}

function Checkbox({
  label,
  checked,
  onChange,
  disabled,
}: {
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="flex items-center gap-2 text-sm text-slate-700">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className="size-4"
      />
      {label}
    </label>
  );
}

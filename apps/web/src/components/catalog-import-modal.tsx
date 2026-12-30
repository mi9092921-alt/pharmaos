'use client';

import { Modal, Button, Label, Select, Spinner } from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';

import {
  catalogImportTemplateUrl,
  importCatalog,
  listInventoryBranches,
  type CatalogImportReport,
  type CatalogRejectedRow,
} from '@/lib/api';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

// Mirrors CATALOG_IMPORT_MAX_BYTES in apps/api/.../services/catalog_io_service.py.
// The server is the authority; this only saves the user a doomed upload.
const MAX_IMPORT_BYTES = 25 * 1024 * 1024;

/** Which spreadsheet column a rejection is about — the reason code names the
 *  rule, the user needs the column to go and fix the cell. */
const REJECT_COLUMN: Record<string, string> = {
  empty_name: 'trade_name_en',
  trade_name_too_long: 'trade_name_en',
  bad_price: 'price_egp',
  empty_price: 'price_egp',
  zero_price: 'price_egp',
  invalid_shelf: 'shelf_location',
  missing_expiry: 'expiry_date',
  bad_expiry: 'expiry_date',
  expired_batch: 'expiry_date',
  missing_batch_number: 'batch_number',
  batch_number_too_long: 'batch_number',
  duplicate_batch_in_file: 'batch_number',
  bad_quantity: 'quantity',
  bad_purchase_price: 'purchase_price',
  bad_reorder_point: 'reorder_point',
  bad_min_stock_level: 'min_stock_level',
  bad_max_stock_level: 'max_stock_level',
  branch_mismatch: 'branch',
  bad_requires_prescription: 'requires_prescription',
  bad_controlled_substance: 'controlled_substance',
};

/** Every reason a rejected row carries: one row can fail several independent
 *  checks (a bad price AND an unreadable flag cell), so the payload sends a
 *  list and the first one stays in `reason` for older callers. */
const reasonsOf = (r: CatalogRejectedRow): string[] => r.reasons ?? [r.reason];

/** The spreadsheet columns a row's reasons point at, deduped, for the column cell. */
const columnsOf = (r: CatalogRejectedRow): string =>
  Array.from(
    new Set(
      reasonsOf(r)
        .map((x) => REJECT_COLUMN[x])
        .filter(Boolean),
    ),
  ).join(', ') || '—';

/**
 * Catalog import (super_admin only): branch + file, PREVIEW (dry_run) first —
 * the button that writes stays disabled until one preview succeeded — then
 * apply. Follows the license-upload file-input and medication-editor modal
 * conventions (CLAUDE.md UX rule: never the browser's default dialogs).
 */
export function CatalogImportModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [branchId, setBranchId] = useState('');
  const [report, setReport] = useState<CatalogImportReport | null>(null);
  const [showHelp, setShowHelp] = useState(false);
  // One successful execution per file — re-running the same file would double
  // the batch quantities (the DB deliberately has no batch-number uniqueness).
  const [applied, setApplied] = useState(false);
  // The server's own message, kept on screen (a toast vanishes before the
  // user can read a long reason, and 'E-VAL-001' told them nothing).
  const [error, setError] = useState<string | null>(null);

  const branchesQuery = useQuery({
    queryKey: ['inv-branches'],
    queryFn: listInventoryBranches,
    enabled: open,
  });
  const branches = branchesQuery.data ?? [];
  const effectiveBranch = branchId || branches[0]?.id || '';

  const previewMut = useMutation({
    mutationFn: () => importCatalog(file as File, effectiveBranch, true),
    onSuccess: (data) => {
      setReport(data);
      setError(null);
      if (data.rejected.length === 0) toast.success(t('catalog.import_preview') + ' ✓');
    },
    onError: (e) => {
      const message = formatApiErrorMessage(e);
      setError(message);
      toast.error(message);
    },
  });

  const applyMut = useMutation({
    mutationFn: () => importCatalog(file as File, effectiveBranch, false),
    onSuccess: (data) => {
      setReport(data);
      if (data.aborted) {
        // all-or-nothing: nothing was written — the report lists every failing row
        toast.error(t('catalog.import_aborted'));
        return;
      }
      setApplied(true);
      toast.success(t('catalog.import_result_ok'));
      qc.invalidateQueries({ queryKey: ['medications'] });
      qc.invalidateQueries({ queryKey: ['inventory'] });
      qc.invalidateQueries({ queryKey: ['inv-branches'] });
    },
    onError: (e) => {
      const message = formatApiErrorMessage(e);
      setError(message);
      toast.error(message);
    },
  });

  const onFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const chosen = e.target.files?.[0];
    e.target.value = '';
    if (!chosen) return;
    if (chosen.size > MAX_IMPORT_BYTES) {
      const message = `${t('errors.E-VAL-001')} (${(chosen.size / 1024 / 1024).toFixed(1)} MB > ${(
        MAX_IMPORT_BYTES /
        1024 /
        1024
      ).toFixed(0)} MB)`;
      setError(message);
      toast.error(message);
      return;
    }
    setError(null);
    setFile(chosen);
    setReport(null); // a new file invalidates the previous preview
    setApplied(false);
  };

  const busy = previewMut.isPending || applyMut.isPending;
  // Execute stays locked until a PREVIEW of the CURRENT file succeeded (and
  // only once per file) — never a blind write.
  const canApply = report !== null && report.dry_run === true && !applied;
  const canPreview = file !== null && effectiveBranch !== '';

  const close = () => {
    if (busy) return;
    setFile(null);
    setReport(null);
    onClose();
  };

  return (
    <Modal open={open} onClose={close} title={t('catalog.import_title')} className="max-w-2xl">
      <div className="space-y-4">
        {/* always visible (operational note from review): a large import holds
            inventory row locks for minutes — schedule it for quiet hours */}
        <p className="rounded-[var(--radius-sm)] bg-warning-soft p-2.5 text-xs leading-5 text-warning-text">
          ⚠ {t('catalog.import_timing_warning')}
        </p>
        <button
          type="button"
          className="text-sm font-medium text-primary-600 hover:underline"
          onClick={() => setShowHelp((v) => !v)}
        >
          {showHelp ? '▾' : '▸'} {t('catalog.import_help_title')}
        </button>
        {showHelp && (
          <div className="space-y-2 rounded-[var(--radius-md)] bg-surface p-3 text-sm leading-6 text-text-secondary">
            <p>{t('catalog.import_help_body')}</p>
            <a
              href={catalogImportTemplateUrl()}
              className="inline-block font-medium text-primary-600 hover:underline"
              onClick={(e) => e.stopPropagation()}
            >
              {t('catalog.import_template')} ↓
            </a>
          </div>
        )}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <Label>{t('catalog.import_branch')}</Label>
            <Select value={effectiveBranch} onChange={(e) => setBranchId(e.target.value)}>
              {branches.length === 0 && <option value="">…</option>}
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label>{t('catalog.import_pick_file')}</Label>
            <div className="flex items-center gap-2">
              <input
                ref={fileRef}
                type="file"
                accept=".xlsx,.xlsm,.csv"
                className="hidden"
                onChange={onFile}
              />
              <Button
                type="button"
                variant="outline"
                onClick={() => fileRef.current?.click()}
                disabled={busy}
              >
                {t('catalog.import_pick_file')}
              </Button>
              {file && (
                <span className="truncate text-xs text-muted-text" title={file.name}>
                  {file.name}
                </span>
              )}
            </div>
          </div>
        </div>

        {error && (
          <p
            role="alert"
            className="whitespace-pre-line rounded-[var(--radius-sm)] border border-danger-200 bg-danger-50 p-2.5 text-sm leading-6 text-danger-700"
          >
            {error}
          </p>
        )}

        {report && (
          <div className="space-y-3 rounded-[var(--radius-md)] border border-border p-3 text-sm">
            {report.dry_run && (
              <p className="rounded-[var(--radius-sm)] bg-warning-soft p-2 text-xs text-warning-text">
                {t('catalog.import_dry_note')}
              </p>
            )}
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {(report.dry_run ? report.to_create : report.created) !== undefined && (
                <Stat
                  label={t('catalog.import_will_create')}
                  value={String(report.dry_run ? report.to_create : report.created)}
                />
              )}
              {(report.dry_run ? report.to_update : report.updated) !== undefined && (
                <Stat
                  label={t('catalog.import_will_update')}
                  value={String(report.dry_run ? report.to_update : report.updated)}
                />
              )}
              <Stat label={t('catalog.import_batches')} value={String(report.batches)} />
              {(report.batches_skipped ?? 0) > 0 && (
                <Stat
                  label={t('catalog.import_batches_skipped')}
                  value={String(report.batches_skipped)}
                />
              )}
              <Stat label={t('catalog.import_qty_total')} value={report.quantity_total} />
            </div>
            {(report.requires_prescription_defaulted ?? 0) > 0 && (
              <p className="rounded-[var(--radius-sm)] bg-warning-soft p-2 text-xs leading-5 text-warning-text">
                {t('catalog.import_rx_defaulted')}: {report.requires_prescription_defaulted}
              </p>
            )}
            {(report.flag_mismatch_count ?? 0) > 0 && (
              <p className="rounded-[var(--radius-sm)] bg-warning-soft p-2 text-xs leading-5 text-warning-text">
                {t('catalog.import_flag_mismatch')}: {report.flag_mismatch_count}
              </p>
            )}
            {report.rejected.length > 0 && (
              <div>
                <p className="mb-1 font-medium text-danger-600">
                  {t('catalog.import_rejected')} ({report.rejected.length}
                  {report.rejected.length >= 50 ? '+' : ''})
                </p>
                <p className="mb-1 text-xs leading-5 text-text-secondary">
                  {/* Rows per reason. A row can carry more than one reason, so these
                      counts can add up past the ROW count printed above — the number
                      above the table stays the number of rejected rows. */}
                  {Array.from(
                    report.rejected.reduce((m, r) => {
                      for (const reason of reasonsOf(r)) {
                        m.set(reason, (m.get(reason) ?? 0) + 1);
                      }
                      return m;
                    }, new Map<string, number>()),
                  )
                    .map(
                      ([reason, count]) =>
                        `${count} × ${t(`catalog.reject.${reason}`)}${
                          REJECT_COLUMN[reason] ? ` (${REJECT_COLUMN[reason]})` : ''
                        }`,
                    )
                    .join(' · ')}
                </p>
                <div className="max-h-48 overflow-y-auto rounded-[var(--radius-sm)] border border-border">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-border text-muted-text">
                        <th className="p-1.5 text-start">{t('catalog.import_row')}</th>
                        <th className="p-1.5 text-start">{t('catalog.import_name')}</th>
                        <th className="p-1.5 text-start">{t('catalog.import_column')}</th>
                        <th className="p-1.5 text-start"></th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.rejected.map((r, i) => (
                        <tr key={`${r.row}-${i}`} className="border-b border-border/60">
                          <td className="p-1.5" dir="ltr">
                            {r.row}
                          </td>
                          <td className="max-w-40 truncate p-1.5">{r.trade_name ?? '—'}</td>
                          <td className="p-1.5 font-mono text-[11px] text-muted-text" dir="ltr">
                            {columnsOf(r)}
                          </td>
                          <td className="p-1.5 text-text-secondary">
                            {reasonsOf(r)
                              .map((x) => t(`catalog.reject.${x}`))
                              .join(' · ')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          {busy && <Spinner />}
          <Button variant="outline" onClick={close} disabled={busy}>
            {t('users.cancel')}
          </Button>
          <Button
            variant="outline"
            onClick={() => previewMut.mutate()}
            disabled={!canPreview || busy}
          >
            {previewMut.isPending ? t('catalog.import_previewing') : t('catalog.import_preview')}
          </Button>
          <Button onClick={() => applyMut.mutate()} disabled={!canApply || busy}>
            {applyMut.isPending ? t('catalog.import_applying') : t('catalog.import_apply')}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[var(--radius-sm)] bg-surface p-2">
      <p className="text-xs text-muted-text">{label}</p>
      <p className="font-semibold text-text" dir="ltr">
        {value}
      </p>
    </div>
  );
}

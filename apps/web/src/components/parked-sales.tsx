'use client';

import { Badge, Button, ConfirmDialog, Input, Label, Modal, Spinner } from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  ApiRequestError,
  cancelParkedSale,
  listParkedSales,
  parkSale,
  requeueParkedSale,
  resumeParkedSale,
  type ParkedSale,
  type ParkedSaleCartLine,
  type ParkedSaleCustomer,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatDateTime, formatMoney } from '@/lib/format';
import { t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

const errCode = (e: unknown) => (e instanceof ApiRequestError ? e.code : 'E-SYS-001');
const onErr = (e: unknown) => toast.error(t(`errors.${errCode(e)}`));

/**
 * Park the current cart (WAVE 2 / B18) — "تعليق البيع".
 *
 * Parking books nothing: no stock is reserved and no money moves, so a parked
 * cart can never make the drawer disagree with reality. The cart is stored as the
 * POS built it, which is what makes resuming "give me that cart back" instead of
 * a re-entry. The customer rides along as a display snapshot (name/phone) while
 * `customer_id` stays the real link.
 */
export function ParkSaleModal({
  branchId,
  lines,
  customer,
  expectedTotal,
  currency,
  onClose,
  onParked,
}: {
  branchId: string;
  lines: ParkedSaleCartLine[];
  customer: ParkedSaleCustomer | null;
  expectedTotal: string;
  currency: string;
  onClose: () => void;
  onParked: (row: ParkedSale) => void;
}) {
  const [label, setLabel] = useState('');

  const mut = useMutation({
    mutationFn: () =>
      parkSale({
        branch_id: branchId,
        cart: { lines, customer },
        label: label.trim() || null,
        customer_id: customer?.id ?? null,
        expected_total: expectedTotal || null,
        currency_code: currency,
      }),
    onSuccess: (row) => {
      toast.success(t('parked.parked_ok'));
      onParked(row);
    },
    onError: onErr,
  });

  return (
    <Modal open onClose={onClose} title={t('parked.park_title')}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (lines.length > 0 && !mut.isPending) mut.mutate();
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-border bg-surface p-3 text-sm">
          <span className="text-text-secondary">
            {t('parked.col_lines')}:{' '}
            <span className="tabular-nums font-semibold">{lines.length}</span>
          </span>
          <span className="text-text-secondary">
            {t('parked.expected_total')}:{' '}
            <span className="tabular-nums font-semibold">
              {formatMoney(expectedTotal, currency)}
            </span>
          </span>
        </div>
        <div className="space-y-1.5">
          <Label>{t('parked.label')}</Label>
          <Input
            value={label}
            maxLength={120}
            autoFocus
            onChange={(e) => setLabel(e.target.value)}
            placeholder={t('parked.label_placeholder')}
          />
        </div>
        {customer && (
          <p className="text-sm text-text-secondary">
            {t('parked.col_customer')}: <span className="font-semibold">{customer.name}</span>
          </p>
        )}
        <p className="text-xs text-muted-text">{t('parked.park_hint')}</p>
        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button type="submit" disabled={lines.length === 0 || mut.isPending}>
            {mut.isPending ? t('parked.park_confirm') : t('parked.park')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/**
 * The branch's parked carts (WAVE 2 / B18): who it is for, what it holds, what it
 * was worth when it was parked, and when. Resuming hands the cart back to the POS;
 * the parked row is closed (status resumed, linked to the invoice) when that sale
 * actually completes, so an abandoned cart never silently disappears.
 */
export function ParkedSalesModal({
  branchId,
  currency,
  activeId,
  hasCart,
  onClose,
  onResume,
  onRequeued,
}: {
  branchId: string;
  currency: string;
  /** The parked cart currently loaded in the POS, if any. */
  activeId: string | null;
  /** The POS already holds a cart (resuming would replace it). */
  hasCart: boolean;
  onClose: () => void;
  onResume: (row: ParkedSale) => void;
  /** The cart went back to the queue, so the POS should stop calling it resumed. */
  onRequeued?: (row: ParkedSale) => void;
}) {
  const qc = useQueryClient();
  const meId = useAuth((s) => s.user?.id ?? null);
  const [resumeTarget, setResumeTarget] = useState<ParkedSale | null>(null);
  const [cancelTarget, setCancelTarget] = useState<ParkedSale | null>(null);

  // Open carts plus the ones this cashier already took but has not sold yet, so
  // an abandoned resume is visible here instead of stranded on their till.
  const listQuery = useQuery({
    queryKey: ['parked-sales', branchId, meId],
    queryFn: () => listParkedSales(branchId, 'all'),
    enabled: !!branchId,
  });
  const rows = (listQuery.data ?? []).filter(
    (row) =>
      row.status === 'parked' || (row.status === 'resumed' && !!meId && row.resumed_by === meId),
  );

  const cancelMut = useMutation({
    mutationFn: (row: ParkedSale) => cancelParkedSale(row.id, branchId),
    onSuccess: () => {
      toast.success(t('parked.cancelled_ok'));
      setCancelTarget(null);
      qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
    },
    onError: (e) => {
      setCancelTarget(null);
      onErr(e);
    },
  });

  // Resuming is a claim on the server (WAVE 2 / B18): the parked row flips to
  // `resumed` for this cashier before the cart comes back, so two tills can never
  // work the same held cart. A 409 means somebody else already took it.
  const resumeMut = useMutation({
    mutationFn: (row: ParkedSale) => resumeParkedSale(row.id, branchId),
    onSuccess: (_row, parked) => {
      setResumeTarget(null);
      qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
      onResume(parked);
      onClose();
    },
    onError: (e) => {
      setResumeTarget(null);
      qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
      if (e instanceof ApiRequestError && e.code === 'E-PRK-001') {
        toast.error(t('parked.resumed_elsewhere'));
        return;
      }
      onErr(e);
    },
  });

  const requeueMut = useMutation({
    mutationFn: (row: ParkedSale) => requeueParkedSale(row.id, branchId),
    onSuccess: (_row, parked) => {
      toast.success(t('parked.requeued_ok'));
      qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
      onRequeued?.(parked);
    },
    onError: (e) => {
      // Not ours (or already closed): the truth is on the server, so reload it.
      qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
      if (e instanceof ApiRequestError && (e.code === 'E-PRK-001' || e.code === 'E-AUTH-002')) {
        toast.error(t('parked.requeue_failed'));
        return;
      }
      onErr(e);
    },
  });

  const pick = (row: ParkedSale) => {
    if (hasCart) {
      setResumeTarget(row);
      return;
    }
    resumeMut.mutate(row);
  };

  return (
    <>
      <Modal
        open
        onClose={onClose}
        title={t('parked.list_title')}
        className="max-h-[85vh] max-w-3xl overflow-y-auto"
      >
        {listQuery.isLoading ? (
          <div className="flex justify-center py-8">
            <Spinner />
          </div>
        ) : listQuery.isError ? (
          <div className="space-y-3 py-6 text-center">
            <p className="text-sm font-medium text-danger">
              {t(`errors.${errCode(listQuery.error)}`)}
            </p>
            <Button variant="outline" size="sm" onClick={() => void listQuery.refetch()}>
              {t('common.retry')}
            </Button>
          </div>
        ) : rows.length === 0 ? (
          <p className="py-8 text-center text-sm text-muted-text">{t('parked.empty')}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[36rem] text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('parked.col_label')}</th>
                  <th className="p-2 text-start">{t('parked.col_customer')}</th>
                  <th className="p-2 text-start">{t('parked.col_lines')}</th>
                  <th className="p-2 text-start">{t('parked.col_total')}</th>
                  <th className="p-2 text-start">{t('parked.col_time')}</th>
                  <th className="p-2"></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const active = row.id === activeId;
                  const mine = row.status === 'resumed';
                  return (
                    <tr key={row.id} className="border-b border-border/60 align-top">
                      <td className="p-2">
                        <p className="font-medium text-text">
                          {row.label || row.cart.customer?.name || t('parked.no_customer')}
                        </p>
                        {row.label && row.cart.customer?.name && (
                          <p className="text-xs text-text-subtle">{row.cart.customer.name}</p>
                        )}
                        {mine && (
                          <Badge tone="primary" className="mt-1">
                            {active ? t('parked.in_progress') : t('parked.status_resumed')}
                          </Badge>
                        )}
                      </td>
                      <td className="p-2 text-text-secondary">
                        {row.cart.customer?.name ??
                          row.cart.customer?.phone ??
                          t('parked.no_customer')}
                      </td>
                      <td className="p-2 tabular-nums text-text-secondary">{row.line_count}</td>
                      <td className="whitespace-nowrap p-2 tabular-nums text-text">
                        {row.expected_total
                          ? formatMoney(row.expected_total, row.currency_code ?? currency)
                          : '—'}
                      </td>
                      <td className="p-2 text-xs text-muted-text">
                        {formatDateTime(row.parked_at)}
                      </td>
                      <td className="whitespace-nowrap p-2">
                        <div className="flex items-center justify-end gap-2">
                          {mine ? (
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={requeueMut.isPending}
                              onClick={() => requeueMut.mutate(row)}
                            >
                              {t('parked.requeue')}
                            </Button>
                          ) : (
                            <>
                              <Button
                                size="sm"
                                disabled={active || resumeMut.isPending}
                                onClick={() => pick(row)}
                              >
                                {t('parked.resume')}
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={active || cancelMut.isPending}
                                onClick={() => setCancelTarget(row)}
                              >
                                {t('parked.cancel')}
                              </Button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Modal>

      <ConfirmDialog
        open={resumeTarget !== null}
        onClose={() => setResumeTarget(null)}
        onConfirm={() => {
          if (resumeTarget) resumeMut.mutate(resumeTarget);
        }}
        pending={resumeMut.isPending}
        title={t('parked.resume')}
        message={t('parked.confirm_replace')}
        confirmLabel={t('parked.resume')}
        cancelLabel={t('users.cancel')}
      />

      <ConfirmDialog
        open={cancelTarget !== null}
        onClose={() => setCancelTarget(null)}
        onConfirm={() => {
          if (cancelTarget) cancelMut.mutate(cancelTarget);
        }}
        pending={cancelMut.isPending}
        title={t('parked.cancel')}
        message={
          cancelTarget
            ? `${cancelTarget.label || t('parked.no_customer')} — ${t('parked.cancel')}`
            : ''
        }
        confirmLabel={t('parked.cancel')}
        cancelLabel={t('users.cancel')}
      />
    </>
  );
}

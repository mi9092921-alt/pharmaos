'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  Input,
  Label,
  Modal,
  PageHeader,
  Select,
  Spinner,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import {
  ApiRequestError,
  type CashSessionInfo,
  type CashSessionRow,
  type CashSessionSummary,
  closeCashSession,
  getCurrentCashSession,
  getZReport,
  listInventoryBranches,
  openCashSession,
  recordCashMovement,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatMoney, currencySymbol } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

const errCode = (e: unknown) => (e instanceof ApiRequestError ? e.code : 'E-SYS-001');
const onErr = (e: unknown) => toast.error(t(`errors.${errCode(e)}`));
const fmtTime = (iso: string) => iso.slice(0, 16).replace('T', ' ');

function DiscrepancyBadge({ value }: { value: string }) {
  const n = Number(value);
  if (n === 0) return <Badge tone="success">{t('cashier.balanced')}</Badge>;
  return (
    <Badge tone={n < 0 ? 'danger' : 'warning'}>
      {n < 0 ? t('cashier.shortage') : t('cashier.overage')} {Math.abs(n).toFixed(2)}
    </Badge>
  );
}

/**
 * Cash sessions (P1-M10). The cashier opens their drawer and watches its live
 * summary; the branch manager counts and closes it (permission matrix), and
 * reads the end-of-day Z report. Backend permissions stay authoritative.
 */
export default function CashierPage() {
  const qc = useQueryClient();
  const canClose = useAuth((s) => s.hasPermission('cashier.close_session'));
  const canView = useAuth((s) => s.hasPermission('cashier.view_cash'));
  const canMove = useAuth((s) => s.hasPermission('cashier.cash_movement'));

  const [branchId, setBranchId] = useState('');
  const [openingFloat, setOpeningFloat] = useState('');
  const [moveDirection, setMoveDirection] = useState<'in' | 'out' | null>(null);
  const [closeTarget, setCloseTarget] = useState<{
    session: CashSessionInfo;
    summary: CashSessionSummary;
  } | null>(null);

  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  const branches = branchesQuery.data ?? [];
  useEffect(() => {
    const first = branches[0];
    if (!branchId && first) setBranchId(first.id);
  }, [branches, branchId]);
  const currency = branches.find((b) => b.id === branchId)?.currency_code ?? 'EGP';

  const currentQuery = useQuery({
    queryKey: ['cash-current', branchId],
    queryFn: () => getCurrentCashSession(branchId),
    enabled: !!branchId,
  });
  const zQuery = useQuery({
    queryKey: ['z-report', branchId],
    queryFn: () => getZReport(branchId),
    enabled: !!branchId && canView,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['cash-current', branchId] });
    qc.invalidateQueries({ queryKey: ['z-report', branchId] });
  };

  const openMut = useMutation({
    mutationFn: () => openCashSession(branchId, String(Number(openingFloat) || 0)),
    onSuccess: () => {
      setOpeningFloat('');
      invalidate();
      toast.success(t('cashier.opened_ok'));
    },
    onError: onErr,
  });

  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }
  if (branches.length === 0) {
    return <p className="py-10 text-center text-muted-text">{t('inventory.no_branch')}</p>;
  }

  const current = currentQuery.data;
  const session = current?.session ?? null;
  const summary = current?.summary ?? null;
  const z = zQuery.data;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader
        title={t('cashier.title')}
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

      {/* Current session */}
      <Card>
        <CardContent className="pt-6">
          <h2 className="mb-4 text-sm font-bold text-text-secondary">{t('cashier.current')}</h2>
          {currentQuery.isLoading ? (
            <div className="flex justify-center py-6">
              <Spinner />
            </div>
          ) : session && summary ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-3 text-sm text-text-secondary">
                <Badge tone="success">{t('cashier.status_open')}</Badge>
                <span>
                  {t('cashier.opened_at')}:{' '}
                  <span className="tabular-nums">{fmtTime(session.opened_at)}</span>
                </span>
                <span>
                  {t('cashier.float')}:{' '}
                  <span className="tabular-nums">
                    {formatMoney(session.opening_float, currency)}
                  </span>
                </span>
              </div>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                <Stat
                  label={t('cashier.cash_sales')}
                  value={`${summary.cash_total} (${summary.cash_count})`}
                />
                <Stat
                  label={t('cashier.card_sales')}
                  value={`${summary.card_total} (${summary.card_count})`}
                />
                <Stat label={t('cashier.tendered_total')} value={summary.tendered_total} />
                <Stat label={t('cashier.change_total')} value={summary.change_total} />
                <Stat label={t('cashier.expected')} value={summary.expected_cash} highlight />
              </div>
              {/* Refunds this shift (P2-M7) — hidden when there are none, so a
                  shift with no returns looks exactly as it did before. */}
              {(summary.cash_refund_count > 0 ||
                summary.card_refund_count > 0 ||
                Number(summary.store_credit_refunded) > 0) && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {summary.cash_refund_count > 0 && (
                    <Stat
                      label={t('cashier.cash_refunded')}
                      value={`${summary.cash_refunded} (${summary.cash_refund_count})`}
                    />
                  )}
                  {summary.card_refund_count > 0 && (
                    <Stat
                      label={t('cashier.card_refunded')}
                      value={`${summary.card_refunded} (${summary.card_refund_count})`}
                    />
                  )}
                  {Number(summary.store_credit_refunded) > 0 && (
                    <Stat
                      label={t('cashier.store_credit_refunded')}
                      value={summary.store_credit_refunded}
                    />
                  )}
                </div>
              )}
              {/* Debt collected from customers this shift (WAVE 2 / D-03) — hidden when none. */}
              {(Number(summary.cash_collections) > 0 || Number(summary.card_collections) > 0) && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {Number(summary.cash_collections) > 0 && (
                    <Stat label={t('cashier.cash_collections')} value={summary.cash_collections} />
                  )}
                  {Number(summary.card_collections) > 0 && (
                    <Stat label={t('cashier.card_collections')} value={summary.card_collections} />
                  )}
                </div>
              )}
              {/* Cash expenses out of the drawer this shift (C5) — hidden when none. */}
              {summary.cash_expense_count > 0 && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  <Stat
                    label={t('cashier.cash_expenses')}
                    value={`${summary.cash_expenses} (${summary.cash_expense_count})`}
                  />
                </div>
              )}
              {/* WAVE 2 / B-16 — cash paid in/out of the drawer outside a sale. */}
              {(summary.cash_in_count > 0 || summary.cash_out_count > 0) && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {summary.cash_in_count > 0 && (
                    <Stat
                      label={t('cashier.cash_in')}
                      value={`${summary.cash_in_total} (${summary.cash_in_count})`}
                    />
                  )}
                  {summary.cash_out_count > 0 && (
                    <Stat
                      label={t('cashier.cash_out')}
                      value={`${summary.cash_out_total} (${summary.cash_out_count})`}
                    />
                  )}
                </div>
              )}
              {canMove && (
                <div className="flex flex-wrap justify-end gap-2">
                  <Button variant="outline" onClick={() => setMoveDirection('in')}>
                    {t('cashier.cash_in_action')}
                  </Button>
                  <Button variant="outline" onClick={() => setMoveDirection('out')}>
                    {t('cashier.cash_out_action')}
                  </Button>
                </div>
              )}
              {canClose && (
                <div className="flex justify-end">
                  <Button variant="danger" onClick={() => setCloseTarget({ session, summary })}>
                    {t('cashier.close')}
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <form
              className="flex flex-wrap items-end gap-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!openMut.isPending) openMut.mutate();
              }}
            >
              <p className="w-full text-sm text-muted-text">{t('cashier.no_session')}</p>
              <div className="flex flex-col gap-1.5">
                <Label>
                  {t('cashier.opening_float')} ({currencySymbol(currency)})
                </Label>
                <Input
                  inputMode="decimal"
                  value={openingFloat}
                  onChange={(e) => setOpeningFloat(e.target.value)}
                  placeholder="0.00"
                  autoFocus
                />
              </div>
              <Button type="submit" disabled={openMut.isPending}>
                {openMut.isPending ? t('cashier.opening') : t('cashier.open')}
              </Button>
            </form>
          )}
        </CardContent>
      </Card>

      {/* End-of-day Z report */}
      {canView && (
        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-4 text-sm font-bold text-text-secondary">{t('cashier.day_title')}</h2>
            {zQuery.isError ? (
              <div className="space-y-3 py-6 text-center">
                <p className="text-sm font-medium text-danger">
                  {formatApiErrorMessage(zQuery.error)}
                </p>
                <Button variant="outline" size="sm" onClick={() => void zQuery.refetch()}>
                  {t('common.retry')}
                </Button>
              </div>
            ) : zQuery.isLoading || !z ? (
              <div className="flex justify-center py-6">
                <Spinner />
              </div>
            ) : (
              <div className="space-y-5">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                  <Stat label={t('cashier.total_sales')} value={z.total_sales} />
                  <Stat label={t('cashier.net_sales')} value={z.net_total_sales} highlight />
                  <Stat label={t('cashier.invoices')} value={String(z.invoice_count)} />
                  <Stat
                    label={`${t('cashier.cash_sales')} — ${t('cashier.in_session')}`}
                    value={z.cash_in_session.total}
                  />
                  <Stat
                    label={`${t('cashier.card_sales')} — ${t('cashier.in_session')}`}
                    value={z.card_in_session.total}
                  />
                  <Stat
                    label={`${t('cashier.cash_sales')} — ${t('cashier.outside')}`}
                    value={z.cash_outside_sessions.total}
                  />
                  <Stat
                    label={`${t('cashier.card_sales')} — ${t('cashier.outside')}`}
                    value={z.card_outside_sessions.total}
                  />
                  {Number(z.credit_sales.total) > 0 && (
                    <Stat label={t('cashier.credit_sales')} value={z.credit_sales.total} />
                  )}
                  {Number(z.store_credit_sales.total) > 0 && (
                    <Stat
                      label={t('cashier.store_credit_sales')}
                      value={z.store_credit_sales.total}
                    />
                  )}
                  {Number(z.collections_cash.total) > 0 && (
                    <Stat label={t('cashier.cash_collections')} value={z.collections_cash.total} />
                  )}
                  {Number(z.collections_card.total) > 0 && (
                    <Stat label={t('cashier.card_collections')} value={z.collections_card.total} />
                  )}
                  {Number(z.refunds_debt_relief.total) > 0 && (
                    <Stat
                      label={t('cashier.refunds_debt_relief')}
                      value={z.refunds_debt_relief.total}
                    />
                  )}
                  {Number(z.total_refunds) > 0 && (
                    <Stat label={t('cashier.total_refunds')} value={z.total_refunds} />
                  )}
                  {Number(z.total_expenses) > 0 && (
                    <Stat label={t('cashier.total_expenses')} value={z.total_expenses} />
                  )}
                  {z.drawer_cash_in.count > 0 && (
                    <Stat label={t('cashier.cash_in')} value={z.drawer_cash_in.total} />
                  )}
                  {z.drawer_cash_out.count > 0 && (
                    <Stat label={t('cashier.cash_out')} value={z.drawer_cash_out.total} />
                  )}
                </div>

                <h3 className="text-xs font-bold text-muted-text">{t('cashier.sessions_table')}</h3>
                {z.sessions.length === 0 ? (
                  <p className="py-4 text-center text-sm text-muted-text">
                    {t('cashier.empty_day')}
                  </p>
                ) : (
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-border text-xs text-muted-text">
                        <th className="p-2 text-start">{t('cashier.cashier')}</th>
                        <th className="p-2 text-start">{t('users.status')}</th>
                        <th className="p-2 text-start">{t('cashier.float')}</th>
                        <th className="p-2 text-start">{t('cashier.expected')}</th>
                        <th className="p-2 text-start">{t('cashier.counted')}</th>
                        <th className="p-2 text-start">{t('cashier.discrepancy')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {z.sessions.map((s: CashSessionRow) => (
                        <tr key={s.id} className="border-b border-border/60">
                          <td className="p-2 font-medium text-text">{s.cashier_full_name}</td>
                          <td className="p-2">
                            <Badge tone={s.status === 'open' ? 'success' : 'neutral'}>
                              {s.status === 'open'
                                ? t('cashier.status_open')
                                : t('cashier.status_closed')}
                            </Badge>
                          </td>
                          <td className="p-2 tabular-nums text-text-secondary">
                            {s.opening_float}
                          </td>
                          <td className="p-2 tabular-nums text-text-secondary">
                            {s.expected_cash ?? '—'}
                          </td>
                          <td className="p-2 tabular-nums text-text-secondary">
                            {s.counted_cash ?? '—'}
                          </td>
                          <td className="p-2">
                            {s.discrepancy !== null ? (
                              <DiscrepancyBadge value={s.discrepancy} />
                            ) : (
                              '—'
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {moveDirection && session && summary && (
        <CashMovementModal
          direction={moveDirection}
          sessionId={session.id}
          drawerCash={summary.expected_cash}
          currency={currency}
          onClose={() => setMoveDirection(null)}
          onDone={() => {
            setMoveDirection(null);
            invalidate();
          }}
        />
      )}
      {closeTarget && (
        <CloseModal
          target={closeTarget}
          currency={currency}
          onClose={() => setCloseTarget(null)}
          onClosed={() => {
            setCloseTarget(null);
            invalidate();
          }}
        />
      )}
    </div>
  );
}

function Stat({
  label,
  value,
  highlight = false,
}: {
  label: string;
  value: string;
  highlight?: boolean;
}) {
  return (
    <div
      className={`rounded-[var(--radius-md)] border p-3 ${
        highlight ? 'border-primary-500 bg-primary-50/60' : 'border-border'
      }`}
    >
      <p className="text-[11px] text-muted-text">{label}</p>
      <p className="tabular-nums text-lg font-bold text-text">{value}</p>
    </div>
  );
}

// ------------------------------ close modal ------------------------------

function CloseModal({
  target,
  currency,
  onClose,
  onClosed,
}: {
  target: { session: CashSessionInfo; summary: CashSessionSummary };
  currency: string;
  onClose: () => void;
  onClosed: () => void;
}) {
  const [counted, setCounted] = useState('');
  const [notes, setNotes] = useState('');

  const closeMut = useMutation({
    mutationFn: () => closeCashSession(target.session.id, String(Number(counted)), notes),
    onSuccess: (closed) => {
      toast.success(t('cashier.closed_ok'));
      const d = Number(closed.discrepancy ?? 0);
      if (d !== 0) {
        toast.info(`${t('cashier.discrepancy')}: ${d > 0 ? '+' : ''}${d.toFixed(2)} ${currency}`);
      }
      onClosed();
    },
    onError: onErr,
  });

  const expected = Number(target.summary.expected_cash);
  const countedNum = Number(counted);
  const preview = counted !== '' && Number.isFinite(countedNum) ? countedNum - expected : null;

  return (
    <Modal open onClose={onClose} title={t('cashier.close_title')}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (counted !== '' && Number.isFinite(countedNum) && countedNum >= 0) closeMut.mutate();
        }}
      >
        <p className="text-sm text-text-secondary">
          {t('cashier.expected')}:{' '}
          <span className="tabular-nums font-bold">{target.summary.expected_cash}</span> {currency}
        </p>
        <div className="space-y-1.5">
          <Label>
            {t('cashier.counted')} ({currency})
          </Label>
          <Input
            inputMode="decimal"
            value={counted}
            onChange={(e) => setCounted(e.target.value)}
            autoFocus
            required
            className="h-12 text-center text-lg tabular-nums"
          />
          {preview !== null && (
            <p className="text-sm">
              {t('cashier.discrepancy')}:{' '}
              <span
                className={`tabular-nums font-bold ${
                  preview === 0 ? 'text-success' : preview < 0 ? 'text-danger' : 'text-warning'
                }`}
              >
                {preview > 0 ? '+' : ''}
                {preview.toFixed(2)}
              </span>{' '}
              {currency}
            </p>
          )}
        </div>
        <div className="space-y-1.5">
          <Label>{t('cashier.notes')}</Label>
          <Input value={notes} onChange={(e) => setNotes(e.target.value)} />
        </div>
        <p className="text-xs text-text-subtle">{t('cashier.close_hint')}</p>
        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button type="submit" variant="danger" disabled={closeMut.isPending}>
            {closeMut.isPending ? t('cashier.closing') : t('cashier.close')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ------------------------- cash in / out modal (B-16) -------------------------

const REASONS = {
  in: ['float_topup', 'owner_deposit', 'other_in'],
  out: ['safe_drop', 'change_purchase', 'other_out'],
} as const;

function CashMovementModal({
  direction,
  sessionId,
  drawerCash,
  currency,
  onClose,
  onDone,
}: {
  direction: 'in' | 'out';
  sessionId: string;
  drawerCash: string;
  currency: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState<string>(REASONS[direction][0]);
  const [note, setNote] = useState('');

  const mut = useMutation({
    mutationFn: () =>
      recordCashMovement(sessionId, {
        direction,
        amount: String(Number(amount)),
        reason_code: reason,
        note: note.trim(),
      }),
    onSuccess: () => {
      toast.success(t('cashier.cash_move_ok'));
      onDone();
    },
    onError: onErr,
  });

  const amountNum = Number(amount);
  const isOther = reason.startsWith('other');
  const tooMuch = direction === 'out' && amountNum > Number(drawerCash);
  const canSubmit =
    amount !== '' &&
    Number.isFinite(amountNum) &&
    amountNum > 0 &&
    !tooMuch &&
    (!isOther || note.trim() !== '') &&
    !mut.isPending;

  return (
    <Modal
      open
      onClose={onClose}
      title={direction === 'in' ? t('cashier.cash_in_action') : t('cashier.cash_out_action')}
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (canSubmit) mut.mutate();
        }}
      >
        <p className="text-sm text-text-secondary">
          {t('cashier.expected')}: <span className="tabular-nums font-bold">{drawerCash}</span>{' '}
          {currency}
        </p>
        <div className="space-y-1.5">
          <Label>
            {t('cashier.cash_move_amount')} ({currency})
          </Label>
          <Input
            inputMode="decimal"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            autoFocus
            required
            className="h-12 text-center text-lg tabular-nums"
          />
          {tooMuch && <p className="text-sm text-danger">{t('errors.E-CSH-003')}</p>}
        </div>
        <div className="space-y-1.5">
          <Label>{t('cashier.cash_move_reason')}</Label>
          <Select value={reason} onChange={(e) => setReason(e.target.value)}>
            {REASONS[direction].map((r) => (
              <option key={r} value={r}>
                {t(`cashier.reason_${r}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label>
            {t('cashier.notes')}
            {isOther ? ' *' : ''}
          </Label>
          <Input value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
        </div>
        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button type="submit" disabled={!canSubmit}>
            {t('cashier.cash_move_confirm')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

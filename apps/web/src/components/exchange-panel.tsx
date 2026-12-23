'use client';

import { Badge, Button, Card, CardContent, Input, Label, Select } from '@pharmaos/ui';
import { useMutation } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import {
  ApiRequestError,
  createExchange,
  type ExchangeResult,
  getInvoiceReceipt,
  getMedication,
  lookupInvoiceForReturn,
  posScan,
  type PosLevel,
  type RefundMethod,
  type ReturnableInvoice,
  searchPosMedications,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatMoney, formatMoneyHalfEven } from '@/lib/format';
import { t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';
import { useDebouncedValue } from '@/lib/use-debounced-value';

const errCode = (e: unknown) => (e instanceof ApiRequestError ? e.code : 'E-SYS-001');
const onErr = (e: unknown) => toast.error(t(`errors.${errCode(e)}`));

const REFUND_METHODS: RefundMethod[] = ['cash', 'card', 'store_credit'];
const PAY_METHODS: Array<'cash' | 'card'> = ['cash', 'card'];
const BARCODE_SHAPE = /^\d{6,}$/;

/** One replacement line the cashier added (priced locally for display only). */
interface ExchangeLine {
  key: string;
  medicationId: string;
  name: string;
  levels: PosLevel[];
  packagingId: string;
  unitName: string;
  unitPrice: string;
  qty: string;
}

const lineTotal = (line: ExchangeLine): number => {
  const qty = Number(line.qty);
  return Number.isFinite(qty) && qty > 0 ? qty * Number(line.unitPrice) : 0;
};

/**
 * Exchange (WAVE 2 / B19) — "الاستبدال".
 *
 * A return and its replacement in ONE movement: the returned lines become a
 * credit note, the replacement is sold, and the trade-in is applied to it, so
 * only the difference moves money. The screen prices both sides for the cashier,
 * but the server prices the replacement again at submit and settles the exact
 * difference — the payment line is sent without an amount so the server takes
 * the rest (a client figure that drifted by a piaster would be refused).
 *
 * Needs BOTH sales.return and sales.create (an exchange is a return and a sale).
 */
export function ExchangePanel({ branchId, currency }: { branchId: string; currency: string }) {
  const canReturn = useAuth((s) => s.hasPermission('sales.return'));
  const canSell = useAuth((s) => s.hasPermission('sales.create'));
  const allowed = canReturn && canSell;

  const [invoiceNumber, setInvoiceNumber] = useState('');
  const [invoice, setInvoice] = useState<ReturnableInvoice | null>(null);
  /** True when the original sale carried a `credit` tender (E-EXC-001). */
  const [creditSale, setCreditSale] = useState(false);
  const [returnQty, setReturnQty] = useState<Record<string, string>>({});
  const [lines, setLines] = useState<ExchangeLine[]>([]);
  const [term, setTerm] = useState('');
  const [results, setResults] = useState<Array<{ id: string; name: string }> | null>(null);
  const [searching, setSearching] = useState(false);
  const [payMethod, setPayMethod] = useState<'cash' | 'card'>('cash');
  const [refundMethod, setRefundMethod] = useState<RefundMethod>('cash');
  const [tendered, setTendered] = useState('');
  const [reason, setReason] = useState('');
  const [result, setResult] = useState<ExchangeResult | null>(null);
  const debouncedTerm = useDebouncedValue(term, 250);
  // Which invoice the screen is showing: the tender pre-check is async, so a
  // slow answer for a previously looked-up invoice must not label this one.
  const invoiceIdRef = useRef<string | null>(null);

  const reset = () => {
    invoiceIdRef.current = null;
    setInvoiceNumber('');
    setInvoice(null);
    setCreditSale(false);
    setReturnQty({});
    setLines([]);
    setTerm('');
    setResults(null);
    setTendered('');
    setReason('');
  };

  const lookupMut = useMutation({
    mutationFn: () => lookupInvoiceForReturn(branchId, invoiceNumber.trim()),
    onSuccess: (data) => {
      invoiceIdRef.current = data.invoice_id;
      setInvoice(data);
      setReturnQty({});
      setLines([]);
      setCreditSale(false);
      if (data.status !== 'completed') toast.info(t('returns.not_completed'));
      // The server refuses an exchange on a sale that was paid on account
      // (E-EXC-001): its return has to cancel debt first. The composed receipt
      // carries the tender lines, so the screen can say so before the cashier
      // fills a whole exchange in. Best effort — a receipt that cannot be read
      // leaves the submit-time check to the server.
      void getInvoiceReceipt(data.invoice_id)
        .then((receipt) => {
          if (invoiceIdRef.current !== data.invoice_id) return;
          const credit = (receipt.payments ?? []).some((p) => p.method === 'credit');
          setCreditSale(credit);
        })
        .catch(() => {
          if (invoiceIdRef.current === data.invoice_id) setCreditSale(false);
        });
    },
    onError: onErr,
  });

  const search = async (raw: string) => {
    const text = raw.trim();
    if (text.length < 2 || !branchId) return;
    if (BARCODE_SHAPE.test(text)) {
      await addByBarcode(text);
      return;
    }
    setSearching(true);
    try {
      const rows = await searchPosMedications(branchId, text);
      setResults(rows.map((r) => ({ id: r.medication_id, name: r.trade_name_ar ?? r.trade_name })));
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    } finally {
      setSearching(false);
    }
  };

  // Live name search while typing (same behaviour as the POS box), so the
  // cashier never has to press a search key.
  useEffect(() => {
    const text = debouncedTerm.trim();
    if (text.length < 2 || BARCODE_SHAPE.test(text) || !branchId) return;
    let cancelled = false;
    setSearching(true);
    searchPosMedications(branchId, text)
      .then((rows) => {
        if (cancelled) return;
        setResults(
          rows.map((r) => ({ id: r.medication_id, name: r.trade_name_ar ?? r.trade_name })),
        );
      })
      .catch((e: unknown) => {
        if (!cancelled) toast.error(t(`errors.${errCode(e)}`));
      })
      .finally(() => {
        if (!cancelled) setSearching(false);
      });
    return () => {
      cancelled = true;
    };
  }, [debouncedTerm, branchId]);

  const pushLine = (line: Omit<ExchangeLine, 'key'>) => {
    setLines((prev) => {
      const at = prev.findIndex(
        (l) => l.medicationId === line.medicationId && l.packagingId === line.packagingId,
      );
      if (at >= 0) {
        const existing = prev[at];
        if (!existing) return prev;
        const merged = String((Number(existing.qty) || 0) + (Number(line.qty) || 0));
        return prev.map((l, i) => (i === at ? { ...l, qty: merged } : l));
      }
      return [...prev, { ...line, key: `${line.medicationId}:${line.packagingId}` }];
    });
    setTerm('');
    setResults(null);
  };

  const addByBarcode = async (code: string) => {
    try {
      const scan = await posScan(code, branchId);
      pushLine({
        medicationId: scan.medication_id,
        name: scan.trade_name_ar ?? scan.trade_name,
        levels: scan.levels,
        packagingId: scan.packaging_id,
        unitName: scan.packaging_name_ar,
        unitPrice: scan.selling_price,
        qty: '1',
      });
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    }
  };

  const addByMedication = async (medicationId: string) => {
    try {
      const detail = await getMedication(medicationId);
      const sellable = detail.packaging
        .filter((p) => p.is_sellable)
        .sort((a, b) => a.level - b.level);
      const def = sellable.find((p) => p.is_default_sale) ?? sellable[0];
      if (!def) {
        toast.error(t('pos.no_sellable'));
        return;
      }
      pushLine({
        medicationId: detail.id,
        name: detail.trade_name_ar ?? detail.trade_name,
        levels: sellable.map((p) => ({
          id: p.id,
          level: p.level,
          name_ar: p.name_ar,
          selling_price: p.selling_price,
          is_default_sale: p.is_default_sale,
          smallest_unit_factor: null,
        })),
        packagingId: def.id,
        unitName: def.name_ar,
        unitPrice: def.selling_price,
        qty: '1',
      });
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    }
  };

  const setQty = (key: string, qty: string) =>
    setLines((prev) => prev.map((l) => (l.key === key ? { ...l, qty } : l)));

  const switchUnit = (key: string, packagingId: string) =>
    setLines((prev) =>
      prev.map((l) => {
        if (l.key !== key) return l;
        const level = l.levels.find((x) => x.id === packagingId);
        if (!level) return l;
        return {
          ...l,
          packagingId: level.id,
          unitName: level.name_ar,
          unitPrice: level.selling_price,
        };
      }),
    );

  const removeLine = (key: string) => setLines((prev) => prev.filter((l) => l.key !== key));

  // ---- display estimates (the server re-prices at submit) ----
  const paidRatio = Number(invoice?.paid_ratio ?? 1);
  const returnLines = (invoice?.lines ?? [])
    .map((line) => ({ line, qty: Number(returnQty[line.invoice_item_id] ?? 0) }))
    .filter((row) => Number.isFinite(row.qty) && row.qty > 0);
  const creditEst = returnLines.reduce(
    (sum, row) => sum + row.qty * Number(row.line.unit_price) * paidRatio,
    0,
  );
  const replacementEst = lines.reduce((sum, line) => sum + lineTotal(line), 0);
  const differenceEst = Math.round((replacementEst - creditEst) * 100) / 100;
  const pays = differenceEst > 0.005;
  const getsBack = differenceEst < -0.005;
  const tenderedNum = Number(tendered);
  const changeEst =
    pays && tendered !== '' && Number.isFinite(tenderedNum) && tenderedNum >= differenceEst
      ? Math.round((tenderedNum - differenceEst) * 100) / 100
      : null;

  const canSubmit =
    !!invoice &&
    invoice.status === 'completed' &&
    !creditSale &&
    returnLines.length > 0 &&
    lines.length > 0 &&
    !lookupMut.isPending;

  const mut = useMutation({
    mutationFn: async () => {
      if (!invoice) throw new Error('no invoice');
      const payload = {
        branch_id: branchId,
        original_invoice_id: invoice.invoice_id,
        return_lines: returnLines.map((row) => ({
          invoice_item_id: row.line.invoice_item_id,
          quantity: String(row.qty),
        })),
        new_lines: lines.map((line) => ({
          quantity: line.qty,
          medication_id: line.medicationId,
          packaging_id: line.packagingId,
        })),
        payments: pays
          ? [{ method: payMethod, amount: null } as { method: typeof payMethod; amount: null }]
          : [],
        refund_method: refundMethod,
        reason: reason.trim() || null,
      };
      try {
        return await createExchange(payload);
      } catch (e) {
        // E-EXC-003 is "the difference is not settled" and it fires in BOTH
        // directions: something is still owed, or the trade-in already covers
        // everything and a payment line must not be sent. The screen's figures
        // are estimates (the server prices the replacement itself), so on that
        // one code retry ONCE with the other settlement shape before showing it.
        if (e instanceof ApiRequestError && e.code === 'E-EXC-003') {
          return await createExchange({
            ...payload,
            payments: payload.payments.length ? [] : [{ method: payMethod, amount: null }],
          });
        }
        throw e;
      }
    },
    onSuccess: (data) => {
      setResult(data);
      reset();
      toast.success(t('exchange.done'));
    },
    onError: onErr,
  });

  if (!allowed) {
    return (
      <div className="mx-auto max-w-md space-y-3 py-16 text-center">
        <p className="text-3xl" role="img" aria-label={t('errors.E-AUTH-002')}>
          🔒
        </p>
        <p className="text-lg font-semibold text-text">{t('errors.E-AUTH-002')}</p>
        <p className="text-sm text-muted-text">{t('require_permission.hint')}</p>
      </div>
    );
  }

  if (result) {
    return (
      <ExchangeResultCard
        result={result}
        currency={result.currency_code || currency}
        onNew={() => setResult(null)}
      />
    );
  }

  return (
    <div className="space-y-6">
      <p className="text-sm text-text-secondary">{t('exchange.intro')}</p>

      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (invoiceNumber.trim() && !lookupMut.isPending) lookupMut.mutate();
        }}
      >
        <div className="min-w-56 flex-1 space-y-1.5">
          <Label>{t('returns.invoice_number')}</Label>
          <Input
            className="font-mono"
            value={invoiceNumber}
            onChange={(e) => setInvoiceNumber(e.target.value)}
            placeholder="INV-20260713-0001"
            autoFocus
          />
        </div>
        <Button type="submit" disabled={!invoiceNumber.trim() || lookupMut.isPending}>
          {t('returns.search')}
        </Button>
        {invoice && (
          <Button type="button" variant="ghost" onClick={reset}>
            {t('exchange.change_invoice')}
          </Button>
        )}
      </form>

      {invoice && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-border bg-surface-elevated px-3 py-2 text-sm">
            <span className="text-text-secondary">
              {t('returns.invoice_number')}:{' '}
              <span className="font-mono font-semibold text-text">{invoice.invoice_number}</span>
            </span>
            <Badge tone={invoice.status === 'completed' ? 'success' : 'danger'}>
              {t(`returns.status_${invoice.status}`) === `returns.status_${invoice.status}`
                ? invoice.status
                : t(`returns.status_${invoice.status}`)}
            </Badge>
          </div>

          {invoice.status !== 'completed' ? (
            <p className="text-sm text-danger">{t('returns.not_completed')}</p>
          ) : creditSale ? (
            <p className="rounded-[var(--radius-md)] border border-warning-border bg-warning-soft px-3 py-2 text-sm text-warning-text">
              {t('exchange.blocked_credit')}
            </p>
          ) : (
            <>
              {/* 1) what comes back */}
              <Card>
                <CardContent className="space-y-3 pt-6">
                  <h2 className="text-sm font-bold text-text-secondary">
                    {t('exchange.returns_title')}
                  </h2>
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[34rem] text-sm">
                      <thead>
                        <tr className="border-b border-border text-xs text-muted-text">
                          <th className="p-2 text-start">{t('returns.medication')}</th>
                          <th className="p-2 text-start">{t('returns.sold')}</th>
                          <th className="p-2 text-start">{t('returns.returnable')}</th>
                          <th className="p-2 text-start">{t('exchange.return_qty')}</th>
                          <th className="p-2 text-start">{t('pos.unit_price')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {invoice.lines.map((line) => {
                          const max = Number(line.returnable_qty);
                          return (
                            <tr key={line.invoice_item_id} className="border-b border-border/60">
                              <td className="p-2 font-medium text-text">
                                {line.trade_name_ar ?? line.trade_name}
                                <span className="ms-1 text-xs text-text-subtle">
                                  ({line.packaging_name_ar})
                                </span>
                              </td>
                              <td className="p-2 tabular-nums text-text-secondary">
                                {line.sold_qty}
                              </td>
                              <td className="p-2 tabular-nums text-text-secondary">
                                {line.returnable_qty}
                              </td>
                              <td className="p-2">
                                <Input
                                  className="w-24"
                                  inputMode="decimal"
                                  disabled={max <= 0}
                                  value={returnQty[line.invoice_item_id] ?? ''}
                                  onChange={(e) =>
                                    setReturnQty((q) => ({
                                      ...q,
                                      [line.invoice_item_id]: e.target.value,
                                    }))
                                  }
                                  placeholder="0"
                                />
                              </td>
                              <td className="p-2 tabular-nums text-text-secondary">
                                {formatMoney(line.unit_price, currency)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </CardContent>
              </Card>

              {/* 2) what goes out instead */}
              <Card>
                <CardContent className="space-y-3 pt-6">
                  <h2 className="text-sm font-bold text-text-secondary">
                    {t('exchange.replacements_title')}
                  </h2>
                  <div className="relative">
                    <Input
                      className="h-11"
                      value={term}
                      onChange={(e) => {
                        setTerm(e.target.value);
                        setResults(null);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          void search(term);
                        } else if (e.key === 'Escape') {
                          setResults(null);
                        }
                      }}
                      placeholder={t('exchange.add_placeholder')}
                    />
                    {searching && (
                      <p className="absolute mt-1 text-xs text-muted-text">{t('pos.searching')}</p>
                    )}
                    {results && (
                      <div className="absolute z-10 mt-1 max-h-56 w-full overflow-y-auto rounded-[var(--radius-md)] border border-border bg-surface-elevated shadow-lg">
                        {results.length === 0 ? (
                          <p className="px-3 py-2 text-sm text-muted-text">
                            {t('exchange.search_empty')}
                          </p>
                        ) : (
                          results.map((r) => (
                            <button
                              key={r.id}
                              type="button"
                              className="block w-full px-3 py-2 text-start text-sm hover:bg-primary-50"
                              onClick={() => void addByMedication(r.id)}
                            >
                              {r.name}
                            </button>
                          ))
                        )}
                      </div>
                    )}
                  </div>

                  {lines.length === 0 ? (
                    <p className="py-4 text-center text-sm text-muted-text">
                      {t('exchange.no_replacements')}
                    </p>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full min-w-[34rem] text-sm">
                        <thead>
                          <tr className="border-b border-border text-xs text-muted-text">
                            <th className="p-2 text-start">{t('inventory.medication')}</th>
                            <th className="p-2 text-start">{t('pos.unit')}</th>
                            <th className="p-2 text-start">{t('pos.qty')}</th>
                            <th className="p-2 text-start">{t('pos.unit_price')}</th>
                            <th className="p-2 text-start">{t('pos.line_total')}</th>
                            <th className="p-2"></th>
                          </tr>
                        </thead>
                        <tbody>
                          {lines.map((line) => (
                            <tr key={line.key} className="border-b border-border/60">
                              <td className="p-2 font-medium text-text">{line.name}</td>
                              <td className="p-2">
                                <Select
                                  className="h-8"
                                  value={line.packagingId}
                                  onChange={(e) => switchUnit(line.key, e.target.value)}
                                >
                                  {line.levels.map((lv) => (
                                    <option key={lv.id} value={lv.id}>
                                      {lv.name_ar}
                                    </option>
                                  ))}
                                </Select>
                              </td>
                              <td className="p-2">
                                <Input
                                  className="w-20"
                                  inputMode="decimal"
                                  value={line.qty}
                                  onChange={(e) => setQty(line.key, e.target.value)}
                                />
                              </td>
                              <td className="p-2 tabular-nums text-text-secondary">
                                {formatMoney(line.unitPrice, currency)}
                              </td>
                              <td className="p-2 tabular-nums font-semibold text-text">
                                {formatMoneyHalfEven(lineTotal(line))}
                              </td>
                              <td className="p-2">
                                <button
                                  type="button"
                                  className="text-danger hover:underline"
                                  aria-label={t('pos.remove')}
                                  onClick={() => removeLine(line.key)}
                                >
                                  ✕
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  <p className="text-xs text-text-subtle">{t('exchange.add_hint')}</p>
                </CardContent>
              </Card>

              {/* 3) the difference, and how it settles */}
              <Card>
                <CardContent className="space-y-4 pt-6">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <Summary
                      label={t('exchange.credit')}
                      value={formatMoneyHalfEven(creditEst)}
                      currency={currency}
                    />
                    <Summary
                      label={t('exchange.new_total')}
                      value={formatMoneyHalfEven(replacementEst)}
                      currency={currency}
                    />
                    <Summary
                      label={
                        pays
                          ? t('exchange.difference_pay')
                          : getsBack
                            ? t('exchange.difference_back')
                            : t('exchange.difference_none')
                      }
                      value={
                        pays || getsBack
                          ? formatMoneyHalfEven(Math.abs(differenceEst))
                          : formatMoneyHalfEven(0)
                      }
                      currency={currency}
                      highlight
                    />
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {pays ? (
                      <>
                        <div className="space-y-1.5">
                          <Label>{t('exchange.pay_method')}</Label>
                          <Select
                            value={payMethod}
                            onChange={(e) => setPayMethod(e.target.value as 'cash' | 'card')}
                          >
                            {PAY_METHODS.map((m) => (
                              <option key={m} value={m}>
                                {t(`exchange.settle_${m}`)}
                              </option>
                            ))}
                          </Select>
                        </div>
                        {payMethod === 'cash' && (
                          <div className="space-y-1.5">
                            <Label>{t('exchange.tendered')}</Label>
                            <Input
                              inputMode="decimal"
                              value={tendered}
                              onChange={(e) => setTendered(e.target.value)}
                              placeholder={formatMoneyHalfEven(differenceEst)}
                            />
                            {changeEst !== null && (
                              <p className="text-xs text-text-secondary">
                                {t('exchange.change')}:{' '}
                                <span className="font-semibold tabular-nums">
                                  {formatMoneyHalfEven(changeEst)}
                                </span>{' '}
                                {currency}
                              </p>
                            )}
                          </div>
                        )}
                      </>
                    ) : getsBack ? (
                      <div className="space-y-1.5">
                        <Label>{t('exchange.refund_method')}</Label>
                        <Select
                          value={refundMethod}
                          onChange={(e) => setRefundMethod(e.target.value as RefundMethod)}
                        >
                          {REFUND_METHODS.map((m) => (
                            <option key={m} value={m}>
                              {t(`returns.method_${m}`)}
                            </option>
                          ))}
                        </Select>
                      </div>
                    ) : null}
                    <div className="space-y-1.5">
                      <Label>{t('exchange.reason')}</Label>
                      <Input
                        value={reason}
                        maxLength={500}
                        onChange={(e) => setReason(e.target.value)}
                        placeholder={t('exchange.reason_placeholder')}
                      />
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border pt-4">
                    {!canSubmit && (
                      <span className="me-auto text-xs text-muted-text">
                        {t('exchange.need_both')}
                      </span>
                    )}
                    <Button
                      type="button"
                      size="lg"
                      disabled={!canSubmit || mut.isPending}
                      onClick={() => mut.mutate()}
                    >
                      {mut.isPending ? t('exchange.submitting') : t('exchange.submit')}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </>
      )}
    </div>
  );
}

function Summary({
  label,
  value,
  currency,
  highlight = false,
}: {
  label: string;
  value: string;
  currency: string;
  highlight?: boolean;
}) {
  return (
    <div
      className={`rounded-[var(--radius-md)] border p-3 ${
        highlight ? 'border-primary-500 bg-primary-50/60' : 'border-border'
      }`}
    >
      <p className="text-[11px] text-muted-text">{label}</p>
      <p className="tabular-nums text-lg font-bold text-text">
        {value} <span className="text-xs font-medium text-muted-text">{currency}</span>
      </p>
    </div>
  );
}

function ExchangeResultCard({
  result,
  currency,
  onNew,
}: {
  result: ExchangeResult;
  currency: string;
  onNew: () => void;
}) {
  const difference = Number(result.difference);
  return (
    <Card>
      <CardContent className="space-y-4 pt-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-bold text-text">{t('exchange.done')}</h2>
          <Badge tone="success">{t(`exchange.settle_${result.settlement_method}`)}</Badge>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="rounded-[var(--radius-md)] border border-border p-3">
            <p className="text-[11px] text-muted-text">{t('exchange.credit_note')}</p>
            <p className="font-mono text-sm font-semibold text-text">{result.return_number}</p>
            <p className="mt-1 tabular-nums text-sm text-text-secondary">
              {formatMoney(result.return_total, currency)}
            </p>
          </div>
          <div className="rounded-[var(--radius-md)] border border-border p-3">
            <p className="text-[11px] text-muted-text">{t('exchange.new_invoice')}</p>
            <p className="font-mono text-sm font-semibold text-text">{result.new_invoice_number}</p>
            <p className="mt-1 tabular-nums text-sm text-text-secondary">
              {formatMoney(result.new_total, currency)}
            </p>
          </div>
        </div>
        <div className="flex items-center justify-between rounded-[var(--radius-md)] border border-primary-500 bg-primary-50/60 p-3">
          <span className="text-sm text-text-secondary">
            {difference > 0
              ? t('exchange.difference_pay')
              : difference < 0
                ? t('exchange.difference_back')
                : t('exchange.difference_none')}
          </span>
          <span className="tabular-nums text-lg font-bold text-text">
            {formatMoney(Math.abs(difference).toFixed(2), currency)}
          </span>
        </div>
        <div className="flex justify-end">
          <Button onClick={onNew}>{t('exchange.new')}</Button>
        </div>
      </CardContent>
    </Card>
  );
}

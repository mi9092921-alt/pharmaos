'use client';

import { ERROR_CODES } from '@pharmaos/shared';
import {
  ConfirmDialog,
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
  Tabs,
} from '@pharmaos/ui';

import { DateInput } from '@/components/date-input';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import {
  ApiRequestError,
  createPurchaseOrder,
  createPurchaseSupplier,
  getMedication,
  getPurchaseOrder,
  listInventoryBranches,
  listPurchaseOrders,
  listPurchaseSuppliers,
  purchaseOrderAction,
  receivePurchaseOrder,
  searchMedications,
  updatePurchaseSupplier,
  type MedOption,
  type PackagingLevel,
  type PurchaseOrder,
  type SupplierDetail,
} from '@/lib/api';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { formatMoney } from '@/lib/format';
import { RequirePermission } from '@/components/require-permission';
import { useAuth } from '@/lib/auth-store';
import { useDebouncedValue } from '@/lib/use-debounced-value';
import { toast } from '@/lib/toast-store';

/** Every failure the user sees is Arabic and tells them what to do next: a
 * known API code gets its translated sentence, anything else gets one plain
 * instruction instead of a raw code or an English server message. */
function errorCodeOf(e: unknown): string {
  return e instanceof ApiRequestError ? e.code : 'E-SYS-001';
}

function errorText(code: string | null): string {
  if (!code) return '';
  const localized = t(`errors.${code}`);
  return localized === `errors.${code}` ? t('purch.generic_error') : localized;
}

export default function PurchasesPage() {
  return (
    <RequirePermission permission="purchases.view">
      <PurchasesShell />
    </RequirePermission>
  );
}

function PurchasesShell() {
  const [tab, setTab] = useState<'orders' | 'suppliers'>('orders');
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <PageHeader title={t('nav.purchases')} />
      <div className="flex gap-1 border-b border-border">
        <Tabs
          value={tab}
          onChange={setTab}
          items={[
            { value: 'orders', label: t('po.tab_orders') },
            { value: 'suppliers', label: t('po.tab_suppliers') },
          ]}
        />
      </div>
      {tab === 'orders' ? <OrdersTab /> : <SuppliersTab />}
    </div>
  );
}

// ================================ Orders ================================

const STATUS_TONE: Record<string, 'neutral' | 'warning' | 'primary' | 'success' | 'danger'> = {
  draft: 'neutral',
  pending_approval: 'warning',
  approved: 'primary',
  partially_received: 'warning',
  received: 'success',
  cancelled: 'danger',
};

function OrderStatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? 'neutral'}>{t(`po.status_${status}`)}</Badge>;
}

function OrdersTab() {
  const canCreatePo = useAuth((s) => s.hasPermission('purchases.create'));
  const qc = useQueryClient();
  const [branchId, setBranchId] = useState('');
  const [showCreate, setShowCreate] = useState(false);
  const [detailId, setDetailId] = useState<string | null>(null);

  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  useEffect(() => {
    const first = branchesQuery.data?.[0];
    if (!branchId && first) setBranchId(first.id);
  }, [branchId, branchesQuery.data]);

  const suppliersQuery = useQuery({
    queryKey: ['po-suppliers-active'],
    queryFn: () => listPurchaseSuppliers({ activeOnly: true }),
  });
  const ordersQuery = useQuery({
    queryKey: ['po-orders', branchId],
    queryFn: () => listPurchaseOrders({ branch_id: branchId }),
    enabled: !!branchId,
  });
  const invalidate = () => qc.invalidateQueries({ queryKey: ['po-orders'] });
  const supplierName = (id: string) =>
    suppliersQuery.data?.find((s) => s.id === id)?.name ?? id.slice(0, 8);

  const branches = branchesQuery.data ?? [];
  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Spinner />
      </div>
    );
  }
  if (branches.length === 0) {
    return <p className="py-8 text-center text-sm text-muted-text">{t('po.no_branch')}</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Label>{t('po.branch')}</Label>
          <Select value={branchId} onChange={(e) => setBranchId(e.target.value)} className="h-9">
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>
        </div>
        {canCreatePo && <Button onClick={() => setShowCreate(true)}>{t('po.new')}</Button>}
      </div>

      <Card>
        <CardContent className="pt-6">
          {ordersQuery.isError ? (
            <p className="py-6 text-center text-sm text-danger">
              {formatApiErrorMessage(ordersQuery.error)}
            </p>
          ) : ordersQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : (
            <OrdersTable
              rows={ordersQuery.data ?? []}
              supplierName={supplierName}
              onOpen={setDetailId}
              canCreate={canCreatePo}
            />
          )}
        </CardContent>
      </Card>

      {showCreate && (
        <CreateOrderModal
          branchId={branchId}
          currency={branches.find((b) => b.id === branchId)?.currency_code ?? 'EGP'}
          suppliers={suppliersQuery.data ?? []}
          onClose={() => setShowCreate(false)}
          onCreated={() => {
            setShowCreate(false);
            invalidate();
            toast.success(t('po.created_ok'));
          }}
        />
      )}

      {detailId && (
        <OrderDetailModal
          poId={detailId}
          onClose={() => setDetailId(null)}
          onChanged={invalidate}
        />
      )}
    </div>
  );
}

function OrdersTable({
  rows,
  supplierName,
  onOpen,
  canCreate,
}: {
  rows: PurchaseOrder[];
  supplierName: (id: string) => string;
  onOpen: (id: string) => void;
  canCreate: boolean;
}) {
  if (rows.length === 0) {
    return (
      <div className="py-8 text-center">
        <p className="text-sm font-medium text-text-secondary">{t('po.empty')}</p>
        <p className="mt-1 text-sm text-muted-text">
          {canCreate ? t('po.empty_hint_new') : t('po.empty_hint_view')}
        </p>
      </div>
    );
  }
  return (
    <table className="w-full text-start text-sm">
      <thead>
        <tr className="border-b border-border text-start text-xs text-muted-text">
          <th className="p-2 text-start">{t('po.number')}</th>
          <th className="p-2 text-start">{t('po.supplier')}</th>
          <th className="p-2 text-start">{t('po.status')}</th>
          <th className="p-2 text-start">{t('po.total')}</th>
          <th className="p-2 text-start">{t('po.actions')}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((po) => (
          <tr key={po.id} className="border-b border-border/60">
            <td className="numeric p-2 font-medium text-text">{po.po_number}</td>
            <td className="p-2 text-text-secondary">{supplierName(po.supplier_id)}</td>
            <td className="p-2">
              <OrderStatusBadge status={po.status} />
            </td>
            <td className="numeric p-2 text-text-secondary">
              {formatMoney(po.total, po.currency_code)}
            </td>
            <td className="p-2">
              <Button size="sm" variant="ghost" onClick={() => onOpen(po.id)}>
                {t('po.open')}
              </Button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

interface LineDraft {
  uid: string;
  medication_id: string;
  label: string;
  packaging: PackagingLevel[];
  packaging_id: string;
  qty: string;
  cost: string;
}

/**
 * Smallest-unit equivalent of one unit of the selected packaging level
 * (product of the DEEPER levels' qty_in_parent) — mirrors the server-side
 * catalog_service.smallest_unit_factor used at receiving time.
 */
function baseFactor(packaging: PackagingLevel[], packagingId: string): number {
  const selected = packaging.find((p) => p.id === packagingId);
  if (!selected) return 1;
  return packaging
    .filter((p) => p.level > selected.level)
    .reduce((acc, p) => acc * Number(p.qty_in_parent ?? 1), 1);
}

function deepestUnitName(packaging: PackagingLevel[]): string {
  return [...packaging].sort((a, b) => b.level - a.level)[0]?.name_ar ?? '';
}

const fmtQty = (n: number) => String(Number(n.toFixed(3)));

function CreateOrderModal({
  branchId,
  currency,
  suppliers,
  onClose,
  onCreated,
}: {
  branchId: string;
  currency: string;
  suppliers: SupplierDetail[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const [supplierId, setSupplierId] = useState(suppliers[0]?.id ?? '');
  const [expectedDate, setExpectedDate] = useState('');
  const [notes, setNotes] = useState('');
  const [lines, setLines] = useState<LineDraft[]>([]);
  const [medTerm, setMedTerm] = useState('');
  const [error, setError] = useState<string | null>(null);

  // Keyboard entry for a PO: type → arrows → Enter adds the line and returns
  // the cursor to the search box; Enter inside qty/cost hops to the next field.
  // The hit list is skipped by Tab (tabIndex -1) so it never traps the cursor.
  const medTermRef = useRef<HTMLInputElement>(null);
  const costRefs = useRef<Record<string, HTMLInputElement | null>>({});
  const [medIdx, setMedIdx] = useState(0);
  const debouncedMedTerm = useDebouncedValue(medTerm, 250);

  const medQuery = useQuery({
    queryKey: ['po-med-search', debouncedMedTerm],
    queryFn: () => searchMedications(debouncedMedTerm),
    enabled: debouncedMedTerm.trim().length >= 2,
  });

  // The debounce holds the PREVIOUS term for up to 250 ms, so right after a line
  // is added the old hit list is still in hand and a fast second Enter would add
  // the same line again. Only trust hits that belong to what is typed now.
  const medHits = debouncedMedTerm === medTerm ? (medQuery.data ?? []) : [];

  const addLineMut = useMutation({
    mutationFn: (m: MedOption) => getMedication(m.id),
    onSuccess: (detail, m) => {
      const def = detail.packaging.find((p) => p.is_default_sale) ?? detail.packaging[0];
      if (!def) {
        toast.error(t('po.no_results'));
        return;
      }
      setLines((prev) => [
        ...prev,
        {
          uid: crypto.randomUUID(),
          medication_id: m.id,
          label: m.trade_name_ar ?? m.trade_name,
          packaging: detail.packaging,
          packaging_id: def.id,
          qty: '',
          cost: '',
        },
      ]);
      setMedTerm('');
      setMedIdx(0);
      // Keep the cursor in the search box: the next line is one type-away.
      medTermRef.current?.focus();
    },
    onError: (e) => toast.error(errorText(errorCodeOf(e))),
  });

  const createMut = useMutation({
    mutationFn: () =>
      createPurchaseOrder({
        branch_id: branchId,
        supplier_id: supplierId,
        expected_date: expectedDate || null,
        notes: notes || null,
        lines: lines.map((l) => ({
          medication_id: l.medication_id,
          packaging_id: l.packaging_id,
          qty_ordered: l.qty,
          unit_cost: l.cost,
        })),
      }),
    onSuccess: onCreated,
    onError: (e) => setError(errorCodeOf(e)),
  });

  const updateLine = (uid: string, patch: Partial<LineDraft>) =>
    setLines((prev) => prev.map((l) => (l.uid === uid ? { ...l, ...patch } : l)));
  const removeLine = (uid: string) => setLines((prev) => prev.filter((l) => l.uid !== uid));

  // One plain sentence per missing piece, shown next to the button that is
  // waiting on it — never a bare "validation error".
  const missing: string[] = [];
  if (supplierId === '') missing.push(t('po.need_supplier'));
  if (lines.length === 0) missing.push(t('po.need_lines'));
  else if (lines.some((l) => !(Number(l.qty) > 0) || l.cost === '' || Number(l.cost) < 0))
    missing.push(t('po.need_line_values'));

  const estTotal = lines.reduce((sum, l) => {
    const qty = Number(l.qty);
    const cost = Number(l.cost);
    if (!(qty > 0) || l.cost === '' || !(cost >= 0)) return sum;
    return sum + qty * baseFactor(l.packaging, l.packaging_id) * cost;
  }, 0);

  return (
    <Modal open onClose={onClose} title={t('po.new')} className="max-w-3xl">
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label={t('po.supplier')}>
            <Select value={supplierId} onChange={(e) => setSupplierId(e.target.value)}>
              <option value="">—</option>
              {suppliers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('po.expected_date')}>
            <DateInput
              value={expectedDate}
              onChange={(e) => setExpectedDate(e.target.value)}
              aria-label={t('po.expected_date')}
            />
          </Field>
          <Field label={t('po.notes')}>
            <Input value={notes} onChange={(e) => setNotes(e.target.value)} />
          </Field>
        </div>

        <div className="space-y-2">
          <Label>{t('po.add_line')}</Label>
          <Input
            ref={medTermRef}
            placeholder={t('po.search_med')}
            value={medTerm}
            onChange={(e) => {
              setMedTerm(e.target.value);
              setMedIdx(0);
            }}
            onKeyDown={(e) => {
              const hits = medHits;
              if (hits.length === 0) return;
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setMedIdx((i) => Math.min(i + 1, hits.length - 1));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setMedIdx((i) => Math.max(i - 1, 0));
              } else if (e.key === 'Enter') {
                e.preventDefault();
                const hit = hits[medIdx];
                // One add at a time: a second Enter while the line is still
                // resolving would queue the same medication twice.
                if (hit && !addLineMut.isPending) addLineMut.mutate(hit);
              } else if (e.key === 'Escape') {
                setMedTerm('');
              }
            }}
          />
          {medTerm.trim().length < 2 && (
            <p className="text-xs text-muted-text">{t('po.search_hint')}</p>
          )}
          {medTerm.trim().length >= 2 && (
            <div className="max-h-40 overflow-auto rounded-[var(--radius-md)] border border-border">
              {debouncedMedTerm !== medTerm || medQuery.isLoading ? (
                <p className="p-2 text-xs text-muted-text">{t('po.searching')}</p>
              ) : medHits.length === 0 ? (
                <p className="p-2 text-xs text-muted-text">{t('po.no_results')}</p>
              ) : (
                medHits.map((m, i) => (
                  <button
                    key={m.id}
                    type="button"
                    tabIndex={-1}
                    onClick={() => {
                      if (!addLineMut.isPending) addLineMut.mutate(m);
                    }}
                    onMouseEnter={() => setMedIdx(i)}
                    className={`block w-full px-3 py-2 text-start text-sm ${
                      i === medIdx ? 'bg-primary-50 text-primary-700' : 'hover:bg-primary-50'
                    }`}
                  >
                    {m.trade_name_ar ?? m.trade_name}
                  </button>
                ))
              )}
            </div>
          )}
        </div>

        {lines.length > 0 && (
          <table className="w-full text-start text-sm">
            <thead>
              <tr className="border-b border-border text-xs text-muted-text">
                <th className="p-2 text-start">{t('po.medication')}</th>
                <th className="p-2 text-start">{t('po.packaging')}</th>
                <th className="p-2 text-start">{t('po.qty_ordered')}</th>
                <th className="p-2 text-start">{t('po.unit_cost')}</th>
                <th className="p-2" />
              </tr>
            </thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.uid} className="border-b border-border/60">
                  <td className="p-2 text-text">{l.label}</td>
                  <td className="p-2">
                    <Select
                      className="h-8"
                      value={l.packaging_id}
                      onChange={(e) => updateLine(l.uid, { packaging_id: e.target.value })}
                    >
                      {l.packaging.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name_ar}
                        </option>
                      ))}
                    </Select>
                  </td>
                  <td className="p-2">
                    <Input
                      className="numeric h-8 w-24"
                      placeholder={t('po.qty_placeholder')}
                      value={l.qty}
                      onChange={(e) => updateLine(l.uid, { qty: e.target.value })}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          costRefs.current[l.uid]?.focus();
                        }
                      }}
                    />
                    {Number(l.qty) > 0 && baseFactor(l.packaging, l.packaging_id) > 1 && (
                      <p className="numeric mt-1 text-[11px] text-muted-text">
                        = {fmtQty(Number(l.qty) * baseFactor(l.packaging, l.packaging_id))}{' '}
                        {deepestUnitName(l.packaging)}
                      </p>
                    )}
                  </td>
                  <td className="p-2">
                    <Input
                      ref={(el) => {
                        costRefs.current[l.uid] = el;
                      }}
                      className="numeric h-8 w-24"
                      placeholder={t('po.cost_placeholder')}
                      value={l.cost}
                      onChange={(e) => updateLine(l.uid, { cost: e.target.value })}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          medTermRef.current?.focus();
                        }
                      }}
                    />
                  </td>
                  <td className="p-2">
                    <Button size="sm" variant="ghost" onClick={() => removeLine(l.uid)}>
                      {t('po.remove')}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {lines.length > 0 && <p className="text-xs text-muted-text">{t('po.qty_unit_note')}</p>}

        {error && (
          <p role="alert" className="text-sm text-danger">
            {errorText(error)}
          </p>
        )}
        <div className="flex flex-wrap items-end justify-between gap-3 border-t border-border pt-3">
          <div className="space-y-1">
            <p className="numeric text-sm font-semibold text-text">
              {t('po.est_total', { total: formatMoney(estTotal, currency) })}
            </p>
            <p className={missing.length > 0 ? 'text-xs text-warning' : 'text-xs text-success'}>
              {missing.length > 0 ? missing.join(' ') : t('po.ready_to_create')}
            </p>
          </div>
          <div className="flex gap-2">
            <Button type="button" variant="outline" onClick={onClose}>
              {t('po.cancel')}
            </Button>
            <Button
              type="button"
              disabled={missing.length > 0 || createMut.isPending}
              onClick={() => {
                setError(null);
                createMut.mutate();
              }}
            >
              {createMut.isPending ? t('po.creating') : t('po.create')}
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

type ReceiptRow = { batch: string; expiry: string; qty: string };

function OrderDetailModal({
  poId,
  onClose,
  onChanged,
}: {
  poId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const qc = useQueryClient();
  const [receiving, setReceiving] = useState(false);
  const [rows, setRows] = useState<Record<string, ReceiptRow>>({});
  const detailQuery = useQuery({
    queryKey: ['po-detail', poId],
    queryFn: () => getPurchaseOrder(poId),
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['po-detail', poId] });
    onChanged();
  };

  // The order-detail response names each product on its line, so the screen
  // never fans out one medication request per line.
  const itemName = (it: { medication_name_ar: string | null; medication_name: string | null }) =>
    it.medication_name_ar ?? it.medication_name ?? t('po.item_loading');

  const [confirmCancelPo, setConfirmCancelPo] = useState(false);
  const canSubmitPo = useAuth((s) => s.hasPermission('purchases.create'));
  const canApprovePo = useAuth((s) => s.hasPermission('purchases.approve'));
  const canReceivePo = useAuth((s) => s.hasPermission('purchases.receive'));
  const actionMut = useMutation({
    mutationFn: (action: 'submit' | 'approve' | 'cancel') => purchaseOrderAction(poId, action),
    onSuccess: () => {
      refresh();
      toast.success(t('po.action_ok'));
    },
    onError: (e) => toast.error(errorText(errorCodeOf(e))),
  });
  const receiveKeyRef = useRef<{ payload: string; key: string } | null>(null);
  const newReceiptKey = () =>
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? `po-rcv-${crypto.randomUUID()}`
      : `po-rcv-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

  const receiveMut = useMutation({
    mutationFn: () => {
      const receipts = Object.entries(rows)
        .filter(([, v]) => Number(v.qty) > 0)
        .map(([itemId, v]) => ({
          purchase_item_id: itemId,
          batch_number: v.batch,
          expiry_date: v.expiry,
          quantity: v.qty,
        }));
      const payload = JSON.stringify(receipts);
      if (!receiveKeyRef.current || receiveKeyRef.current.payload !== payload) {
        receiveKeyRef.current = { payload, key: newReceiptKey() };
      }
      return receivePurchaseOrder(poId, receipts, receiveKeyRef.current.key);
    },
    onSuccess: () => {
      receiveKeyRef.current = null;
      setReceiving(false);
      setRows({});
      refresh();
      toast.success(t('po.received_ok'));
    },
    onError: (e) => {
      if (errorCodeOf(e) !== ERROR_CODES.SYNC_CONFLICT) {
        toast.error(errorText(errorCodeOf(e)));
        return;
      }
      // Show what was really received before the user decides to send again.
      receiveKeyRef.current = null;
      setRows({});
      refresh();
      toast.error(t('po.receive_conflict'));
    },
  });

  const setRow = (itemId: string, patch: Partial<ReceiptRow>) =>
    setRows((prev) => ({
      ...prev,
      [itemId]: { batch: '', expiry: '', qty: '', ...prev[itemId], ...patch },
    }));

  // A row counts only when it can actually be received: quantity, batch
  // number and expiry date are all required by the API.
  const completeRows = Object.values(rows).filter(
    (r) => Number(r.qty) > 0 && r.batch.trim() !== '' && r.expiry !== '',
  );
  const fillRemaining = () => {
    const next: Record<string, ReceiptRow> = { ...rows };
    for (const it of detailQuery.data?.items ?? []) {
      const remaining = Number(it.qty_ordered) - Number(it.qty_received);
      if (remaining > 0) {
        next[it.id] = { ...(next[it.id] ?? { batch: '', expiry: '' }), qty: fmtQty(remaining) };
      }
    }
    setRows(next);
  };

  const po = detailQuery.data;
  return (
    <Modal open onClose={onClose} title={t('po.detail_title')} className="max-w-3xl">
      {!po ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="numeric font-semibold text-text">{po.po_number}</div>
            <OrderStatusBadge status={po.status} />
          </div>
          <div className="text-sm text-text-secondary">
            {t('po.total')}:{' '}
            <span className="numeric">{formatMoney(po.total, po.currency_code)}</span>
          </div>

          {receiving ? (
            <div className="space-y-3">
              {(po.items ?? []).map((it) => {
                const remaining = Math.max(0, Number(it.qty_ordered) - Number(it.qty_received));
                return (
                  <div key={it.id} className="rounded-[var(--radius-md)] border border-border p-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <p className="font-medium text-text">{itemName(it)}</p>
                      <p className="text-xs text-text-secondary">
                        {t('po.remaining')}: <span className="numeric">{fmtQty(remaining)}</span>{' '}
                        {it.packaging_name_ar}
                      </p>
                    </div>
                    <p className="mt-0.5 text-xs text-muted-text">
                      {t('po.qty_ordered')}: <span className="numeric">{it.qty_ordered}</span>
                      {' · '}
                      {t('po.qty_received')}: <span className="numeric">{it.qty_received}</span>
                      {' · '}
                      {t('po.unit_cost')}:{' '}
                      <span className="numeric">{formatMoney(it.unit_cost, po.currency_code)}</span>
                    </p>
                    <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
                      <Field label={t('po.batch_number')}>
                        <Input
                          className="h-9"
                          placeholder={t('po.batch_placeholder')}
                          value={rows[it.id]?.batch ?? ''}
                          onChange={(e) => setRow(it.id, { batch: e.target.value })}
                        />
                      </Field>
                      <Field label={t('po.expiry')}>
                        <DateInput
                          className="h-9"
                          value={rows[it.id]?.expiry ?? ''}
                          onChange={(e) => setRow(it.id, { expiry: e.target.value })}
                          aria-label={t('po.expiry')}
                        />
                      </Field>
                      <Field label={t('po.qty_to_receive')}>
                        <Input
                          className="numeric h-9"
                          placeholder={it.packaging_name_ar ?? ''}
                          value={rows[it.id]?.qty ?? ''}
                          onChange={(e) => setRow(it.id, { qty: e.target.value })}
                        />
                      </Field>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <table className="w-full text-start text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('po.item')}</th>
                  <th className="whitespace-nowrap p-2 text-start">{t('po.qty_ordered')}</th>
                  <th className="whitespace-nowrap p-2 text-start">{t('po.qty_received')}</th>
                  <th className="whitespace-nowrap p-2 text-start">{t('po.remaining')}</th>
                  <th className="whitespace-nowrap p-2 text-start">{t('po.unit_cost')}</th>
                  <th className="whitespace-nowrap p-2 text-start">{t('po.line_total')}</th>
                </tr>
              </thead>
              <tbody>
                {(po.items ?? []).map((it) => (
                  <tr key={it.id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">{itemName(it)}</td>
                    <td className="numeric whitespace-nowrap p-2">
                      {it.qty_ordered}{' '}
                      <span className="text-xs text-muted-text">{it.packaging_name_ar}</span>
                    </td>
                    <td className="numeric whitespace-nowrap p-2">
                      {it.qty_received}{' '}
                      <span className="text-xs text-muted-text">{it.packaging_name_ar}</span>
                    </td>
                    <td className="numeric whitespace-nowrap p-2">
                      {fmtQty(Math.max(0, Number(it.qty_ordered) - Number(it.qty_received)))}{' '}
                      <span className="text-xs text-muted-text">{it.packaging_name_ar}</span>
                    </td>
                    <td className="numeric whitespace-nowrap p-2">
                      {formatMoney(it.unit_cost, po.currency_code)}
                      <span className="text-xs text-muted-text"> / {it.packaging_name_ar}</span>
                    </td>
                    <td className="numeric whitespace-nowrap p-2">
                      {formatMoney(it.line_total, po.currency_code)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {receiving && canReceivePo && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] bg-surface p-3">
              <p className="text-xs text-text-secondary">{t('po.receive_hint')}</p>
              <Button size="sm" variant="outline" onClick={fillRemaining}>
                {t('po.receive_all')}
              </Button>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-end gap-2">
            {receiving && canReceivePo && (
              <p
                className={`me-auto text-xs ${
                  completeRows.length === 0 ? 'text-warning' : 'text-success'
                }`}
              >
                {completeRows.length === 0 ? t('po.receive_need_rows') : t('po.receive_ready')}
              </p>
            )}
            {po.status === 'draft' && canSubmitPo && (
              <Button size="sm" onClick={() => actionMut.mutate('submit')}>
                {t('po.submit')}
              </Button>
            )}
            {po.status === 'pending_approval' && canApprovePo && (
              <Button size="sm" onClick={() => actionMut.mutate('approve')}>
                {t('po.approve')}
              </Button>
            )}
            {['draft', 'pending_approval', 'approved'].includes(po.status) && (
              <>
                <Button size="sm" variant="outline" onClick={() => setConfirmCancelPo(true)}>
                  {t('po.cancel_order')}
                </Button>
                <ConfirmDialog
                  open={confirmCancelPo}
                  onClose={() => setConfirmCancelPo(false)}
                  onConfirm={() => {
                    actionMut.mutate('cancel');
                    setConfirmCancelPo(false);
                  }}
                  pending={actionMut.isPending}
                  title={t('po.cancel_order')}
                  message={t('confirm.cancel_po.body').replace('{po}', po.po_number)}
                  confirmLabel={t('po.cancel_order')}
                  cancelLabel={t('po.cancel')}
                />
              </>
            )}
            {['approved', 'partially_received'].includes(po.status) &&
              !receiving &&
              (canReceivePo ? (
                <Button size="sm" onClick={() => setReceiving(true)}>
                  {t('po.receive')}
                </Button>
              ) : (
                <p className="text-xs text-muted-text">{t('po.receive_no_permission')}</p>
              ))}
            {receiving && canReceivePo && (
              <Button
                size="sm"
                disabled={completeRows.length === 0 || receiveMut.isPending}
                onClick={() => receiveMut.mutate()}
              >
                {t('po.do_receive')}
              </Button>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

// ================================ Suppliers (P2-M1) ================================

interface SupplierForm {
  name: string;
  contact_name: string;
  phone: string;
  email: string;
  address: string;
  tax_registration_no: string;
  payment_terms: string;
  notes: string;
}

const EMPTY_FORM: SupplierForm = {
  name: '',
  contact_name: '',
  phone: '',
  email: '',
  address: '',
  tax_registration_no: '',
  payment_terms: '',
  notes: '',
};

/** Empty text -> null so optional fields clear cleanly (PATCH semantics). */
const nn = (v: string): string | null => (v.trim() === '' ? null : v.trim());

function formToPayload(f: SupplierForm): Record<string, unknown> {
  return {
    name: f.name.trim(),
    contact_name: nn(f.contact_name),
    phone: nn(f.phone),
    email: nn(f.email),
    address: nn(f.address),
    tax_registration_no: nn(f.tax_registration_no),
    payment_terms: nn(f.payment_terms),
    notes: nn(f.notes),
  };
}

function detailToForm(s: SupplierDetail): SupplierForm {
  return {
    name: s.name,
    contact_name: s.contact_name ?? '',
    phone: s.phone ?? '',
    email: s.email ?? '',
    address: s.address ?? '',
    tax_registration_no: s.tax_registration_no ?? '',
    payment_terms: s.payment_terms ?? '',
    notes: s.notes ?? '',
  };
}

function SuppliersTab() {
  const canManageSup = useAuth((s) => s.hasPermission('purchases.create'));
  const qc = useQueryClient();
  const [search, setSearch] = useState('');
  const [activeOnly, setActiveOnly] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<SupplierForm>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [editTarget, setEditTarget] = useState<SupplierDetail | null>(null);
  const [editForm, setEditForm] = useState<SupplierForm>(EMPTY_FORM);
  const [editError, setEditError] = useState<string | null>(null);

  const debouncedSearch = useDebouncedValue(search);
  const suppliersQuery = useQuery({
    queryKey: ['po-suppliers', debouncedSearch, activeOnly],
    queryFn: () => listPurchaseSuppliers({ search: debouncedSearch || undefined, activeOnly }),
  });
  const invalidate = () => qc.invalidateQueries({ queryKey: ['po-suppliers'] });

  const createMut = useMutation({
    mutationFn: () =>
      createPurchaseSupplier({
        name: form.name.trim(),
        contact_name: nn(form.contact_name),
        phone: nn(form.phone),
        email: nn(form.email),
        address: nn(form.address),
        tax_registration_no: nn(form.tax_registration_no),
        payment_terms: nn(form.payment_terms),
        notes: nn(form.notes),
      }),
    onSuccess: () => {
      setShowForm(false);
      setForm(EMPTY_FORM);
      setFormError(null);
      invalidate();
      toast.success(t('purchases.created_ok'));
    },
    onError: (e) => setFormError(errorCodeOf(e)),
  });

  const editMut = useMutation({
    mutationFn: (id: string) => updatePurchaseSupplier(id, formToPayload(editForm)),
    onSuccess: () => {
      setEditTarget(null);
      setEditError(null);
      invalidate();
      toast.success(t('purchases.updated_ok'));
    },
    onError: (e) => setEditError(errorCodeOf(e)),
  });

  const activeMut = useMutation({
    mutationFn: (v: { id: string; active: boolean }) =>
      updatePurchaseSupplier(v.id, { is_active: v.active }),
    onSuccess: invalidate,
    onError: (e) => toast.error(errorText(errorCodeOf(e))),
  });

  const openEdit = (s: SupplierDetail) => {
    setEditTarget(s);
    setEditForm(detailToForm(s));
    setEditError(null);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <Input
            className="max-w-xs"
            placeholder={t('purchases.search')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <label className="flex items-center gap-2 text-sm text-text-secondary">
            <input
              type="checkbox"
              checked={activeOnly}
              onChange={(e) => setActiveOnly(e.target.checked)}
            />
            {t('purchases.active_only')}
          </label>
        </div>
        {canManageSup && (
          <Button onClick={() => setShowForm((v) => !v)}>
            {showForm ? t('purchases.cancel') : t('purchases.add')}
          </Button>
        )}
      </div>

      {showForm && (
        <Card>
          <CardContent className="pt-6">
            <form
              className="grid grid-cols-1 gap-4 sm:grid-cols-2"
              onSubmit={(e) => {
                e.preventDefault();
                createMut.mutate();
              }}
            >
              <Field label={t('purchases.name')}>
                <Input
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  required
                />
              </Field>
              <Field label={t('purchases.contact_name')}>
                <Input
                  value={form.contact_name}
                  onChange={(e) => setForm({ ...form, contact_name: e.target.value })}
                />
              </Field>
              <Field label={t('purchases.phone')}>
                <Input
                  className="numeric"
                  value={form.phone}
                  onChange={(e) => setForm({ ...form, phone: e.target.value })}
                />
              </Field>
              <Field label={t('purchases.email')}>
                <Input
                  type="email"
                  value={form.email}
                  onChange={(e) => setForm({ ...form, email: e.target.value })}
                />
              </Field>
              <Field label={t('purchases.tax_no')}>
                <Input
                  value={form.tax_registration_no}
                  onChange={(e) => setForm({ ...form, tax_registration_no: e.target.value })}
                />
              </Field>
              <Field label={t('purchases.payment_terms')}>
                <Input
                  value={form.payment_terms}
                  onChange={(e) => setForm({ ...form, payment_terms: e.target.value })}
                />
              </Field>
              <Field label={t('purchases.address')}>
                <Input
                  value={form.address}
                  onChange={(e) => setForm({ ...form, address: e.target.value })}
                />
              </Field>
              <Field label={t('purchases.notes')}>
                <Input
                  value={form.notes}
                  onChange={(e) => setForm({ ...form, notes: e.target.value })}
                />
              </Field>

              <div className="flex flex-col items-start gap-1 sm:col-span-2">
                <div className="flex items-center gap-3">
                  <Button type="submit" disabled={form.name.trim() === '' || createMut.isPending}>
                    {createMut.isPending ? t('purchases.creating') : t('purchases.create')}
                  </Button>
                  <Button type="button" variant="outline" onClick={() => setShowForm(false)}>
                    {t('purchases.cancel')}
                  </Button>
                  {form.name.trim() === '' && (
                    <span className="text-xs text-warning">{t('suppliers.need_name')}</span>
                  )}
                </div>
                {formError && (
                  <p role="alert" className="text-sm text-danger">
                    {errorText(formError)}
                  </p>
                )}
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="pt-6">
          {suppliersQuery.isError ? (
            <p className="py-6 text-center text-sm text-danger">
              {formatApiErrorMessage(suppliersQuery.error)}
            </p>
          ) : suppliersQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : (
            <SupplierTable
              rows={suppliersQuery.data ?? []}
              canManage={canManageSup}
              onEdit={openEdit}
              onToggle={(s) => activeMut.mutate({ id: s.id, active: !s.is_active })}
            />
          )}
        </CardContent>
      </Card>

      <Modal
        open={editTarget !== null}
        onClose={() => setEditTarget(null)}
        title={t('purchases.edit_title')}
        className="max-w-2xl"
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (editTarget) editMut.mutate(editTarget.id);
          }}
        >
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label={t('purchases.name')}>
              <Input
                value={editForm.name}
                onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                required
              />
            </Field>
            <Field label={t('purchases.contact_name')}>
              <Input
                value={editForm.contact_name}
                onChange={(e) => setEditForm({ ...editForm, contact_name: e.target.value })}
              />
            </Field>
            <Field label={t('purchases.phone')}>
              <Input
                className="numeric"
                value={editForm.phone}
                onChange={(e) => setEditForm({ ...editForm, phone: e.target.value })}
              />
            </Field>
            <Field label={t('purchases.email')}>
              <Input
                type="email"
                value={editForm.email}
                onChange={(e) => setEditForm({ ...editForm, email: e.target.value })}
              />
            </Field>
            <Field label={t('purchases.tax_no')}>
              <Input
                value={editForm.tax_registration_no}
                onChange={(e) => setEditForm({ ...editForm, tax_registration_no: e.target.value })}
              />
            </Field>
            <Field label={t('purchases.payment_terms')}>
              <Input
                value={editForm.payment_terms}
                onChange={(e) => setEditForm({ ...editForm, payment_terms: e.target.value })}
              />
            </Field>
            <Field label={t('purchases.address')}>
              <Input
                value={editForm.address}
                onChange={(e) => setEditForm({ ...editForm, address: e.target.value })}
              />
            </Field>
            <Field label={t('purchases.notes')}>
              <Input
                value={editForm.notes}
                onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })}
              />
            </Field>
          </div>
          {editError && (
            <p role="alert" className="text-sm text-danger">
              {errorText(editError)}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setEditTarget(null)}>
              {t('purchases.cancel')}
            </Button>
            <Button type="submit" disabled={editMut.isPending}>
              {editMut.isPending ? t('purchases.saving') : t('purchases.save')}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

function SupplierTable({
  rows,
  canManage,
  onEdit,
  onToggle,
}: {
  rows: SupplierDetail[];
  canManage: boolean;
  onEdit: (s: SupplierDetail) => void;
  onToggle: (s: SupplierDetail) => void;
}) {
  if (rows.length === 0) {
    return (
      <div className="py-8 text-center">
        <p className="text-sm font-medium text-text-secondary">{t('purchases.empty')}</p>
        <p className="mt-1 text-sm text-muted-text">
          {canManage ? t('suppliers.empty_hint') : t('suppliers.empty_hint_view')}
        </p>
      </div>
    );
  }
  return (
    <table className="w-full text-start text-sm">
      <thead>
        <tr className="border-b border-border text-start text-xs text-muted-text">
          <th className="p-2 text-start">{t('purchases.name')}</th>
          <th className="p-2 text-start">{t('purchases.contact_name')}</th>
          <th className="p-2 text-start">{t('purchases.phone')}</th>
          <th className="p-2 text-start">{t('purchases.tax_no')}</th>
          <th className="p-2 text-start">{t('purchases.payment_terms')}</th>
          <th className="p-2 text-start">{t('purchases.status')}</th>
          <th className="p-2 text-start">{t('purchases.actions')}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((s) => (
          <tr key={s.id} className="border-b border-border/60">
            <td className="p-2 font-medium text-text">{s.name}</td>
            <td className="p-2 text-text-secondary">{s.contact_name ?? '—'}</td>
            <td className="numeric p-2 text-text-secondary">{s.phone ?? '—'}</td>
            <td className="numeric p-2 text-text-secondary">{s.tax_registration_no ?? '—'}</td>
            <td className="p-2 text-text-secondary">{s.payment_terms ?? '—'}</td>
            <td className="p-2">
              <Badge tone={s.is_active ? 'success' : 'neutral'}>
                {s.is_active ? t('purchases.active') : t('purchases.inactive')}
              </Badge>
            </td>
            <td className="flex flex-wrap gap-2 p-2">
              {canManage && (
                <>
                  <Button size="sm" variant="ghost" onClick={() => onEdit(s)}>
                    {t('purchases.edit')}
                  </Button>
                  <Button
                    size="sm"
                    variant={s.is_active ? 'outline' : 'primary'}
                    onClick={() => onToggle(s)}
                  >
                    {s.is_active ? t('purchases.deactivate') : t('purchases.activate')}
                  </Button>
                </>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label>{label}</Label>
      {children}
    </div>
  );
}

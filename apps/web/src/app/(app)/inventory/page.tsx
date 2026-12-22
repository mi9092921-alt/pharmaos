'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  ConfirmDialog,
  DataTable,
  Input,
  Label,
  Modal,
  PageHeader,
  Select,
  Spinner,
  Tabs,
} from '@pharmaos/ui';

import { FINANCIAL_PERMISSION } from '@pharmaos/shared';

import { DateInput } from '@/components/date-input';
import { useDebouncedValue } from '@/lib/use-debounced-value';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';

import {
  adjustBatch,
  type Batch,
  type BatchStatus,
  checkDrift,
  createSupplier,
  getBatchReport,
  getExpiryAlerts,
  getMedication,
  type Gs1Parse,
  type InventoryRow,
  listBatches,
  listInventory,
  listInventoryBranches,
  listSuppliers,
  type MedOption,
  type PackagingLevel,
  createShortage,
  parseGs1,
  rebuildCache,
  receiveStock,
  runExpirySweep,
  searchMedications,
  setBatchStatus,
  updateBatchPurchasePrice,
  updateStockSettings,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { currencySymbol, formatMoney, getLocale } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

const onErr = (e: unknown) => toast.error(formatApiErrorMessage(e));

const STATUS_TONE: Record<string, 'success' | 'warning' | 'danger' | 'neutral'> = {
  active: 'success',
  quarantined: 'warning',
  recalled: 'danger',
  expired: 'danger',
  depleted: 'neutral',
};
const statusLabel = (s: string) => t(`inventory.status_${s}`);

export default function InventoryPage() {
  const canReceive = useAuth((s) => s.hasPermission('inventory.purchase'));
  const canAdjust = useAuth((s) => s.hasPermission('inventory.adjust'));
  const canEdit = useAuth((s) => s.hasPermission('inventory.edit'));
  // Decision D53: cost, purchase price and margin are financial data on every
  // channel. The shared probe is the same rule the API applies — a role without
  // it never sees a cost column or a price control it could not use.
  const canSeeCost = useAuth((s) => s.hasPermission(FINANCIAL_PERMISSION));
  const [tab, setTab] = useState<'stock' | 'expiry' | 'report'>('stock');
  const [branchId, setBranchId] = useState('');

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
    return <p className="py-10 text-center text-muted-text">{t('inventory.no_branch')}</p>;
  }

  const currencyCode = branches.find((b) => b.id === branchId)?.currency_code ?? 'EGP';

  return (
    <div className="mx-auto max-w-[1600px] space-y-6">
      <PageHeader
        title={t('inventory.title')}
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

      <div className="flex gap-1 border-b border-border">
        <Tabs
          value={tab}
          onChange={setTab}
          items={[
            { value: 'stock', label: t('inventory.tab_stock') },
            { value: 'expiry', label: t('inventory.tab_expiry') },
            { value: 'report', label: t('inventory.tab_report') },
          ]}
        />
      </div>

      {tab === 'stock' && (
        <StockTab
          branchId={branchId}
          currencyCode={currencyCode}
          canReceive={canReceive && canSeeCost}
          canAdjust={canAdjust}
          canEdit={canEdit}
          canSeeCost={canSeeCost}
        />
      )}
      {tab === 'expiry' && (
        <ExpiryAlertsTab branchId={branchId} canAdjust={canAdjust} canSeeCost={canSeeCost} />
      )}
      {tab === 'report' && <BatchReportTab branchId={branchId} canSeeCost={canSeeCost} />}
    </div>
  );
}

function StockTab({
  branchId,
  currencyCode,
  canReceive,
  canAdjust,
  canEdit,
  canSeeCost,
}: {
  branchId: string;
  currencyCode: string;
  canReceive: boolean;
  canAdjust: boolean;
  canEdit: boolean;
  canSeeCost: boolean;
}) {
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [lowStock, setLowStock] = useState(false);
  const [shelf, setShelf] = useState('');
  const [shelfQuery, setShelfQuery] = useState('');
  const [zone, setZone] = useState('');
  const [zoneQuery, setZoneQuery] = useState('');
  const [sort, setSort] = useState<'stock' | 'location'>('stock');
  const [showReceive, setShowReceive] = useState(false);
  const [batchesFor, setBatchesFor] = useState<{ id: string; name: string } | null>(null);
  const [settingsFor, setSettingsFor] = useState<InventoryRow | null>(null);

  const invQuery = useQuery({
    queryKey: ['inventory', branchId, query, lowStock, shelfQuery, zoneQuery, sort],
    queryFn: () =>
      listInventory(branchId, {
        search: query,
        lowStock,
        shelf: shelfQuery || undefined,
        zone: zoneQuery || undefined,
        sort,
      }),
    enabled: !!branchId,
  });
  const driftQuery = useQuery({
    queryKey: ['drift', branchId],
    queryFn: () => checkDrift(branchId),
    enabled: !!branchId,
  });

  const rows = invQuery.data ?? [];

  return (
    <div className="space-y-6">
      <div className="flex justify-end gap-2">
        <Link href="/catalog">
          <Button variant="outline">{t('catalog.add')}</Button>
        </Link>
        {canReceive && (
          <Button onClick={() => setShowReceive(true)}>{t('inventory.receive')}</Button>
        )}
      </div>

      <IntegrityBar branchId={branchId} canAdjust={canAdjust} report={driftQuery.data} />

      <form
        className="flex flex-wrap items-center gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          setQuery(search.trim());
          setShelfQuery(shelf.trim().toUpperCase());
          setZoneQuery(zone.trim().toUpperCase());
        }}
      >
        <Input
          className="max-w-sm"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t('inventory.search')}
        />
        <Input
          className="max-w-28 tabular-nums"
          value={shelf}
          onChange={(e) => setShelf(e.target.value.toUpperCase())}
          placeholder={t('inventory.shelf_filter')}
          maxLength={10}
        />
        <Input
          className="max-w-20 tabular-nums"
          value={zone}
          onChange={(e) => setZone(e.target.value.toUpperCase().slice(0, 1))}
          placeholder={t('inventory.zone_filter')}
          maxLength={1}
        />
        <label className="flex cursor-pointer items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            checked={lowStock}
            onChange={(e) => setLowStock(e.target.checked)}
          />
          {t('inventory.low_stock_only')}
        </label>
        <label className="flex cursor-pointer items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            checked={sort === 'location'}
            onChange={(e) => setSort(e.target.checked ? 'location' : 'stock')}
          />
          {t('inventory.sort_location')}
        </label>
      </form>

      <Card>
        <CardContent className="pt-6">
          {invQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : rows.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-text">{t('inventory.empty')}</p>
          ) : (
            <DataTable
              dense
              rows={rows}
              getRowKey={(row) => row.medication_id}
              empty={t('inventory.empty')}
              columns={[
                {
                  key: 'medication',
                  header: t('inventory.medication'),
                  cell: (row) => (
                    <span className="font-medium text-text">
                      {row.trade_name_ar ?? row.trade_name}
                      {row.low_stock && (
                        <Badge tone="warning" className="ms-2">
                          {t('inventory.low')}
                        </Badge>
                      )}
                    </span>
                  ),
                },
                {
                  key: 'on_hand',
                  header: t('inventory.on_hand'),
                  className: 'tabular-nums',
                  cell: (row) => fmt(row.cached_quantity),
                },
                {
                  key: 'reorder_point',
                  header: t('inventory.reorder_point'),
                  className: 'tabular-nums text-muted-text',
                  cell: (row) => (row.reorder_point ? fmt(row.reorder_point) : '—'),
                },
                {
                  key: 'shelf',
                  header: t('inventory.shelf'),
                  cell: (row) =>
                    row.shelf_location ? (
                      <Badge tone="neutral" className="tabular-nums">
                        {row.shelf_location}
                      </Badge>
                    ) : (
                      <span className="text-xs text-muted-text">{t('inventory.no_location')}</span>
                    ),
                },
                ...(canSeeCost
                  ? [
                      {
                        key: 'price',
                        header: t('inventory.price'),
                        className: 'tabular-nums',
                        cell: (row: InventoryRow) =>
                          row.selling_price !== null
                            ? formatMoney(row.selling_price, currencyCode)
                            : '—',
                      },
                    ]
                  : []),
                {
                  key: 'actions',
                  header: '',
                  className: 'min-w-64',
                  cell: (row) => (
                    <div className="flex flex-wrap justify-end gap-1">
                      {canEdit && (
                        <Button size="sm" variant="outline" onClick={() => setSettingsFor(row)}>
                          {t('inventory.stock_settings')}
                        </Button>
                      )}
                      {canEdit && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={async () => {
                            try {
                              await createShortage({
                                branchId,
                                kind: 'pharmacy',
                                source: 'manual',
                                medicationId: row.medication_id,
                              });
                              toast.success(t('shortages.added'));
                            } catch (e) {
                              onErr(e);
                            }
                          }}
                        >
                          {t('shortages.add_to_list')}
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          setBatchesFor({
                            id: row.medication_id,
                            name: row.trade_name_ar ?? row.trade_name,
                          })
                        }
                      >
                        {t('inventory.view_batches')}
                      </Button>
                    </div>
                  ),
                },
              ]}
            />
          )}
        </CardContent>
      </Card>

      {showReceive && (
        <ReceiveModal branchId={branchId} canEdit={canEdit} onClose={() => setShowReceive(false)} />
      )}
      {batchesFor && (
        <BatchesModal
          branchId={branchId}
          currencyCode={currencyCode}
          medicationId={batchesFor.id}
          medName={batchesFor.name}
          canAdjust={canAdjust}
          canEditPrice={canReceive && canSeeCost}
          canSeeCost={canSeeCost}
          onClose={() => setBatchesFor(null)}
        />
      )}
      {settingsFor && (
        <StockSettingsModal
          branchId={branchId}
          row={settingsFor}
          onClose={() => setSettingsFor(null)}
        />
      )}
    </div>
  );
}

// tidy up trailing zeros on the wire values (they arrive as e.g. "120.000")
function fmt(n: string): string {
  const num = Number(n);
  return Number.isFinite(num) ? String(num) : n;
}

// Keep up to 4 decimals for unit purchase_price while showing at least 2.
function formatUnitCost(amount: string, code: string): string {
  const symbol = currencySymbol(code);
  const num = Number(amount);
  if (!Number.isFinite(num)) return `${amount} ${symbol}`.trim();
  const formatted = new Intl.NumberFormat(`${getLocale()}-u-nu-latn`, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  }).format(num);
  return `${formatted} ${symbol}`;
}

// Smallest-unit equivalent of one unit of the selected packaging level.
function packagingFactor(levels: PackagingLevel[], unitId: string): number {
  const selectedLevel = levels.find((p) => p.id === unitId);
  if (!selectedLevel) return 1;
  return levels
    .filter((p) => p.level > selectedLevel.level)
    .reduce((acc, p) => acc * Number(p.qty_in_parent ?? 1), 1);
}

// ------------------------------ integrity bar ------------------------------

function IntegrityBar({
  branchId,
  canAdjust,
  report,
}: {
  branchId: string;
  canAdjust: boolean;
  report?: { ok: boolean };
}) {
  const qc = useQueryClient();
  const rebuild = useMutation({
    mutationFn: () => rebuildCache(branchId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['drift', branchId] });
      qc.invalidateQueries({ queryKey: ['inventory', branchId] });
      toast.success(t('inventory.rebuilt_ok'));
    },
    onError: onErr,
  });
  if (!report) return null;
  return (
    <div className="flex items-center gap-3 text-sm">
      <span className="text-muted-text">{t('inventory.integrity')}:</span>
      {report.ok ? (
        <Badge tone="success">{t('inventory.drift_ok')}</Badge>
      ) : (
        <>
          <Badge tone="danger">{t('inventory.drift_found')}</Badge>
          {canAdjust && (
            <Button size="sm" variant="outline" onClick={() => rebuild.mutate()}>
              {t('inventory.rebuild')}
            </Button>
          )}
        </>
      )}
    </div>
  );
}

// ------------------------------ batches modal ------------------------------

function BatchesModal({
  branchId,
  currencyCode,
  medicationId,
  medName,
  canAdjust,
  canEditPrice,
  canSeeCost,
  onClose,
}: {
  branchId: string;
  currencyCode: string;
  medicationId: string;
  medName: string;
  canAdjust: boolean;
  canEditPrice: boolean;
  canSeeCost: boolean;
  onClose: () => void;
}) {
  const batchesQuery = useQuery({
    queryKey: ['batches', branchId, medicationId],
    queryFn: () => listBatches(branchId, { medicationId }),
  });
  const medQuery = useQuery({
    queryKey: ['medication', medicationId],
    queryFn: () => getMedication(medicationId),
  });
  const [action, setAction] = useState<{
    batch: Batch;
    kind: 'adjust' | 'quarantine' | 'release' | 'price';
  } | null>(null);

  const batches = batchesQuery.data ?? [];
  const levels = medQuery.data?.packaging ?? [];
  const hasActions = canAdjust || canEditPrice;
  return (
    <Modal
      open
      onClose={onClose}
      title={`${t('inventory.batches')} — ${medName}`}
      className="max-h-[85vh] max-w-4xl overflow-y-auto"
    >
      {batchesQuery.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : batches.length === 0 ? (
        <p className="py-6 text-center text-sm text-muted-text">—</p>
      ) : (
        <table className="data-grid-spreadsheet w-full text-sm">
          <thead>
            <tr className="border-b border-border text-xs text-muted-text">
              <th className="p-2 text-start">{t('inventory.batch_number')}</th>
              <th className="p-2 text-start">{t('inventory.expiry')}</th>
              <th className="p-2 text-start">{t('inventory.quantity')}</th>
              {canSeeCost && <th className="p-2 text-start">{t('inventory.purchase_price')}</th>}
              <th className="p-2 text-start">{t('inventory.status')}</th>
              {hasActions && <th className="p-2 text-start"></th>}
            </tr>
          </thead>
          <tbody>
            {batches.map((b) => (
              <tr key={b.id} className="border-b border-border/60">
                <td className="p-2 font-mono text-text">{b.batch_number}</td>
                <td className="p-2 tabular-nums text-text-secondary">{b.expiry_date}</td>
                <td className="p-2 tabular-nums text-text">{fmt(b.quantity)}</td>
                {canSeeCost && (
                  <td className="p-2 tabular-nums text-text">
                    {formatUnitCost(b.purchase_price, currencyCode)}
                  </td>
                )}
                <td className="p-2">
                  <Badge tone={STATUS_TONE[b.status] ?? 'neutral'}>{statusLabel(b.status)}</Badge>
                </td>
                {hasActions && (
                  <td className="flex flex-wrap gap-2 p-2">
                    {canEditPrice && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setAction({ batch: b, kind: 'price' })}
                      >
                        {t('inventory.edit_purchase_price')}
                      </Button>
                    )}
                    {canAdjust && (
                      <>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setAction({ batch: b, kind: 'adjust' })}
                        >
                          {t('inventory.adjust')}
                        </Button>
                        {b.status === 'active' ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setAction({ batch: b, kind: 'quarantine' })}
                          >
                            {t('inventory.quarantine')}
                          </Button>
                        ) : b.status === 'quarantined' ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setAction({ batch: b, kind: 'release' })}
                          >
                            {t('inventory.release')}
                          </Button>
                        ) : null}
                      </>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {action && (
        <BatchActionModal
          branchId={branchId}
          batch={action.batch}
          kind={action.kind}
          levels={levels}
          onClose={() => setAction(null)}
        />
      )}
    </Modal>
  );
}

function BatchActionModal({
  branchId,
  batch,
  kind,
  levels,
  onClose,
}: {
  branchId: string;
  batch: Batch;
  kind: 'adjust' | 'quarantine' | 'release' | 'price';
  levels: PackagingLevel[];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [delta, setDelta] = useState('');
  const [reason, setReason] = useState('');
  const [unitId, setUnitId] = useState(() =>
    levels.length ? (levels[levels.length - 1]?.id ?? '') : '',
  );
  const [newPrice, setNewPrice] = useState(() => fmt(batch.purchase_price));

  useEffect(() => {
    if (kind !== 'price') return;
    const factor = packagingFactor(levels, unitId);
    setNewPrice(String(Number((Number(batch.purchase_price) * factor).toFixed(4))));
  }, [kind, unitId, levels, batch.purchase_price]);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['batches', branchId] });
    qc.invalidateQueries({ queryKey: ['inventory', branchId] });
    qc.invalidateQueries({ queryKey: ['batch-report', branchId] });
    qc.invalidateQueries({ queryKey: ['expiry-alerts', branchId] });
    qc.invalidateQueries({ queryKey: ['drift', branchId] });
  };

  const mut = useMutation({
    mutationFn: () => {
      if (kind === 'adjust') return adjustBatch(batch.id, delta, reason);
      if (kind === 'price') {
        return updateBatchPurchasePrice(batch.id, {
          purchase_price: newPrice.trim(),
          packaging_id: unitId || null,
          reason: reason.trim(),
        });
      }
      if (kind === 'quarantine') return setBatchStatus(batch.id, 'quarantined', reason);
      return setBatchStatus(batch.id, 'active', reason);
    },
    onSuccess: () => {
      invalidate();
      toast.success(
        t(
          kind === 'adjust'
            ? 'inventory.adjusted_ok'
            : kind === 'price'
              ? 'inventory.purchase_price_updated'
              : 'inventory.status_changed',
        ),
      );
      onClose();
    },
    onError: onErr,
  });

  const title =
    kind === 'adjust'
      ? t('inventory.adjust_title')
      : kind === 'price'
        ? t('inventory.edit_purchase_price')
        : kind === 'quarantine'
          ? t('inventory.quarantine')
          : t('inventory.release');

  const selectedLevel = levels.find((p) => p.id === unitId);

  return (
    <Modal open onClose={onClose} title={`${title} — ${batch.batch_number}`}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (kind === 'adjust' && (!delta || !reason.trim())) return;
          if (
            kind === 'price' &&
            (newPrice.trim() === '' ||
              !Number.isFinite(Number(newPrice)) ||
              Number(newPrice) < 0 ||
              !reason.trim())
          )
            return;
          mut.mutate();
        }}
      >
        {kind === 'adjust' && (
          <>
            <div className="space-y-1.5">
              <Label>{t('inventory.adjust_delta')}</Label>
              <Input
                inputMode="decimal"
                value={delta}
                onChange={(e) => setDelta(e.target.value)}
                placeholder="-5"
                autoFocus
                required
              />
            </div>
            <div className="space-y-1.5">
              <Label>{t('inventory.reason')}</Label>
              <Input value={reason} onChange={(e) => setReason(e.target.value)} required />
              <p className="text-xs text-muted-text">{t('inventory.reason_required')}</p>
            </div>
          </>
        )}
        {kind === 'price' && (
          <>
            {levels.length > 0 && (
              <div className="space-y-1.5">
                <Label>{t('inventory.receive_unit')}</Label>
                <Select value={unitId} onChange={(e) => setUnitId(e.target.value)}>
                  {levels.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name_ar}
                    </option>
                  ))}
                </Select>
              </div>
            )}
            <div className="space-y-1.5">
              <Label>
                {t('inventory.purchase_price')}
                {selectedLevel ? ` (${selectedLevel.name_ar})` : ''}
              </Label>
              <Input
                inputMode="decimal"
                value={newPrice}
                onChange={(e) => setNewPrice(e.target.value)}
                autoFocus
                required
              />
            </div>
            <div className="space-y-1.5">
              <Label>{t('inventory.reason')}</Label>
              <Input value={reason} onChange={(e) => setReason(e.target.value)} required />
              <p className="text-xs text-muted-text">{t('inventory.price_reason_hint')}</p>
            </div>
          </>
        )}
        {(kind === 'quarantine' || kind === 'release') && (
          <div className="space-y-1.5">
            <Label>{t('inventory.reason')}</Label>
            <Input value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button
            type="submit"
            variant={kind === 'quarantine' ? 'danger' : 'primary'}
            disabled={mut.isPending}
          >
            {title}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ------------------------------ stock settings modal ------------------------------

function StockSettingsModal({
  branchId,
  row,
  onClose,
}: {
  branchId: string;
  row: InventoryRow;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [reorder, setReorder] = useState(row.reorder_point ?? '');
  const [min, setMin] = useState(row.min_stock_level ?? '');
  const [max, setMax] = useState(row.max_stock_level ?? '');
  const [shelf, setShelf] = useState(row.shelf_location ?? '');

  const mut = useMutation({
    mutationFn: () =>
      updateStockSettings({
        branch_id: branchId,
        medication_id: row.medication_id,
        reorder_point: reorder.trim() === '' ? null : reorder.trim(),
        min_stock_level: min.trim() === '' ? null : min.trim(),
        max_stock_level: max.trim() === '' ? null : max.trim(),
        // shelf_location is the ONLY field with explicit-clear semantics
        // server-side (the _UNSET sentinel) — send it only when actually
        // touched, so a routine save can never wipe an untouched slot.
        ...(shelf.trim() !== (row.shelf_location ?? '')
          ? { shelf_location: shelf.trim() === '' ? null : shelf.trim() }
          : {}),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inventory', branchId] });
      toast.success(t('inventory.settings_saved_ok'));
      onClose();
    },
    onError: onErr,
  });

  return (
    <Modal
      open
      onClose={onClose}
      title={`${t('inventory.stock_settings')} — ${row.trade_name_ar ?? row.trade_name}`}
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label>{t('inventory.reorder_point')}</Label>
            <Input
              inputMode="decimal"
              value={reorder}
              onChange={(e) => setReorder(e.target.value)}
              placeholder="10"
            />
          </div>
          <div className="space-y-1.5">
            <Label>{t('inventory.min_stock')}</Label>
            <Input
              inputMode="decimal"
              value={min}
              onChange={(e) => setMin(e.target.value)}
              placeholder="5"
            />
          </div>
          <div className="space-y-1.5">
            <Label>{t('inventory.max_stock')}</Label>
            <Input
              inputMode="decimal"
              value={max}
              onChange={(e) => setMax(e.target.value)}
              placeholder="100"
            />
          </div>
          <div className="space-y-1.5">
            <Label>{t('inventory.shelf')}</Label>
            <Input value={shelf} onChange={(e) => setShelf(e.target.value)} placeholder="A-3" />
          </div>
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button type="submit" disabled={mut.isPending}>
            {t('inventory.save')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ------------------------------ receive modal ------------------------------

function ReceiveModal({
  branchId,
  canEdit,
  onClose,
}: {
  branchId: string;
  canEdit: boolean;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [scan, setScan] = useState('');
  const [med, setMed] = useState<MedOption | null>(null);
  const [term, setTerm] = useState('');
  const [batchNumber, setBatchNumber] = useState('');
  const [expiry, setExpiry] = useState('');
  const [quantity, setQuantity] = useState('');
  const [price, setPrice] = useState('');
  const [sellingPrice, setSellingPrice] = useState('');
  // Packaging level the quantity/price are expressed in; defaults to the
  // DEEPEST level (= the historical smallest-unit entry). The server converts
  // to the smallest unit for the batch ledger.
  const [unitId, setUnitId] = useState('');
  const [supplierId, setSupplierId] = useState('');
  // Shelf slot for first receipt: set only when the slot is NULL (never clears).
  const [recvShelf, setRecvShelf] = useState('');
  // P2-M3 (C2): captured 2D pack serials + their GTIN (EDA track & trace).
  const [serials, setSerials] = useState<string[]>([]);
  const [gtin, setGtin] = useState<string | null>(null);
  const [newSupplier, setNewSupplier] = useState('');
  const [addingSupplier, setAddingSupplier] = useState(false);

  // Keyboard chain: a receive is reachable without a mouse: scan → batch →
  // expiry → qty → price → submit. Refs give each step a focus target; every
  // field stays an ordinary input for mouse users.
  const scanRef = useRef<HTMLInputElement>(null);
  const medTermRef = useRef<HTMLInputElement>(null);
  const batchRef = useRef<HTMLInputElement>(null);
  const expiryBoxRef = useRef<HTMLDivElement>(null);
  const qtyRef = useRef<HTMLInputElement>(null);
  const priceRef = useRef<HTMLInputElement>(null);
  const [medIdx, setMedIdx] = useState(0);
  const focusExpiry = () => expiryBoxRef.current?.querySelector('input')?.focus();

  useEffect(() => {
    scanRef.current?.focus();
  }, []);

  // The picker used to fire one request per keystroke; 250 ms keeps typing
  // smooth on a shop connection without a felt delay.
  const debouncedTerm = useDebouncedValue(term, 250);

  const suppliersQuery = useQuery({ queryKey: ['suppliers'], queryFn: listSuppliers });
  const searchQuery = useQuery({
    queryKey: ['med-search', debouncedTerm],
    queryFn: () => searchMedications(debouncedTerm),
    enabled: debouncedTerm.trim().length >= 2,
  });
  const levelsQuery = useQuery({
    queryKey: ['medication', med?.id],
    queryFn: () => getMedication(med!.id),
    enabled: !!med,
  });
  const levels = levelsQuery.data?.packaging ?? [];
  const selectedLevel = levels.find((p) => p.id === unitId);
  const factor = packagingFactor(levels, unitId);
  const deepestName = levels.length
    ? ([...levels].sort((a, b) => b.level - a.level)[0]?.name_ar ?? '')
    : '';

  // Re-pick the unit whenever the medication changes (deepest by default).
  useEffect(() => {
    const nextLevels = levelsQuery.data?.packaging ?? [];
    setUnitId(nextLevels.length ? (nextLevels[nextLevels.length - 1]?.id ?? '') : '');
  }, [med?.id, levelsQuery.data]);

  // Sync the selling-price field to the selected packaging level's current price.
  useEffect(() => {
    if (!med) {
      setSellingPrice('');
      return;
    }
    const lvl = (levelsQuery.data?.packaging ?? []).find((p) => p.id === unitId);
    setSellingPrice(lvl ? lvl.selling_price : '');
  }, [med, unitId, levelsQuery.data]);

  // A scan resolving to a DIFFERENT medication than the manually picked one
  // asks before replacing (data safety: a wrong-med receive is far worse than
  // a lost scan). Same-med / no-pick cases apply fields directly.
  const [pendingReplace, setPendingReplace] = useState<Gs1Parse | null>(null);

  const applyParsed = (data: Gs1Parse) => {
    if (data.expiry_date) setExpiry(data.expiry_date);
    if (data.batch_number) setBatchNumber(data.batch_number);
    if (data.gtin) setGtin(data.gtin);
    // Each scanned 2D pack adds its serial (deduped) for track & trace.
    if (data.serial_number) {
      const s = data.serial_number;
      setSerials((prev) => (prev.includes(s) ? prev : [...prev, s]));
    }
    if (data.medication) {
      setMed({
        id: data.medication.id,
        trade_name: data.medication.trade_name,
        trade_name_ar: data.medication.trade_name_ar,
      });
    }
  };

  const parseMut = useMutation({
    mutationFn: () => parseGs1(scan.trim()),
    onSuccess: (data) => {
      if (data.medication && med && data.medication.id !== med.id) {
        setPendingReplace(data); // ask before clobbering a manual pick
      } else {
        applyParsed(data);
        if (!data.medication) toast.info(t('inventory.scan_unknown'));
      }
      setScan(''); // ready for the next pack scan
      // Jump past whatever the label already supplied: a 2D pack that carries
      // batch and expiry lands the cursor straight on quantity.
      const hasBatch = !!(data.batch_number ?? batchNumber.trim());
      const hasExpiry = !!(data.expiry_date ?? expiry);
      if (!hasBatch) batchRef.current?.focus();
      else if (!hasExpiry) focusExpiry();
      else qtyRef.current?.focus();
    },
    onError: onErr,
  });

  const addSupplierMut = useMutation({
    mutationFn: () => createSupplier(newSupplier.trim()),
    onSuccess: (s) => {
      setAddingSupplier(false);
      setNewSupplier('');
      setSupplierId(s.id);
      qc.invalidateQueries({ queryKey: ['suppliers'] });
      toast.success(t('inventory.supplier_added'));
    },
    onError: onErr,
  });

  const receiveMut = useMutation({
    mutationFn: () => {
      const trimmedSelling = sellingPrice.trim();
      // The server prices exactly the SELECTED level and rejects a selling price sent
      // without one, so it is only ever sent together with a chosen level.
      const shouldUpdateSelling =
        canEdit &&
        !!selectedLevel &&
        trimmedSelling !== '' &&
        Number(trimmedSelling) !== Number(selectedLevel.selling_price);
      return receiveStock({
        branch_id: branchId,
        medication_id: med!.id,
        batch_number: batchNumber.trim(),
        expiry_date: expiry,
        quantity,
        purchase_price: price,
        ...(shouldUpdateSelling ? { selling_price: trimmedSelling } : {}),
        packaging_id: unitId || null,
        supplier_id: supplierId || null,
        shelf_location: recvShelf.trim() === '' ? null : recvShelf.trim().toUpperCase(),
        ...(gtin ? { gtin } : {}),
        ...(serials.length > 0 ? { serials } : {}),
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inventory', branchId] });
      qc.invalidateQueries({ queryKey: ['batches', branchId] });
      qc.invalidateQueries({ queryKey: ['drift', branchId] });
      if (med?.id) qc.invalidateQueries({ queryKey: ['medication', med.id] });
      qc.invalidateQueries({ queryKey: ['medications'] });
      toast.success(t('inventory.received_ok'));
      onClose();
    },
    onError: onErr,
  });

  const sellingValid =
    sellingPrice.trim() === '' ||
    (Number.isFinite(Number(sellingPrice)) && Number(sellingPrice) >= 0);
  const ready =
    med &&
    batchNumber.trim() &&
    expiry &&
    Number(quantity) > 0 &&
    price !== '' &&
    Number.isFinite(Number(price)) &&
    Number(price) >= 0 &&
    sellingValid;
  const suppliers = suppliersQuery.data ?? [];
  const results = searchQuery.data ?? [];

  return (
    <Modal
      open
      onClose={onClose}
      title={t('inventory.receive_title')}
      className="max-h-[85vh] max-w-2xl overflow-y-auto"
    >
      <form
        className="space-y-5"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) receiveMut.mutate();
        }}
      >
        {/* GS1 scan → prefill */}
        <div className="space-y-1.5 rounded-[var(--radius-md)] bg-primary-50/60 p-3">
          <Label className="text-xs">{t('inventory.scan_gs1')}</Label>
          <Input
            ref={scanRef}
            className="font-mono"
            value={scan}
            placeholder={t('inventory.scan_placeholder')}
            onChange={(e) => setScan(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                if (scan.trim()) parseMut.mutate();
              }
            }}
          />
          <p className="text-xs text-muted-text">{t('inventory.scan_hint')}</p>
          {serials.length > 0 && (
            <div className="space-y-1 pt-1">
              <p className="text-xs font-medium text-text-secondary">
                {t('inventory.captured_serials')}: {serials.length}
              </p>
              <div className="flex flex-wrap gap-1.5">
                {serials.map((s) => (
                  <span
                    key={s}
                    className="inline-flex items-center gap-1 rounded-full bg-surface-elevated px-2 py-0.5 font-mono text-xs text-text-secondary ring-1 ring-border"
                  >
                    {s}
                    <button
                      type="button"
                      className="text-text-subtle hover:text-danger"
                      aria-label={t('inventory.remove_serial')}
                      onClick={() => setSerials((prev) => prev.filter((x) => x !== s))}
                    >
                      ✕
                    </button>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Medication picker */}
        <div className="space-y-1.5">
          <Label>{t('inventory.medication')}</Label>
          {med ? (
            <div className="flex items-center justify-between rounded-[var(--radius-md)] border border-border px-3 py-2 text-sm">
              <span className="font-medium">{med.trade_name_ar ?? med.trade_name}</span>
              <button
                type="button"
                className="text-xs text-primary-600 hover:underline"
                onClick={() => setMed(null)}
              >
                {t('catalog.edit')}
              </button>
            </div>
          ) : (
            <>
              <Input
                ref={medTermRef}
                value={term}
                onChange={(e) => {
                  setTerm(e.target.value);
                  setMedIdx(0);
                }}
                placeholder={t('inventory.pick_medication')}
                onKeyDown={(e) => {
                  if (results.length === 0) return;
                  if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    setMedIdx((i) => Math.min(i + 1, results.length - 1));
                  } else if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    setMedIdx((i) => Math.max(i - 1, 0));
                  } else if (e.key === 'Enter') {
                    e.preventDefault();
                    const picked = results[medIdx];
                    if (picked) {
                      setMed(picked);
                      setTerm('');
                      batchRef.current?.focus();
                    }
                  } else if (e.key === 'Escape') {
                    setTerm('');
                  }
                }}
              />
              {results.length > 0 && (
                <div className="max-h-40 overflow-y-auto rounded-[var(--radius-md)] border border-border">
                  {results.map((m, i) => (
                    <button
                      key={m.id}
                      type="button"
                      // Tab skips the list: arrows and Enter drive it, so the
                      // keyboard reaches batch/expiry/qty instead of tabbing
                      // through every hit.
                      tabIndex={-1}
                      className={`block w-full px-3 py-2 text-start text-sm ${
                        i === medIdx ? 'bg-primary-50 text-primary-700' : 'hover:bg-primary-50'
                      }`}
                      onMouseEnter={() => setMedIdx(i)}
                      onClick={() => {
                        setMed(m);
                        setTerm('');
                        batchRef.current?.focus();
                      }}
                    >
                      {m.trade_name_ar ?? m.trade_name}
                    </button>
                  ))}
                </div>
              )}
              {term.trim().length >= 2 && results.length === 0 && !searchQuery.isLoading && (
                <div className="rounded-[var(--radius-md)] border border-dashed border-border p-3 text-center text-xs text-muted-text">
                  <p>{t('inventory.med_not_found')}</p>
                  <Link
                    href="/catalog"
                    className="mt-1.5 inline-block font-semibold text-primary-600 hover:underline"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    + {t('catalog.add')}
                  </Link>
                </div>
              )}
            </>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label>{t('inventory.batch_number')}</Label>
            <Input
              ref={batchRef}
              value={batchNumber}
              onChange={(e) => setBatchNumber(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  focusExpiry();
                }
              }}
              required
            />
          </div>
          <div className="space-y-1.5" ref={expiryBoxRef}>
            <Label>{t('inventory.expiry')}</Label>
            <DateInput
              value={expiry}
              onChange={(e) => setExpiry(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  qtyRef.current?.focus();
                }
              }}
              required
              aria-label={t('inventory.expiry')}
            />
          </div>
          <div className="space-y-1.5">
            <Label>{t('inventory.quantity')}</Label>
            <Input
              ref={qtyRef}
              inputMode="decimal"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  priceRef.current?.focus();
                }
              }}
              required
            />
            {levels.length > 0 && (
              <>
                <Select
                  value={unitId}
                  aria-label={t('inventory.receive_unit')}
                  onChange={(e) => setUnitId(e.target.value)}
                >
                  {levels.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name_ar}
                    </option>
                  ))}
                </Select>
                {Number(quantity) > 0 && factor > 1 && (
                  <p className="numeric text-xs text-muted-text">
                    = {String(Number((Number(quantity) * factor).toFixed(3)))} {deepestName}
                  </p>
                )}
              </>
            )}
          </div>
          <div className="space-y-1.5">
            <Label>
              {t('inventory.purchase_price')}
              {selectedLevel ? ` (${selectedLevel.name_ar})` : ''}
            </Label>
            <Input
              ref={priceRef}
              inputMode="decimal"
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              onKeyDown={(e) => {
                // Enter on the last required field commits: selling price,
                // shelf and supplier are optional, so a plain receive is
                // scan → qty → price → Enter with no mouse at all.
                if (e.key === 'Enter') {
                  e.preventDefault();
                  if (ready && !receiveMut.isPending) receiveMut.mutate();
                }
              }}
              required
            />
          </div>
          {canEdit && selectedLevel && (
            <div className="space-y-1.5">
              <Label>
                {t('inventory.selling_price')}
                {selectedLevel ? ` (${selectedLevel.name_ar})` : ''}
              </Label>
              <Input
                inputMode="decimal"
                value={sellingPrice}
                onChange={(e) => setSellingPrice(e.target.value)}
              />
              <p className="text-xs text-muted-text">{t('inventory.selling_price_hint')}</p>
            </div>
          )}
          <div className="space-y-1.5">
            <Label>{t('inventory.shelf')}</Label>
            <Input
              className="tabular-nums"
              value={recvShelf}
              onChange={(e) => setRecvShelf(e.target.value.toUpperCase())}
              placeholder={t('inventory.shelf_placeholder')}
              maxLength={10}
            />
            <p className="text-xs text-muted-text">{t('inventory.shelf_receive_hint')}</p>
          </div>
        </div>

        {/* Supplier (optional) */}
        <div className="space-y-1.5">
          <Label>{t('inventory.supplier')}</Label>
          {addingSupplier ? (
            <div className="flex items-end gap-2">
              <Input
                value={newSupplier}
                onChange={(e) => setNewSupplier(e.target.value)}
                placeholder={t('inventory.supplier_name')}
                autoFocus
              />
              <Button
                type="button"
                size="sm"
                onClick={() => newSupplier.trim() && addSupplierMut.mutate()}
                disabled={addSupplierMut.isPending}
              >
                {t('users.create')}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setAddingSupplier(false)}
              >
                {t('users.cancel')}
              </Button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <Select
                className="flex-1"
                value={supplierId}
                onChange={(e) => setSupplierId(e.target.value)}
              >
                <option value="">{t('inventory.no_supplier')}</option>
                {suppliers.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setAddingSupplier(true)}
              >
                {t('inventory.add_supplier')}
              </Button>
            </div>
          )}
        </div>

        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button
            type="submit"
            disabled={!ready || !batchNumber.trim() || !expiry || receiveMut.isPending}
          >
            {t('inventory.receive')}
          </Button>
        </div>
      </form>

      <ConfirmDialog
        open={pendingReplace !== null}
        onClose={() => setPendingReplace(null)}
        onConfirm={() => {
          if (pendingReplace) applyParsed(pendingReplace);
          setPendingReplace(null);
        }}
        title={t('inventory.scan_replace_title')}
        message={t('inventory.scan_replace_body')
          .replace(
            '{new}',
            pendingReplace?.medication?.trade_name_ar ??
              pendingReplace?.medication?.trade_name ??
              '',
          )
          .replace('{current}', med?.trade_name_ar ?? med?.trade_name ?? '')}
        confirmLabel={t('inventory.scan_replace_confirm')}
        cancelLabel={t('users.cancel')}
      />
    </Modal>
  );
}

// ------------------------------ expiry alerts (P2-M4) ------------------------------

const SEV_TONE: Record<string, 'danger' | 'warning'> = {
  danger: 'danger',
  critical: 'danger',
  warning: 'warning',
};

const ALERT_BUCKETS = ['expired', 'within_30', 'within_60', 'within_90'] as const;

function ExpiryAlertsTab({
  branchId,
  canAdjust,
  canSeeCost,
}: {
  branchId: string;
  canAdjust: boolean;
  canSeeCost: boolean;
}) {
  const qc = useQueryClient();
  const alertsQuery = useQuery({
    queryKey: ['expiry-alerts', branchId],
    queryFn: () => getExpiryAlerts(branchId),
    enabled: !!branchId,
  });
  const [confirmSweep, setConfirmSweep] = useState(false);
  const sweep = useMutation({
    mutationFn: runExpirySweep,
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ['expiry-alerts', branchId] });
      qc.invalidateQueries({ queryKey: ['inventory', branchId] });
      qc.invalidateQueries({ queryKey: ['batches', branchId] });
      qc.invalidateQueries({ queryKey: ['batch-report', branchId] });
      qc.invalidateQueries({ queryKey: ['drift', branchId] });
      toast.success(`${t('inventory.swept_ok')} (${data.swept})`);
    },
    onError: onErr,
  });

  if (alertsQuery.isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Spinner />
      </div>
    );
  }
  const data = alertsQuery.data;
  if (!data) return null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-text">
          {t('inventory.expiry_as_of')}: <span className="tabular-nums">{data.as_of}</span>
        </p>
        {canAdjust && (
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setConfirmSweep(true)}
              disabled={sweep.isPending}
            >
              {t('inventory.run_sweep')}
            </Button>
            <ConfirmDialog
              open={confirmSweep}
              onClose={() => setConfirmSweep(false)}
              onConfirm={() => {
                sweep.mutate();
                setConfirmSweep(false);
              }}
              pending={sweep.isPending}
              title={t('inventory.run_sweep')}
              message={t('confirm.expiry_sweep.body')}
              confirmLabel={t('inventory.run_sweep')}
              cancelLabel={t('users.cancel')}
            />
          </>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {ALERT_BUCKETS.map((key) => {
          const bucket = data.buckets[key];
          return (
            <Card key={key}>
              <CardContent className="space-y-2 pt-5">
                <div className="text-xs text-muted-text">{t(`inventory.bucket_${key}`)}</div>
                <div className="text-2xl font-bold tabular-nums text-text">{bucket.count}</div>
                <Badge tone={SEV_TONE[bucket.severity] ?? 'neutral'}>
                  {t(`inventory.severity_${bucket.severity}`)}
                </Badge>
                {canSeeCost && (
                  <div className="text-xs text-muted-text">
                    {t('inventory.value')}:{' '}
                    <span className="tabular-nums">{bucket.total_value}</span>
                  </div>
                )}
              </CardContent>
            </Card>
          );
        })}
      </div>

      {data.totals.count === 0 ? (
        <p className="py-6 text-center text-sm text-muted-text">{t('inventory.no_alerts')}</p>
      ) : (
        ALERT_BUCKETS.map((key) => {
          const bucket = data.buckets[key];
          if (bucket.count === 0) return null;
          return (
            <Card key={key}>
              <CardContent className="pt-6">
                <div className="mb-3 flex items-center gap-2">
                  <h2 className="text-sm font-semibold text-text">
                    {t(`inventory.bucket_${key}`)}
                  </h2>
                  <Badge tone={SEV_TONE[bucket.severity] ?? 'neutral'}>{bucket.count}</Badge>
                </div>
                <table className="data-grid-spreadsheet w-full text-sm">
                  <thead>
                    <tr className="border-b border-border text-xs text-muted-text">
                      <th className="p-2 text-start">{t('inventory.medication')}</th>
                      <th className="p-2 text-start">{t('inventory.batch_number')}</th>
                      <th className="p-2 text-start">{t('inventory.expiry')}</th>
                      <th className="p-2 text-start">{t('inventory.days_left')}</th>
                      <th className="p-2 text-start">{t('inventory.quantity')}</th>
                      {canSeeCost && <th className="p-2 text-start">{t('inventory.value')}</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {bucket.batches.map((b) => (
                      <tr key={b.batch_id} className="border-b border-border/60">
                        <td className="p-2 font-medium text-text">
                          {b.trade_name_ar ?? b.trade_name}
                        </td>
                        <td className="p-2 font-mono text-text-secondary">{b.batch_number}</td>
                        <td className="p-2 tabular-nums text-text-secondary">{b.expiry_date}</td>
                        <td className="p-2 tabular-nums text-text-secondary">{b.days_left}</td>
                        <td className="p-2 tabular-nums text-text">{fmt(b.quantity)}</td>
                        {canSeeCost && <td className="p-2 tabular-nums text-text">{b.value}</td>}
                        <td className="p-2">
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={async () => {
                              try {
                                await createShortage({
                                  branchId,
                                  kind: 'pharmacy',
                                  source: 'manual',
                                  medicationId: b.medication_id,
                                  notes: `${t('shortages.from_expiry')} ${b.expiry_date}`,
                                });
                                toast.success(t('shortages.added'));
                              } catch (e) {
                                onErr(e);
                              }
                            }}
                          >
                            {t('shortages.add_to_list')}
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          );
        })
      )}
    </div>
  );
}

// ------------------------------ batch report (P2-M4) ------------------------------

const REPORT_STATUSES: BatchStatus[] = ['active', 'quarantined', 'expired', 'recalled', 'depleted'];

function BatchReportTab({ branchId, canSeeCost }: { branchId: string; canSeeCost: boolean }) {
  const reportQuery = useQuery({
    queryKey: ['batch-report', branchId],
    queryFn: () => getBatchReport(branchId),
    enabled: !!branchId,
  });
  if (reportQuery.isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Spinner />
      </div>
    );
  }
  const data = reportQuery.data;
  if (!data) return null;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {canSeeCost && (
          <KpiCard
            label={t('inventory.sellable_value')}
            value={data.sellable_value}
            tone="success"
          />
        )}
        {canSeeCost && (
          <KpiCard label={t('inventory.locked_value')} value={data.locked_value} tone="danger" />
        )}
        <KpiCard
          label={t('inventory.total_batches')}
          value={String(data.totals.batch_count)}
          tone="neutral"
        />
      </div>

      <Card>
        <CardContent className="pt-6">
          <table className="data-grid-spreadsheet w-full text-sm">
            <thead>
              <tr className="border-b border-border text-xs text-muted-text">
                <th className="p-2 text-start">{t('inventory.report_status')}</th>
                <th className="p-2 text-start">{t('inventory.report_count')}</th>
                <th className="p-2 text-start">{t('inventory.report_qty')}</th>
                {canSeeCost && <th className="p-2 text-start">{t('inventory.report_value')}</th>}
              </tr>
            </thead>
            <tbody>
              {REPORT_STATUSES.map((s) => {
                const row = data.by_status[s];
                return (
                  <tr key={s} className="border-b border-border/60">
                    <td className="p-2">
                      <Badge tone={STATUS_TONE[s] ?? 'neutral'}>{statusLabel(s)}</Badge>
                    </td>
                    <td className="p-2 tabular-nums text-text">{row.count}</td>
                    <td className="p-2 tabular-nums text-text">{fmt(row.total_quantity)}</td>
                    {canSeeCost && (
                      <td className="p-2 tabular-nums text-text">{row.total_value}</td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}

function KpiCard({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone: 'success' | 'danger' | 'neutral';
}) {
  const color =
    tone === 'success' ? 'text-success' : tone === 'danger' ? 'text-danger' : 'text-text';
  return (
    <Card>
      <CardContent className="space-y-1 pt-5">
        <div className="text-xs text-muted-text">{label}</div>
        <div className={'text-2xl font-bold tabular-nums ' + color}>{value}</div>
      </CardContent>
    </Card>
  );
}

'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  Icon,
  Input,
  Label,
  Modal,
  Select,
  Spinner,
} from '@pharmaos/ui';
import { LOYALTY_POINTS_PER_CURRENCY } from '@pharmaos/shared';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import Image from 'next/image';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';

import { DdiConfirmModal } from '@/components/ddi-confirm-modal';
import { DiscountApprovalModal } from '@/components/discount-approval-modal';
import { ParkSaleModal, ParkedSalesModal } from '@/components/parked-sales';

import {
  ApiRequestError,
  checkPosDrugInteractions,
  createPosSale,
  getCustomer,
  getStoreCredit,
  type CustomerSummary,
  type DdiCheckResult,
  getCurrentCashSession,
  getInvoiceReceipt,
  getMedication,
  getPosStock,
  getPrescription,
  type InvoiceReceipt,
  listCustomers,
  listInventoryBranches,
  listParkedSales,
  listPrescriptions,
  type MedOption,
  parseGs1,
  type ParkedSale,
  type ParkedSaleCartLine,
  posScan,
  resumeParkedSale,
  searchPosMedications,
  type PosLevel,
  type PosSaleResult,
  type PosScan,
  createShortage,
  printInvoice,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatMoney } from '@/lib/format';
import { fromParkedLines, toParkedLines } from '@/lib/parked-cart';
import { clearSaleIdempotencyKey, saleIdempotencyKey } from '@/lib/sale-idempotency';
import { useDebouncedValue } from '@/lib/use-debounced-value';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';
import {
  clearPosDraft,
  markPosDraftSold,
  onPosDraftSold,
  posWorkspaceHref,
  readPosDraft,
  writePosDraft,
} from '@/lib/pos-workspace';
import { useTabsStore } from '@/lib/tabs-store';

const errCode = (e: unknown) => (e instanceof ApiRequestError ? e.code : 'E-SYS-001');

interface CartLine {
  medicationId: string;
  name: string;
  /** Branch-scoped shelf slot snapshot at pick time (guides hand to drawer). */
  shelfLocation: string | null;
  levels: PosLevel[];
  packagingId: string;
  unitName: string;
  unitPrice: string;
  qty: string;
  requiresPrescription: boolean;
  controlled: boolean;
  /** P2-M8 — set once the cashier links a prescription item; required before
   * checkout when requiresPrescription is true. remainingHint is a display-only
   * snapshot captured at pick time (the server remains authoritative). */
  prescriptionItemId: string | null;
  prescriptionRemainingHint: string | null;
}

/** Branch-scoped name-search hit: catalog identity + shelf slot + stock. */
interface PosSearchHit extends MedOption {
  shelf_location: string | null;
  on_hand: string;
}

const RX_STATUS_TONE: Record<string, 'neutral' | 'warning' | 'success' | 'danger'> = {
  pending: 'neutral',
  partially_fulfilled: 'warning',
  fulfilled: 'success',
  expired: 'danger',
  cancelled: 'danger',
};

interface DoneInfo {
  invoiceId: string;
  invoiceNumber: string;
  total: string;
  currency: string;
  change: string | null;
  paymentMethod: 'cash' | 'card' | 'mixed' | 'credit' | 'store_credit';
  pointsEarned: number | null;
  pointsRedeemed: number;
  discountAmount: string;
  taxAmount: string;
}

type PrintState = 'idle' | 'printing' | 'ok' | 'unconfigured' | 'paper' | 'failed';

const lineTotal = (l: CartLine): number => {
  const q = Number(l.qty);
  return Number.isFinite(q) && q > 0 ? q * Number(l.unitPrice) : NaN;
};

const toMilli = (val: number): number => Math.round(Number(val.toFixed(3)) * 1000);

const lineFactor = (l: CartLine): number => {
  const lv = l.levels.find((x) => x.id === l.packagingId);
  const f = lv?.smallest_unit_factor ? Number(lv.smallest_unit_factor) : NaN;
  return Number.isFinite(f) && f > 0 ? f : 1;
};

const formatQty = (val: number): string => {
  if (!Number.isFinite(val) || val <= 0) return '0';
  return String(Number(val.toFixed(3)));
};

const stockKey = (branchId: string, medicationId: string) => `${branchId}:${medicationId}`;

function mergeStockMap(
  prev: Record<string, number>,
  branchId: string,
  fresh: Record<string, string>,
): Record<string, number> {
  const next = { ...prev };
  for (const [id, qty] of Object.entries(fresh)) {
    const n = Number(qty);
    if (Number.isFinite(n)) next[stockKey(branchId, id)] = n;
  }
  return next;
}

interface LineStockIssue {
  insufficient: boolean;
  availableFormatted: string;
}

function computeStockIssues(
  cart: CartLine[],
  branchId: string,
  stockByMed: Record<string, number>,
): LineStockIssue[] {
  const neededMilliByMed: Record<string, number> = {};
  for (const l of cart) {
    const q = Number(l.qty);
    if (!Number.isFinite(q) || q <= 0) continue;
    const needed = toMilli(q * lineFactor(l));
    neededMilliByMed[l.medicationId] = (neededMilliByMed[l.medicationId] ?? 0) + needed;
  }
  return cart.map((l) => {
    const availableSmallest = branchId ? stockByMed[stockKey(branchId, l.medicationId)] : undefined;
    if (availableSmallest === undefined || !Number.isFinite(availableSmallest)) {
      return { insufficient: false, availableFormatted: '' };
    }
    const q = Number(l.qty);
    const factor = lineFactor(l);
    const neededMilli = neededMilliByMed[l.medicationId] ?? 0;
    const availableMilli = toMilli(availableSmallest);
    const insufficient =
      Number.isFinite(q) && q > 0 ? neededMilli > availableMilli : availableMilli <= 0;
    const availableInLineUnit =
      factor > 0 ? Math.max(0, availableSmallest) / factor : availableSmallest;
    return {
      insufficient,
      availableFormatted: formatQty(availableInLineUnit),
    };
  });
}

/**
 * POS (P1-M8) — mouse-free, scan-first flow.
 * The scan box stays focused; a hardware scanner types the code and sends
 * Enter. F3 turns the typed text into an Arabic name search. Every cart action
 * has a key: ↑↓ select · +/− quantity · F6 cycle unit · Delete remove · F4 pay.
 */
export default function PosPage() {
  const workspace = useSearchParams().get('workspace') ?? 'default';
  return <PosWorkspace key={workspace} workspace={workspace} />;
}

/** Each workspace URL gets its own mounted POS instance. The shell owns tab
 * identity; the POS page owns the operational state for that identity. */
function PosWorkspace({ workspace }: { workspace: string }) {
  const workspaceHref = posWorkspaceHref(workspace);
  const ensureTab = useTabsStore((state) => state.ensure);
  const setTabDirty = useTabsStore((state) => state.setDirty);
  const qc = useQueryClient();
  const scanRef = useRef<HTMLInputElement>(null);

  const [draft] = useState(() => readPosDraft<CartLine, CustomerSummary, ParkedSale>(workspace));
  const soldHere = useRef(false);
  const [branchId, setBranchId] = useState(draft.branchId);
  const [cart, setCart] = useState<CartLine[]>(draft.lines);
  const [sel, setSel] = useState(0);
  const [scanVal, setScanVal] = useState('');
  const [askOpen, setAskOpen] = useState(false);
  const [results, setResults] = useState<PosSearchHit[] | null>(null);
  const [resultIdx, setResultIdx] = useState(0);
  const [searching, setSearching] = useState(false);
  const searchSeq = useRef(0);
  const [payOpen, setPayOpen] = useState(false);
  const [rxPickerFor, setRxPickerFor] = useState<number | null>(null);
  const [customer, setCustomer] = useState<CustomerSummary | null>(draft.customer);
  const [redeemPoints, setRedeemPoints] = useState(draft.redeemPoints);
  // WAVE 2 / D-05: manual % discount. The approval token (if a manager approved) is
  // bound to this exact percent, so editing the percent drops it.
  const [discountPct, setDiscountPct] = useState(draft.discountPct);
  const [discountApproval, setDiscountApproval] = useState<{
    token: string;
    percent: string;
    by: string;
  } | null>(null);
  const [posSerials, setPosSerials] = useState<string[]>(draft.serials);
  const [serialScan, setSerialScan] = useState('');
  const [done, setDone] = useState<DoneInfo | null>(null);
  const [printState, setPrintState] = useState<PrintState>('idle');
  const [receiptData, setReceiptData] = useState<InvoiceReceipt | null>(null);
  const [ddiResult, setDdiResult] = useState<DdiCheckResult | null>(null);
  const [ddiChecking, setDdiChecking] = useState(false);
  const [ddiModalOpen, setDdiModalOpen] = useState(false);
  const [ddiAckToken, setDdiAckToken] = useState<string | null>(null);
  const [stockByMed, setStockByMed] = useState<Record<string, number>>({});
  const [checkingPay, setCheckingPay] = useState(false);
  // WAVE 2 / B18 — parked (held) carts: park the current cart, and resume one.
  const [parkOpen, setParkOpen] = useState(false);
  const [parkedOpen, setParkedOpen] = useState(false);
  // The parked cart this POS is currently working on. It stays `parked` on the
  // server until the sale completes, so an abandoned cart never disappears.
  const [resumedFrom, setResumedFrom] = useState<ParkedSale | null>(draft.resumedFrom);

  useEffect(() => {
    ensureTab(workspaceHref);
    // A completed sale stays on screen until "new sale"; it is no longer a draft.
    if (done) clearPosDraft(workspace);
    else
      writePosDraft(workspace, {
        lines: cart,
        branchId,
        customer,
        redeemPoints,
        discountPct,
        serials: posSerials,
        resumedFrom,
      });
    setTabDirty(workspaceHref, !done && cart.length > 0);
  }, [
    branchId,
    cart,
    customer,
    discountPct,
    done,
    ensureTab,
    posSerials,
    redeemPoints,
    resumedFrom,
    setTabDirty,
    workspace,
    workspaceHref,
  ]);

  useEffect(() => {
    if (!branchId || cart.length === 0) return;
    const missing = [...new Set(cart.map((l) => l.medicationId))].filter(
      (id) => stockByMed[stockKey(branchId, id)] === undefined,
    );
    if (missing.length === 0) return;
    let cancelled = false;
    void getPosStock(branchId, missing)
      .then((fresh) => {
        if (cancelled) return;
        setStockByMed((prev) => mergeStockMap(prev, branchId, fresh));
      })
      .catch(() => {
        // Server sale endpoint remains authoritative if stock refresh fails.
      });
    return () => {
      cancelled = true;
    };
  }, [branchId, cart, stockByMed]);

  const ddiBasketKey = cart
    .map((line) => `${line.medicationId}:${line.packagingId}:${line.qty}`)
    .join('|');
  useEffect(() => {
    setDdiResult(null);
    setDdiAckToken(null);
    setDdiModalOpen(false);
  }, [ddiBasketKey]);

  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  const branches = branchesQuery.data ?? [];
  useEffect(() => {
    const first = branches[0];
    if (!first || branches.some((b) => b.id === branchId)) return;
    // The saved branch is gone or no longer ours: its cart cannot move to another.
    if (branchId) {
      setCart([]);
      setResumedFrom(null);
    }
    setBranchId(first.id);
  }, [branches, branchId]);
  const currency = branches.find((b) => b.id === branchId)?.currency_code ?? 'EGP';

  // M11 — drawer-accountability hint: a seller who CAN hold a session but has
  // none open gets a nudge (sales still work; they land outside sessions).
  const canOpenSession = useAuth((s) => s.hasPermission('cashier.open_session'));
  const sessionQuery = useQuery({
    queryKey: ['cash-current', branchId],
    queryFn: () => getCurrentCashSession(branchId),
    enabled: !!branchId && canOpenSession,
  });
  const noOpenSession = canOpenSession && sessionQuery.data?.session === null;

  // WAVE 2 / B18 — carts waiting in this branch (badge count only; the list
  // modal runs its own query so opening it always shows fresh rows).
  const canSell = useAuth((s) => s.hasPermission('sales.create'));
  const parkedQuery = useQuery({
    queryKey: ['parked-sales', branchId],
    queryFn: () => listParkedSales(branchId),
    enabled: !!branchId && canSell,
  });
  const parkedCount = parkedQuery.data?.length ?? 0;

  const focusScan = () => {
    scanRef.current?.focus();
    scanRef.current?.select();
  };

  const toggleFullscreen = async () => {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  };

  // ---------------- cart operations ----------------

  const addLine = (line: Omit<CartLine, 'qty'>, qty: number) => {
    const idx = cart.findIndex(
      (l) => l.medicationId === line.medicationId && l.packagingId === line.packagingId,
    );
    if (idx >= 0) {
      const existing = cart[idx];
      if (existing) {
        const merged = formatQty((Number(existing.qty) || 0) + qty);
        setCart(cart.map((l, i) => (i === idx ? { ...l, qty: merged } : l)));
        setSel(idx);
      }
    } else {
      setCart([...cart, { ...line, qty: String(qty) }]);
      setSel(cart.length);
    }
    setScanVal('');
    setResults(null);
    focusScan();
  };

  const addFromScan = (scan: PosScan) => {
    if (branchId && scan.available_quantity !== undefined && scan.available_quantity !== null) {
      const avail = Number(scan.available_quantity);
      if (Number.isFinite(avail)) {
        setStockByMed((prev) => ({ ...prev, [stockKey(branchId, scan.medication_id)]: avail }));
      }
    }
    addLine(
      {
        medicationId: scan.medication_id,
        name: scan.trade_name_ar ?? scan.trade_name,
        shelfLocation: scan.shelf_location ?? null,
        levels: scan.levels,
        packagingId: scan.packaging_id,
        unitName: scan.packaging_name_ar,
        unitPrice: scan.selling_price,
        requiresPrescription: scan.requires_prescription,
        controlled: scan.controlled_substance,
        prescriptionItemId: null,
        prescriptionRemainingHint: null,
      },
      1,
    );
  };

  const setQty = (i: number, qty: string) =>
    setCart((prev) => prev.map((l, idx) => (idx === i ? { ...l, qty } : l)));

  const bumpQty = (i: number, delta: number) =>
    setCart((prev) =>
      prev.map((l, idx) =>
        idx === i ? { ...l, qty: String(Math.max(1, (Number(l.qty) || 0) + delta)) } : l,
      ),
    );

  const removeLine = (i: number) => {
    setCart((prev) => prev.filter((_, idx) => idx !== i));
    setSel((s) => Math.max(0, Math.min(s, cart.length - 2)));
    focusScan();
  };

  const switchUnit = (i: number, packagingId: string) => {
    const line = cart[i];
    const level = line?.levels.find((x) => x.id === packagingId);
    if (!line || !level) return;
    const dupIdx = cart.findIndex(
      (l, idx) =>
        idx !== i && l.medicationId === line.medicationId && l.packagingId === packagingId,
    );
    if (dupIdx >= 0) {
      const dup = cart[dupIdx];
      if (dup) {
        const merged = formatQty((Number(dup.qty) || 0) + (Number(line.qty) || 0));
        setCart(
          cart.filter((_, idx) => idx !== i).map((l) => (l === dup ? { ...l, qty: merged } : l)),
        );
        setSel(dupIdx > i ? dupIdx - 1 : dupIdx);
        return;
      }
    }
    setCart(
      cart.map((l, idx) =>
        idx === i
          ? {
              ...l,
              packagingId: level.id,
              unitName: level.name_ar,
              unitPrice: level.selling_price,
            }
          : l,
      ),
    );
  };

  const cycleUnit = (i: number) => {
    const line = cart[i];
    if (!line || line.levels.length < 2) return;
    const at = line.levels.findIndex((x) => x.id === line.packagingId);
    const next = line.levels[(at + 1) % line.levels.length];
    if (next) switchUnit(i, next.id);
  };

  // ---------------- parked carts (WAVE 2 / B18) ----------------

  /** The cart exactly as the POS holds it, so resuming restores it rather than
   * asking the cashier to ring it again (see lib/parked-cart). */
  const parkCartLines = (): ParkedSaleCartLine[] => toParkedLines(cart);

  const resumeParked = (row: ParkedSale) => {
    const restored: CartLine[] = fromParkedLines(row.cart.lines);
    if (restored.length === 0) {
      toast.error(t('errors.E-PRK-002'));
      return;
    }
    setCart(restored);
    setSel(0);
    setRedeemPoints(0);
    setDiscountPct('');
    setDiscountApproval(null);
    setPosSerials([]);
    setScanVal('');
    setResults(null);
    setResumedFrom(row);
    setParkedOpen(false);
    // The parked cart carries only a display snapshot of the customer; the real
    // link is customer_id, so the loyalty balance is read from the server.
    if (row.customer_id) {
      void getCustomer(row.customer_id)
        .then((c) => setCustomer(c))
        .catch(() => setCustomer(null));
    } else {
      setCustomer(null);
    }
    toast.success(t('parked.resumed_ok'));
    focusScan();
  };

  // ---------------- scan & name search ----------------

  const scanMut = useMutation({
    mutationFn: (code: string) => posScan(code, branchId || undefined),
    onSuccess: addFromScan,
    onError: (e) => {
      const code = errCode(e);
      toast.error(code === 'E-VAL-001' ? t('pos.unknown_code') : t(`errors.${code}`));
      focusScan();
    },
  });

  // A barcode scanner types digits and ends with Enter; anything else is a
  // name. Without this split the natural keystroke path (type a name, press
  // Enter, exactly what the mouseless smoke test row 3 describes) went to the
  // barcode endpoint and came back as E-VAL-001 "unknown code".
  const BARCODE_SHAPE = /^\d{6,}$/;

  const runSearch = async (raw: string, opts: { fallbackToScan?: boolean } = {}) => {
    const term = raw.trim();
    if (term.length < 2 || !branchId) return;
    // Last write wins: a fast typist or an Enter pressed mid-flight must not
    // have an older response overwrite the newer list.
    const seq = ++searchSeq.current;
    setSearching(true);
    try {
      // Search the global catalog, then overlay branch shelf and on-hand stock
      // so an out-of-stock item can still be identified or requested.
      const rows = await searchPosMedications(branchId, term);
      if (seq !== searchSeq.current) return;
      const found: PosSearchHit[] = rows.map((r) => ({
        id: r.medication_id,
        trade_name: r.trade_name,
        trade_name_ar: r.trade_name_ar,
        shelf_location: r.shelf_location,
        on_hand: r.available_quantity ?? r.cached_quantity,
      }));
      setResults(found);
      setResultIdx(0);
      // Nothing matched the name. On an explicit Enter this may be a barcode the
      // catalog does not index (an in-house code, or a Code128 label the import
      // accepted), so try the scan endpoint. Live typing NEVER falls back: it
      // would toast "unknown code" on every partial number the cashier types and
      // pull the cursor back to the scan box each time.
      if (found.length === 0 && opts.fallbackToScan) scanMut.mutate(term);
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    } finally {
      if (seq === searchSeq.current) setSearching(false);
    }
  };

  // Live name search: results appear while typing, so a name sale is
  // "type → Enter" instead of "type → F3 → Enter → ↓ → Enter". Barcode-shaped
  // input is skipped: a scanner ends its burst with Enter and the scan path
  // wins, so a scan never fires a wasted catalog request.
  const debouncedScan = useDebouncedValue(scanVal, 250);
  useEffect(() => {
    const term = debouncedScan.trim();
    if (term.length < 2 || BARCODE_SHAPE.test(term) || !branchId || results !== null) return;
    void runSearch(term);
  }, [debouncedScan, branchId]);

  const pickResult = async (med: MedOption) => {
    const hit = results?.find((r) => r.id === med.id);
    const shelfLocation = hit?.shelf_location ?? null;
    try {
      const detail = await getMedication(med.id);
      if (detail.packaging.length === 0) {
        toast.error(t('pos.no_packaging'));
        return;
      }
      const sellable = detail.packaging
        .filter((p) => p.is_sellable)
        .sort((a, b) => a.level - b.level);
      const def = sellable.find((p) => p.is_default_sale) ?? sellable[0];
      if (!def) {
        toast.error(t('pos.no_sellable'));
        return;
      }
      if (branchId && hit?.on_hand !== undefined) {
        const avail = Number(hit.on_hand);
        if (Number.isFinite(avail)) {
          setStockByMed((prev) => ({ ...prev, [stockKey(branchId, detail.id)]: avail }));
        }
      }
      const factorFor = (targetLevel: number): string | null => {
        let factor = 1;
        for (const pkg of detail.packaging) {
          if (pkg.level > targetLevel) {
            if (pkg.qty_in_parent === null) return null;
            factor *= Number(pkg.qty_in_parent);
          }
        }
        return String(factor);
      };
      addLine(
        {
          medicationId: detail.id,
          name: detail.trade_name_ar ?? detail.trade_name,
          shelfLocation,
          levels: sellable.map((p) => ({
            id: p.id,
            level: p.level,
            name_ar: p.name_ar,
            selling_price: p.selling_price,
            is_default_sale: p.is_default_sale,
            smallest_unit_factor: factorFor(p.level),
          })),
          packagingId: def.id,
          unitName: def.name_ar,
          unitPrice: def.selling_price,
          requiresPrescription: detail.requires_prescription,
          controlled: detail.controlled_substance,
          prescriptionItemId: null,
          prescriptionRemainingHint: null,
        },
        1,
      );
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    }
  };

  // ---------------- 2D pack-serial capture (P2-M3 / C2) ----------------

  const captureSerial = async () => {
    const code = serialScan.trim();
    if (!code) return;
    try {
      const parsed = await parseGs1(code);
      const s = parsed.serial_number;
      if (!s) {
        toast.error(t('pos.unknown_code'));
        return;
      }
      setPosSerials((prev) => (prev.includes(s) ? prev : [...prev, s]));
      setSerialScan('');
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    }
  };

  // ---------------- totals & checkout ----------------

  const totals = cart.map(lineTotal);
  const hasInvalidQty = totals.some((x) => !Number.isFinite(x));
  const hasUnlinkedRx = cart.some((l) => l.requiresPrescription && !l.prescriptionItemId);
  const stockIssues = computeStockIssues(cart, branchId, stockByMed);
  const hasInsufficientStock = stockIssues.some((x) => x.insufficient);
  const clientTotal = totals.reduce((a, x) => a + (Number.isFinite(x) ? x : 0), 0);
  // P2-M5 (C3) — loyalty redemption: 10 pts = 1 currency unit, capped by the
  // customer's balance and the sale total. effectiveRedeem clamps stale input
  // (e.g. after the cart shrinks) without needing an effect.
  const POINTS_PER_CURRENCY = LOYALTY_POINTS_PER_CURRENCY; // shared with the API (parity test)
  // WAVE 2 / D-05: manual discount in integer cents, ROUND_HALF_UP like the server
  // (amount_for), taken off the gross total BEFORE loyalty; loyalty then fits what is left.
  const pctNum = Number(discountPct);
  const discountValid =
    discountPct !== '' && Number.isFinite(pctNum) && pctNum > 0 && pctNum <= 100;
  const discountPercentStr = discountValid ? pctNum.toFixed(2) : null;
  const manualDiscount = discountValid
    ? Math.floor((Math.round(clientTotal * 100) * Math.round(pctNum * 100) + 5000) / 10000) / 100
    : 0;
  const afterManual = clientTotal - manualDiscount;
  const maxRedeem = customer
    ? Math.min(customer.loyalty_points, Math.floor(afterManual * POINTS_PER_CURRENCY))
    : 0;
  const effectiveRedeem = Math.max(0, Math.min(redeemPoints, maxRedeem));
  const redeemDiscount = effectiveRedeem / POINTS_PER_CURRENCY;
  const netTotal = afterManual - redeemDiscount;

  const runDdiCheck = async (opts: { openModalIfAlerts?: boolean } = {}) => {
    if (cart.length === 0 || ddiChecking) return null;
    setDdiChecking(true);
    try {
      const result = await checkPosDrugInteractions({
        branch_id: branchId || undefined,
        basket_items: cart.map((line) => ({
          medication_id: line.medicationId,
          packaging_id: line.packagingId,
          // 3 decimals max — the API rejects more, and float sums (0.1 + 0.2) carry noise.
          quantity: formatQty(Number(line.qty)),
        })),
        medication_ids: cart.map((line) => line.medicationId),
      });
      setDdiResult(result);
      if (opts.openModalIfAlerts !== false && result.alerts.length > 0) {
        setDdiModalOpen(true);
      }
      return result;
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
      return null;
    } finally {
      setDdiChecking(false);
    }
  };

  const openPay = async () => {
    if (cart.length === 0 || checkingPay) return;
    if (hasInvalidQty) {
      toast.error(t('pos.invalid_qty'));
      return;
    }
    if (hasUnlinkedRx) {
      toast.error(t('pos.rx_missing_hint'));
      return;
    }
    if (hasInsufficientStock) {
      toast.error(t('errors.E-STK-001'));
      return;
    }
    setCheckingPay(true);
    try {
      const medIds = [...new Set(cart.map((l) => l.medicationId))];
      if (branchId && medIds.length > 0) {
        try {
          const fresh = await getPosStock(branchId, medIds);
          const updatedStock = mergeStockMap(stockByMed, branchId, fresh);
          setStockByMed(updatedStock);
          if (computeStockIssues(cart, branchId, updatedStock).some((x) => x.insufficient)) {
            toast.error(t('errors.E-STK-001'));
            return;
          }
        } catch {
          // Server sale endpoint remains authoritative if stock refresh fails.
        }
      }
      if (!ddiAckToken) {
        const checkRes = ddiResult ?? (await runDdiCheck({ openModalIfAlerts: false }));
        if (checkRes && checkRes.alerts.length > 0) {
          setDdiModalOpen(true);
          return;
        }
      }
      setPayOpen(true);
    } finally {
      setCheckingPay(false);
    }
  };

  const newSale = () => {
    soldHere.current = false;
    setCart([]);
    setSel(0);
    setDone(null);
    setResumedFrom(null);
    setCustomer(null);
    setRedeemPoints(0);
    setPosSerials([]);
    setSerialScan('');
    setPrintState('idle');
    setReceiptData(null);
    setDdiResult(null);
    setDdiAckToken(null);
    setDdiModalOpen(false);
    setStockByMed({});
    setScanVal('');
    setResults(null);
    focusScan();
  };

  // This workspace's sale finished while a previous mount of the tab was paying.
  const resetRef = useRef(newSale);
  resetRef.current = newSale;
  useEffect(
    () =>
      onPosDraftSold(workspace, (number) => {
        if (soldHere.current) return;
        resetRef.current();
        toast.success(t('pos.sold_while_away', { number }));
      }),
    [workspace],
  );

  // ---------------- receipt printing (M9) ----------------

  const thermalPrint = async (invoiceId: string, opts: { open_drawer?: boolean } = {}) => {
    setPrintState('printing');
    try {
      await printInvoice(invoiceId, opts);
      setPrintState('ok');
    } catch (e) {
      const code = errCode(e);
      if (code === 'E-PRN-001') setPrintState('unconfigured');
      else if (code === 'E-PRN-003') setPrintState('paper');
      else {
        setPrintState('failed');
        toast.error(t(`errors.${code}`));
      }
    }
  };

  /** On completion: load the composed receipt once, then print the right way —
   * thermal when the device is ready (drawer pulse decided server-side by
   * payment method), otherwise surface the browser-print fallback. */
  const startPrintFlow = async (info: DoneInfo) => {
    try {
      const receipt = await getInvoiceReceipt(info.invoiceId);
      setReceiptData(receipt);
      if (receipt.thermal_ready) {
        await thermalPrint(info.invoiceId);
      } else if (receipt.paper_size !== '80mm') {
        setPrintState('paper');
      } else {
        setPrintState('unconfigured');
      }
    } catch (e) {
      setPrintState('failed');
      toast.error(t(`errors.${errCode(e)}`));
    }
  };

  const browserPrint = async () => {
    if (!done) return;
    let data = receiptData;
    if (!data) {
      try {
        data = await getInvoiceReceipt(done.invoiceId);
        setReceiptData(data);
      } catch (e) {
        toast.error(t(`errors.${errCode(e)}`));
        return;
      }
    }
    // Let the hidden printable receipt render before opening the dialog.
    setTimeout(() => window.print(), 80);
  };

  // ---------------- keyboard model (mouse-free flow) ----------------

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (done) {
        // e.code = physical key — works the same under the Arabic layout.
        if (e.key === 'Enter') {
          e.preventDefault();
          newSale();
        } else if (e.code === 'KeyP' && receiptData?.thermal_ready) {
          e.preventDefault();
          void thermalPrint(done.invoiceId, { open_drawer: false }); // reprint: keep drawer shut
        } else if (e.code === 'KeyB') {
          e.preventDefault();
          void browserPrint();
        }
        return;
      }
      if (payOpen || ddiModalOpen || rxPickerFor !== null || parkOpen || parkedOpen) return;
      // Shell dialogs (logout, close tab, rail settings) own the keyboard too.
      if (document.querySelector('[role="dialog"]')) return;

      if (e.key === 'F2') {
        e.preventDefault();
        focusScan();
        return;
      }
      if (e.key === 'F3') {
        e.preventDefault();
        void runSearch(scanVal, { fallbackToScan: true });
        return;
      }
      if (e.key === 'F4') {
        e.preventDefault();
        void openPay();
        return;
      }
      if (e.key === 'F6') {
        e.preventDefault();
        cycleUnit(sel);
        return;
      }
      if (e.key === 'F8') {
        e.preventDefault();
        removeLine(sel);
        return;
      }
      if (e.key === 'F9') {
        e.preventDefault();
        if (cart.length > 0 && !hasInvalidQty) setParkOpen(true);
        return;
      }
      if (e.key === 'F7') {
        e.preventDefault();
        setParkedOpen(true);
        return;
      }

      const el = document.activeElement;
      const isField =
        el instanceof HTMLElement && ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName);
      const scanEmpty = el === scanRef.current && scanVal === '';
      if ((isField && !scanEmpty) || results !== null) return;

      switch (e.key) {
        case 'ArrowDown':
          e.preventDefault();
          setSel((s) => Math.min(s + 1, Math.max(0, cart.length - 1)));
          break;
        case 'ArrowUp':
          e.preventDefault();
          setSel((s) => Math.max(s - 1, 0));
          break;
        case '+':
        case '=':
          e.preventDefault();
          bumpQty(sel, 1);
          break;
        case '-':
          e.preventDefault();
          bumpQty(sel, -1);
          break;
        case 'Delete':
          e.preventDefault();
          removeLine(sel);
          break;
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  });

  // ---------------- render ----------------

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

  return (
    <div className="pos-page mx-auto flex max-w-5xl flex-col gap-4">
      <header className="pos-page-header">
        <h1 className="pos-page-title">{t('pos.title')}</h1>
        <div className="pos-header-actions">
          <Button size="sm" variant="outline" onClick={() => void toggleFullscreen()}>
            ⛶ {t('pos.fullscreen')}
          </Button>
          <Label className="text-xs">{t('inventory.branch')}</Label>
          <Select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>
        </div>
      </header>

      {noOpenSession && (
        <div className="pos-notice flex items-center justify-between rounded-[var(--radius-md)] border border-warning-border bg-warning-soft px-4 py-2 text-sm text-warning-text">
          <span>{t('pos.no_session_hint')}</span>
          <Link href="/cashier" className="font-semibold text-primary-700 hover:underline">
            {t('cashier.open')}
          </Link>
        </div>
      )}

      {resumedFrom && (
        <div className="pos-notice flex items-center justify-between rounded-[var(--radius-md)] border border-warning-border bg-warning-soft px-4 py-2 text-sm text-warning-text">
          <span>
            {resumedFrom.label
              ? t('parked.banner', { label: resumedFrom.label })
              : t('parked.banner_unlabeled')}
          </span>
          <span className="whitespace-nowrap text-xs font-semibold">
            {t('parked.line_count', { count: resumedFrom.line_count })}
          </span>
        </div>
      )}

      {/* Scan box + name-search results */}
      <div className="pos-scan-area relative">
        <Input
          ref={scanRef}
          className="h-12 text-lg"
          value={scanVal}
          autoFocus
          placeholder={t('pos.scan_placeholder')}
          onChange={(e) => {
            setScanVal(e.target.value);
            if (results) setResults(null);
          }}
          onKeyDown={(e) => {
            if (results) {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setResultIdx((i) => Math.min(i + 1, results.length - 1));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setResultIdx((i) => Math.max(i - 1, 0));
              } else if (e.key === 'Enter') {
                e.preventDefault();
                const med = results[resultIdx];
                if (med) void pickResult(med);
              } else if (e.key === 'Escape') {
                setResults(null);
              }
              return;
            }
            if (e.key === 'Enter') {
              e.preventDefault();
              const code = scanVal.trim();
              if (!code) return;
              if (BARCODE_SHAPE.test(code)) scanMut.mutate(code);
              else void runSearch(code, { fallbackToScan: true });
            }
          }}
        />
        {searching && <p className="absolute mt-1 text-xs text-muted-text">{t('pos.searching')}</p>}
        <p className="pos-scan-hint">{t('pos.scan_hint')}</p>
        {results && (
          <div className="absolute z-10 mt-1 w-full overflow-hidden rounded-[var(--radius-md)] border border-border bg-surface-elevated shadow-lg">
            {results.length === 0 ? (
              <p className="px-3 py-2 text-sm text-muted-text">{t('pos.no_results')}</p>
            ) : (
              results.map((m, i) => (
                <button
                  key={m.id}
                  type="button"
                  className={`block w-full px-3 py-2 text-start text-sm ${
                    i === resultIdx ? 'bg-primary-50 text-primary-700' : 'hover:bg-primary-50'
                  }`}
                  onMouseEnter={() => setResultIdx(i)}
                  onClick={() => void pickResult(m)}
                >
                  <span className="font-medium">{m.trade_name_ar ?? m.trade_name}</span>
                  {m.shelf_location ? (
                    <Badge
                      tone="neutral"
                      className="ms-2 tabular-nums"
                      title={t('inventory.shelf')}
                    >
                      {m.shelf_location}
                    </Badge>
                  ) : (
                    <span className="ms-2 text-xs text-text-subtle">
                      {t('inventory.no_location')}
                    </span>
                  )}
                  <span className="ms-2 text-xs tabular-nums text-text-subtle">{m.on_hand}</span>
                </button>
              ))
            )}
          </div>
        )}
      </div>

      {/* WAVE 2 / B18 — park the cart, or take a parked one back (F9 / F7). */}
      {canSell && (
        <div className="pos-action-row flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={cart.length === 0 || hasInvalidQty}
            onClick={() => setParkOpen(true)}
          >
            {t('parked.park')}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setParkedOpen(true)}>
            {t('parked.list')}
            {parkedCount > 0 && (
              <Badge tone="warning" className="ms-2">
                {parkedCount}
              </Badge>
            )}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setAskOpen(true)}>
            {t('shortages.pos_button')}
          </Button>
        </div>
      )}

      {/* Cart */}
      <div className="pos-columns">
        <Card className="pos-cart-card">
          <CardContent className="pos-cart-body pt-6">
            {cart.length === 0 ? (
              <div className="pos-empty-cart" role="status">
                <div className="pos-empty-cart-icon" aria-hidden="true">
                  <Icon name="pos" size={21} />
                </div>
                <p className="pos-empty-cart-title">{t('pos.empty_cart')}</p>
                <p className="pos-empty-cart-hint">{t('pos.empty_cart_hint')}</p>
              </div>
            ) : (
              <>
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border text-xs text-muted-text">
                      <th className="p-2 text-start">#</th>
                      <th className="p-2 text-start">{t('inventory.medication')}</th>
                      <th className="p-2 text-start">{t('pos.unit')}</th>
                      <th className="p-2 text-start">{t('pos.qty')}</th>
                      <th className="p-2 text-start">{t('pos.unit_price')}</th>
                      <th className="p-2 text-start">{t('pos.line_total')}</th>
                      <th className="p-2"></th>
                    </tr>
                  </thead>
                  <tbody>
                    {cart.map((l, i) => {
                      const total = lineTotal(l);
                      const stockIssue = stockIssues[i];
                      return (
                        <tr
                          key={`${l.medicationId}:${l.packagingId}`}
                          role="button"
                          tabIndex={0}
                          onClick={() => setSel(i)}
                          onKeyDown={(e) => {
                            // Keys from the row's own buttons and selects are theirs.
                            if (e.target !== e.currentTarget) return;
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setSel(i);
                            }
                          }}
                          className={`cursor-default border-b border-border/60 ${
                            stockIssue?.insufficient
                              ? 'bg-danger-soft/70'
                              : i === sel
                                ? 'bg-primary-50/70'
                                : ''
                          }`}
                        >
                          <td className="p-2 text-xs text-text-subtle">{i + 1}</td>
                          <td className="p-2 font-medium text-text">
                            {l.name}
                            {l.shelfLocation && (
                              <Badge
                                tone="neutral"
                                className="ms-2 tabular-nums"
                                title={t('inventory.shelf')}
                              >
                                {l.shelfLocation}
                              </Badge>
                            )}
                            {l.controlled && (
                              <Badge tone="danger" className="ms-2">
                                {t('catalog.controlled')}
                              </Badge>
                            )}
                            {l.requiresPrescription &&
                              (l.prescriptionItemId ? (
                                <button
                                  type="button"
                                  title={
                                    l.prescriptionRemainingHint
                                      ? `${t('prescriptions.remaining')}: ${l.prescriptionRemainingHint}`
                                      : undefined
                                  }
                                  className="ms-2 inline-flex items-center gap-1 rounded-full bg-success-soft-strong px-2.5 py-0.5 text-xs font-medium text-success hover:bg-success-border"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setRxPickerFor(i);
                                  }}
                                >
                                  ✓ {t('pos.rx_linked')}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="ms-2 inline-flex items-center gap-1 rounded-full bg-warning-soft-strong px-2.5 py-0.5 text-xs font-medium text-warning hover:bg-warning-border"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setRxPickerFor(i);
                                  }}
                                >
                                  {t('pos.rx_choose')}
                                </button>
                              ))}
                            {stockIssue?.insufficient && (
                              <p className="mt-1 text-xs font-medium text-danger">
                                {t('pos.insufficient_stock_line', {
                                  available: stockIssue.availableFormatted,
                                  unit: l.unitName,
                                })}
                              </p>
                            )}
                          </td>
                          <td className="p-2">
                            <Select
                              className="h-8"
                              value={l.packagingId}
                              onChange={(e) => switchUnit(i, e.target.value)}
                            >
                              {l.levels.map((lv) => (
                                <option key={lv.id} value={lv.id}>
                                  {lv.name_ar}
                                </option>
                              ))}
                            </Select>
                          </td>
                          <td className="p-2">
                            <div className="flex items-center gap-1">
                              <Button size="sm" variant="outline" onClick={() => bumpQty(i, -1)}>
                                −
                              </Button>
                              <Input
                                className={`h-8 w-16 text-center ${
                                  stockIssue?.insufficient ? 'border-danger text-danger' : ''
                                }`}
                                inputMode="decimal"
                                value={l.qty}
                                onChange={(e) => setQty(i, e.target.value)}
                              />
                              <Button size="sm" variant="outline" onClick={() => bumpQty(i, 1)}>
                                +
                              </Button>
                            </div>
                          </td>
                          <td className="p-2 tabular-nums text-text-secondary">{l.unitPrice}</td>
                          <td className="p-2 tabular-nums font-semibold text-text">
                            {Number.isFinite(total) ? total.toFixed(2) : '—'}
                          </td>
                          <td className="p-2">
                            <button
                              type="button"
                              className="text-danger hover:underline"
                              aria-label={t('pos.remove')}
                              onClick={() => removeLine(i)}
                            >
                              ✕
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {hasInsufficientStock && (
                  <div
                    role="alert"
                    className="mt-3 rounded-[var(--radius-md)] border border-danger-border bg-danger-soft px-3 py-2 text-sm font-medium text-danger"
                  >
                    {t('errors.E-STK-001')}
                  </div>
                )}
              </>
            )}
          </CardContent>
        </Card>

        {/* Customer (optional) — loyalty accrual + purchase history */}
        <aside className="pos-side-col">
          <CustomerPicker
            customer={customer}
            onPick={setCustomer}
            onClear={() => {
              setCustomer(null);
              setRedeemPoints(0);
            }}
          />

          {/* Loyalty redemption (only when a customer with points is attached) */}
          {customer && customer.loyalty_points > 0 && cart.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-primary-200 bg-primary-50/50 p-3">
              <Label className="text-sm text-text-secondary">
                {t('pos.redeem_points')}{' '}
                <span className="text-xs text-muted-text">
                  ({t('customers.balance')}: {customer.loyalty_points})
                </span>
              </Label>
              <div className="flex items-center gap-2">
                <Input
                  className="h-9 w-28 text-center tabular-nums"
                  inputMode="numeric"
                  value={redeemPoints === 0 ? '' : String(redeemPoints)}
                  placeholder="0"
                  onChange={(e) => {
                    const n = Math.floor(Number(e.target.value));
                    setRedeemPoints(Number.isFinite(n) && n > 0 ? n : 0);
                  }}
                />
                <Button size="sm" variant="outline" onClick={() => setRedeemPoints(maxRedeem)}>
                  {t('pos.redeem_max')}
                </Button>
              </div>
            </div>
          )}

          {/* WAVE 2 / D-05 — manual discount (the server decides who may do it alone) */}
          {cart.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-3">
              <Label className="text-sm text-text-secondary">{t('pos.discount_label')}</Label>
              <div className="flex items-center gap-2">
                {discountApproval && discountApproval.percent === discountPercentStr && (
                  <Badge tone="success">
                    {t('pos.discount_approved_by')}: {discountApproval.by}
                  </Badge>
                )}
                <Input
                  id="pos-discount-percent"
                  className="h-9 w-24 text-center tabular-nums"
                  inputMode="decimal"
                  value={discountPct}
                  placeholder={t('pos.discount_percent')}
                  aria-label={t('pos.discount_percent')}
                  onChange={(e) => {
                    setDiscountPct(e.target.value.replace(/[^0-9.]/g, '').slice(0, 6));
                    setDiscountApproval(null);
                  }}
                />
              </div>
            </div>
          )}

          {/* 2D pack-serial capture (optional; EDA track & trace) */}
          {cart.length > 0 && (
            <div className="rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-3">
              <Label className="text-xs text-muted-text">{t('pos.serials_label')}</Label>
              <div className="mt-1 flex items-center gap-2">
                <Input
                  id="pos-serial-scan"
                  className="h-9 font-mono"
                  value={serialScan}
                  placeholder={t('pos.serials_placeholder')}
                  onChange={(e) => setSerialScan(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      void captureSerial();
                    }
                  }}
                />
              </div>
              {posSerials.length > 0 && (
                <div className="mt-2 space-y-1">
                  <p className="text-xs font-medium text-text-secondary">
                    {t('pos.serials_captured')}: {posSerials.length}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {posSerials.map((s) => (
                      <span
                        key={s}
                        className="inline-flex items-center gap-1 rounded-full bg-primary-50 px-2 py-0.5 font-mono text-xs text-primary-700"
                      >
                        {s}
                        <button
                          type="button"
                          className="text-text-subtle hover:text-danger"
                          onClick={() => setPosSerials((prev) => prev.filter((x) => x !== s))}
                        >
                          ✕
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}
              <p className="mt-1 text-xs text-text-subtle">{t('pos.serials_hint')}</p>
            </div>
          )}
        </aside>
      </div>

      {/* Totals + pay */}
      <footer className="pos-pay-bar flex items-center justify-between rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-4">
        <div className="text-sm text-muted-text">
          {t('pos.items_count')}: <span className="tabular-nums">{cart.length}</span>
        </div>
        <div className="flex items-center gap-4">
          <div className="text-end">
            {manualDiscount > 0 && (
              <div className="text-xs text-success">
                {t('pos.discount_amount')}: −{formatMoney(manualDiscount, currency)}
              </div>
            )}
            {effectiveRedeem > 0 && (
              <div className="text-xs text-success">
                {t('pos.redeem_discount')}: −{formatMoney(redeemDiscount, currency)}
              </div>
            )}
            <div className="text-xl font-bold text-text">
              {t('pos.total')}:{' '}
              <span className="tabular-nums">{formatMoney(netTotal, currency)}</span>
            </div>
            <div className="text-xs text-text-subtle">{t('pos.vat_inclusive')}</div>
          </div>
          <Button
            size="lg"
            disabled={
              cart.length === 0 ||
              hasInvalidQty ||
              hasUnlinkedRx ||
              hasInsufficientStock ||
              checkingPay
            }
            onClick={() => void openPay()}
          >
            {t('pos.pay')}
          </Button>
        </div>
      </footer>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-3">
        <div className="text-xs text-muted-text">{t('pos.ddi_hint')}</div>
        <Button
          size="sm"
          variant="outline"
          disabled={cart.length === 0 || ddiChecking}
          onClick={() => void runDdiCheck()}
        >
          {ddiChecking ? t('pos.ddi_checking') : t('pos.ddi_check')}
        </Button>
      </div>
      {ddiResult && (
        <div className="rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-text">{t('pos.ddi_status')}</span>
            <Badge
              tone={
                ddiResult.status === 'completed_no_approved_interactions' ? 'success' : 'warning'
              }
            >
              {t(
                (
                  {
                    dataset_unavailable: 'pos.ddi_dataset_unavailable',
                    check_failed_or_incomplete: 'pos.ddi_incomplete',
                    review_required: 'pos.ddi_review_required',
                    interaction_warning: 'pos.ddi_test_warning',
                    completed_no_approved_interactions: 'pos.ddi_no_approved',
                  } as Record<string, string>
                )[ddiResult.status] ?? 'pos.ddi_unknown',
              )}
            </Badge>
          </div>
          <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-text">
            <span>
              {t('pos.ddi_alerts')}: {ddiResult.alerts.length}
            </span>
            <span>
              {t('pos.ddi_test_warnings')}:{' '}
              {ddiResult.test_warnings.length + ddiResult.source_warnings.length}
            </span>
            <span>
              {t('pos.ddi_review')}: {ddiResult.review_required.length}
            </span>
            <span>
              {t('pos.ddi_unidentified')}: {ddiResult.unidentified.length}
            </span>
            {ddiAckToken && <Badge tone="success">{t('pos.ddi_acked_badge')}</Badge>}
            {(ddiResult.alerts.length > 0 ||
              ddiResult.unidentified.length > 0 ||
              ddiResult.review_required.length > 0 ||
              ddiResult.test_warnings.length > 0 ||
              ddiResult.source_warnings.length > 0) && (
              <Button size="sm" variant="outline" onClick={() => setDdiModalOpen(true)}>
                {t('pos.ddi_view_details')}
              </Button>
            )}
          </div>
        </div>
      )}

      {hasUnlinkedRx && (
        <p className="text-center text-xs text-danger">{t('pos.rx_missing_hint')}</p>
      )}
      <p className="text-center text-xs text-text-subtle">{t('pos.shortcuts')}</p>

      {ddiModalOpen && ddiResult && (
        <DdiConfirmModal
          branchId={branchId}
          result={ddiResult}
          medNamesById={Object.fromEntries(cart.map((line) => [line.medicationId, line.name]))}
          onCancel={() => {
            setDdiModalOpen(false);
            focusScan();
          }}
          onAcknowledged={(token) => {
            setDdiAckToken(token);
            setDdiModalOpen(false);
            setPayOpen(true);
          }}
        />
      )}

      {payOpen && (
        <PaymentModal
          branchId={branchId}
          cart={cart}
          clientTotal={netTotal}
          redeemPoints={effectiveRedeem}
          discountPercent={discountPercentStr}
          discountApproval={
            discountApproval && discountApproval.percent === discountPercentStr
              ? discountApproval
              : null
          }
          onApproval={setDiscountApproval}
          serials={posSerials}
          currency={currency}
          customerId={customer?.id ?? null}
          ddiAckToken={ddiAckToken}
          onClose={() => {
            setPayOpen(false);
            focusScan();
          }}
          workspace={workspace}
          onDone={(info) => {
            // Runs even if this tab was left while the sale was in flight.
            soldHere.current = true;
            markPosDraftSold(workspace, info.invoiceNumber);
            setTabDirty(workspaceHref, false);
            setPayOpen(false);
            setDone(info);
            setStockByMed({});
            qc.invalidateQueries({ queryKey: ['cash-current', branchId] }); // drawer summary moved
            // WAVE 2 / B18 — this sale IS the parked cart: mark it resumed and
            // link the invoice it became (the only way resumed_invoice_id is
            // ever set). If the link fails the sale still stands, so say so
            // instead of losing the parked row silently.
            if (resumedFrom) {
              const parked = resumedFrom;
              setResumedFrom(null);
              resumeParkedSale(parked.id, branchId, info.invoiceId)
                .then(() => qc.invalidateQueries({ queryKey: ['parked-sales', branchId] }))
                .catch((e) => {
                  // The cart was claimed at resume time, so E-PRK-001 here means
                  // another till closed the same held cart; the sale still stands.
                  qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
                  toast.error(
                    t(
                      e instanceof ApiRequestError && e.code === 'E-PRK-001'
                        ? 'parked.resumed_elsewhere'
                        : 'parked.link_failed',
                    ),
                  );
                });
            }
            void startPrintFlow(info);
          }}
          onStockError={() => {
            setPayOpen(false);
            const medIds = [...new Set(cart.map((l) => l.medicationId))];
            if (branchId && medIds.length > 0) {
              void getPosStock(branchId, medIds)
                .then((fresh) => {
                  setStockByMed((prev) => mergeStockMap(prev, branchId, fresh));
                })
                .catch(() => {});
            }
            focusScan();
          }}
        />
      )}

      {parkOpen && (
        <ParkSaleModal
          branchId={branchId}
          lines={parkCartLines()}
          customer={
            customer ? { id: customer.id, name: customer.name, phone: customer.phone } : null
          }
          expectedTotal={netTotal.toFixed(2)}
          currency={currency}
          onClose={() => {
            setParkOpen(false);
            focusScan();
          }}
          onParked={() => {
            setParkOpen(false);
            newSale();
            qc.invalidateQueries({ queryKey: ['parked-sales', branchId] });
          }}
        />
      )}

      {parkedOpen && (
        <ParkedSalesModal
          branchId={branchId}
          currency={currency}
          activeId={resumedFrom?.id ?? null}
          hasCart={cart.length > 0}
          onClose={() => {
            setParkedOpen(false);
            focusScan();
          }}
          onResume={resumeParked}
          onRequeued={(row) => setResumedFrom((cur) => (cur?.id === row.id ? null : cur))}
        />
      )}

      {askOpen && <PosAskModal branchId={branchId} onClose={() => setAskOpen(false)} />}
      {rxPickerFor !== null && cart[rxPickerFor] && (
        <PrescriptionPickerModal
          branchId={branchId}
          medicationId={cart[rxPickerFor].medicationId}
          medName={cart[rxPickerFor].name}
          customerId={customer?.id ?? null}
          onPick={(itemId, remainingHint) => {
            setCart((prev) =>
              prev.map((l, idx) =>
                idx === rxPickerFor
                  ? { ...l, prescriptionItemId: itemId, prescriptionRemainingHint: remainingHint }
                  : l,
              ),
            );
            setRxPickerFor(null);
            focusScan();
          }}
          onClose={() => {
            setRxPickerFor(null);
            focusScan();
          }}
        />
      )}

      {done && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4">
          <div className="w-full max-w-md rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-8 text-center shadow-xl">
            <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-success-soft-strong text-2xl">
              ✓
            </div>
            <h2 className="mb-2 text-xl font-bold text-text">{t('pos.sale_done')}</h2>
            <p className="mb-1 text-sm text-text-secondary">
              {t('pos.invoice_no')}: <span className="font-mono">{done.invoiceNumber}</span>
            </p>
            {done.pointsRedeemed > 0 && (
              <p className="mb-1 text-xs text-success">
                {t('pos.redeem_discount')}: −{formatMoney(done.discountAmount, done.currency)} (
                {done.pointsRedeemed} {t('customers.points')})
              </p>
            )}
            <p className="mb-1 text-lg font-semibold text-text">
              {t('pos.total')}:{' '}
              <span className="tabular-nums">{formatMoney(done.total, done.currency)}</span>
            </p>
            {Number(done.taxAmount) > 0 && (
              <p className="mb-1 text-xs text-muted-text">
                {t('pos.vat_included')}:{' '}
                <span className="tabular-nums">{formatMoney(done.taxAmount, done.currency)}</span>
              </p>
            )}
            {done.change !== null && (
              <p className="mb-3 text-lg text-primary-700">
                {t('pos.change')}:{' '}
                <span className="tabular-nums font-bold">
                  {formatMoney(done.change, done.currency)}
                </span>
              </p>
            )}
            {done.pointsEarned !== null && done.pointsEarned > 0 && (
              <p className="mb-3 text-sm text-success">
                ★ {t('pos.points_earned')}:{' '}
                <span className="tabular-nums font-bold">{done.pointsEarned}</span>
              </p>
            )}

            {/* Receipt print status (M9) */}
            <p className="mb-4 min-h-5 text-sm">
              {printState === 'printing' && (
                <span className="text-muted-text">{t('pos.printing')}</span>
              )}
              {printState === 'ok' && <span className="text-success">✓ {t('pos.printed_ok')}</span>}
              {printState === 'unconfigured' && (
                <span className="text-muted-text">{t('pos.printer_missing')}</span>
              )}
              {printState === 'paper' && (
                <span className="text-muted-text">{t('pos.paper_browser')}</span>
              )}
              {printState === 'failed' && (
                <span className="text-danger">{t('pos.print_failed')}</span>
              )}
            </p>
            <div className="mb-3 flex justify-center gap-2">
              {receiptData?.thermal_ready && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={printState === 'printing'}
                  onClick={() => void thermalPrint(done.invoiceId, { open_drawer: false })}
                >
                  {t('pos.reprint')}
                </Button>
              )}
              <Button variant="outline" size="sm" onClick={() => void browserPrint()}>
                {t('pos.print_browser')}
              </Button>
            </div>
            <Button size="lg" onClick={newSale}>
              {t('pos.new_sale')}
            </Button>
          </div>
        </div>
      )}

      {receiptData && <PrintableReceipt receipt={receiptData} />}
    </div>
  );
}

// --------------------------- printable receipt (M9) ---------------------------

/**
 * Browser-print fallback: hidden on screen, the only visible element in print
 * media (globals.css). Renders the SAME composed receipt the thermal path
 * prints, so the two outputs cannot drift. The QR symbol is thermal-only.
 */
function PrintableReceipt({ receipt }: { receipt: InvoiceReceipt }) {
  const width = receipt.paper_size === '80mm' ? 'max-w-[300px]' : 'max-w-[420px]';
  return (
    <div
      className={`receipt-print mx-auto ${width} bg-print-bg p-4 text-center text-sm text-print-ink`}
    >
      <Image
        src="/brand/pharmaos-mark-mono.svg"
        alt="PharmaOS"
        width={48}
        height={48}
        className="mx-auto mb-2"
        unoptimized
      />
      <p className="text-lg font-extrabold">{receipt.pharmacy_name}</p>
      <p>{receipt.branch_name}</p>
      {receipt.address && <p>{receipt.address}</p>}
      {receipt.phone && (
        <p>
          {t('receipt.phone')}: <span className="tabular-nums">{receipt.phone}</span>
        </p>
      )}
      {receipt.license_number && (
        <p>
          {t('receipt.license')}: {receipt.license_number}
        </p>
      )}
      {receipt.tax_registration_no && (
        <p>
          {t('receipt.tax_no')}: {receipt.tax_registration_no}
        </p>
      )}
      <hr className="my-2 border-dashed border-print-ink" />
      <div className="flex justify-between text-xs">
        <span>
          {t('receipt.invoice')}: <span className="font-mono">{receipt.invoice_number}</span>
        </span>
        <span className="tabular-nums">{receipt.created_at_display}</span>
      </div>
      <hr className="my-2 border-dashed border-print-ink" />
      <table className="w-full text-xs">
        <tbody>
          {receipt.lines.map((line, i) => (
            <tr key={i}>
              <td className="py-0.5 text-start">
                {line.name}
                <span className="text-[10px] text-text-secondary">
                  {' '}
                  ({Number(line.quantity)} × {line.unit_name})
                </span>
              </td>
              <td className="py-0.5 text-end tabular-nums">{line.line_total}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <hr className="my-2 border-dashed border-print-ink" />
      <div className="space-y-0.5 text-xs">
        <div className="flex justify-between">
          <span>{t('receipt.subtotal')}</span>
          <span className="tabular-nums">
            {receipt.subtotal} {receipt.currency_symbol}
          </span>
        </div>
        {Number(receipt.discount) > 0 && (
          <div className="flex justify-between">
            <span>{t('receipt.discount')}</span>
            <span className="tabular-nums">
              {receipt.discount} {receipt.currency_symbol}
            </span>
          </div>
        )}
        {Number(receipt.tax) > 0 && (
          <div className="flex justify-between">
            <span>{t('receipt.tax')}</span>
            <span className="tabular-nums">
              {receipt.tax} {receipt.currency_symbol}
            </span>
          </div>
        )}
        <div className="flex justify-between text-sm font-extrabold">
          <span>{t('receipt.total')}</span>
          <span className="tabular-nums">
            {receipt.total} {receipt.currency_symbol}
          </span>
        </div>
        <div className="flex justify-between">
          <span>{t('receipt.payment')}</span>
          <span>{receipt.payment_method_display}</span>
        </div>
        {(receipt.payments ?? []).length > 1 &&
          (receipt.payments ?? []).map((line) => (
            <div key={line.method} className="flex justify-between ps-3 text-xs">
              <span>{line.display}</span>
              <span className="tabular-nums">
                {line.amount} {receipt.currency_symbol}
              </span>
            </div>
          ))}
        {receipt.tendered_amount !== null && (
          <div className="flex justify-between">
            <span>{t('receipt.tendered')}</span>
            <span className="tabular-nums">
              {receipt.tendered_amount} {receipt.currency_symbol}
            </span>
          </div>
        )}
        {receipt.change_amount !== null && (
          <div className="flex justify-between">
            <span>{t('receipt.change')}</span>
            <span className="tabular-nums">
              {receipt.change_amount} {receipt.currency_symbol}
            </span>
          </div>
        )}
      </div>
      {receipt.show_pharmacist_signature && (
        <div className="mt-6">
          <p>{'.'.repeat(24)}</p>
          <p className="text-xs">{t('receipt.signature')}</p>
        </div>
      )}
      <p className="mt-4">{receipt.thank_you_message}</p>
      {receipt.return_policy && <p className="mt-1 text-[10px]">{receipt.return_policy}</p>}
    </div>
  );
}

// ------------------------------ customer picker (M5) ------------------------------

function CustomerPicker({
  customer,
  onPick,
  onClear,
}: {
  customer: CustomerSummary | null;
  onPick: (c: CustomerSummary) => void;
  onClear: () => void;
}) {
  const [term, setTerm] = useState('');
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(0);
  const debouncedTerm = useDebouncedValue(term);
  const searchQuery = useQuery({
    queryKey: ['pos-customer-search', debouncedTerm],
    queryFn: () => listCustomers({ search: debouncedTerm, activeOnly: true }),
    enabled: open && term.trim().length >= 2,
  });
  const results = searchQuery.data ?? [];

  if (customer) {
    return (
      <div className="pos-side-card pos-customer-card flex items-center justify-between rounded-[var(--radius-lg)] border border-primary-200 bg-primary-50/60 p-3">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="font-semibold text-text">{customer.name}</span>
          {customer.phone && <span className="text-muted-text">{customer.phone}</span>}
          <Badge tone="primary">
            {t('customers.points')}: {customer.loyalty_points}
          </Badge>
        </div>
        <Button size="sm" variant="ghost" onClick={onClear}>
          {t('pos.clear_customer')}
        </Button>
      </div>
    );
  }

  return (
    <div className="pos-side-card pos-customer-card rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-3">
      <Label className="text-xs text-muted-text">{t('pos.customer')}</Label>
      <div className="relative mt-1">
        <Input
          value={term}
          onChange={(e) => {
            setTerm(e.target.value);
            setOpen(true);
            setHighlight(0);
          }}
          onKeyDown={(e) => {
            // Arrow/Enter navigation for the results dropdown — same contract
            // as the scan-results list, so the picker never needs a mouse.
            if (!open || results.length === 0) return;
            if (e.key === 'ArrowDown') {
              e.preventDefault();
              setHighlight((h) => Math.min(h + 1, results.length - 1));
            } else if (e.key === 'ArrowUp') {
              e.preventDefault();
              setHighlight((h) => Math.max(h - 1, 0));
            } else if (e.key === 'Enter') {
              e.preventDefault();
              const c = results[highlight];
              if (c) {
                onPick(c);
                setTerm('');
                setOpen(false);
                setHighlight(0);
              }
            } else if (e.key === 'Escape') {
              setOpen(false);
            }
          }}
          id="pos-customer-search"
          placeholder={t('pos.search_customer')}
        />
        {open && term.trim().length >= 2 && results.length > 0 && (
          <div className="absolute z-10 mt-1 max-h-48 w-full overflow-y-auto rounded-[var(--radius-md)] border border-border bg-surface-elevated shadow-lg">
            {results.map((c, i) => (
              <button
                key={c.id}
                type="button"
                className={`flex w-full items-center justify-between px-3 py-2 text-start text-sm ${
                  i === highlight ? 'bg-primary-50 text-primary-700' : 'hover:bg-primary-50'
                }`}
                onMouseEnter={() => setHighlight(i)}
                onClick={() => {
                  onPick(c);
                  setTerm('');
                  setOpen(false);
                }}
              >
                <span className="text-text">{c.name}</span>
                <span className="text-xs text-text-subtle">{c.phone ?? ''}</span>
              </button>
            ))}
          </div>
        )}
      </div>
      <p className="mt-1 text-xs text-text-subtle">{t('pos.walk_in_hint')}</p>
    </div>
  );
}

// ------------------------------ payment modal ------------------------------

function PaymentModal({
  workspace,
  branchId,
  cart,
  clientTotal,
  redeemPoints,
  discountPercent,
  discountApproval,
  onApproval,
  serials,
  currency,
  customerId,
  ddiAckToken,
  onClose,
  onDone,
  onStockError,
}: {
  workspace: string;
  branchId: string;
  cart: CartLine[];
  clientTotal: number;
  redeemPoints: number;
  discountPercent: string | null;
  discountApproval: { token: string; percent: string; by: string } | null;
  onApproval: (a: { token: string; percent: string; by: string }) => void;
  serials: string[];
  currency: string;
  customerId: string | null;
  ddiAckToken: string | null;
  onClose: () => void;
  onDone: (info: DoneInfo) => void;
  onStockError: () => void;
}) {
  const [method, setMethod] = useState<'cash' | 'card' | 'mixed' | 'credit' | 'store_credit'>(
    'cash',
  );
  const [tendered, setTendered] = useState('');
  // WAVE 2 split tender: cash portion typed here; the card line is "the rest",
  // computed by the server from ITS total (never by this client).
  const [splitCash, setSplitCash] = useState('');
  // WAVE 2 / D-03: what the rest of a split goes on — card, or (with a customer
  // attached) the customer's account. The server enforces customer + credit limit.
  const [splitRest, setSplitRest] = useState<'card' | 'credit'>('card');
  // WAVE 2 / D-04: spend the customer's store credit first (up to the total); any
  // remainder goes on this method. The server is the authority on the balance.
  const [scRest, setScRest] = useState<'cash' | 'card' | 'credit'>('cash');
  const storeCreditQuery = useQuery({
    queryKey: ['store-credit', customerId],
    queryFn: () => getStoreCredit(customerId ?? ''),
    enabled: !!customerId,
  });
  const scBalance = Number(storeCreditQuery.data?.balance ?? 0);
  const scUse = Math.min(scBalance, clientTotal);
  const scRemainder = Math.round((clientTotal - scUse) * 100) / 100;

  // WAVE 2 / D-05: the server answers E-DSC-001/002 when this discount needs (a
  // fresh) manager approval -> ask for it, then re-send the sale with the token.
  const [approvalOpen, setApprovalOpen] = useState(false);

  const saleMut = useMutation({
    mutationFn: (approvalToken?: string) => {
      const token = approvalToken ?? discountApproval?.token;
      const sale = {
        branch_id: branchId,
        lines: cart.map((l) => ({
          medication_id: l.medicationId,
          packaging_id: l.packagingId,
          quantity: formatQty(Number(l.qty)),
          ...(l.prescriptionItemId ? { prescription_item_id: l.prescriptionItemId } : {}),
        })),
        ...(method === 'mixed'
          ? {
              payments: [
                { method: 'cash' as const, amount: String(splitCashNum) },
                { method: splitRest },
              ],
            }
          : method === 'credit'
            ? { payments: [{ method: 'credit' as const }] }
            : method === 'store_credit'
              ? {
                  payments: [
                    { method: 'store_credit' as const, amount: String(scUse) },
                    ...(scRemainder > 0 ? [{ method: scRest }] : []),
                  ],
                }
              : { payment_method: method }),
        // M10 — persist the customer cash math on the invoice (cash portion only).
        ...((method === 'cash' ||
          method === 'mixed' ||
          (method === 'store_credit' && scRemainder > 0 && scRest === 'cash')) &&
        tendered
          ? { tendered: String(Number(tendered)) }
          : {}),
        // M5 — attach the customer for loyalty accrual + purchase history.
        ...(customerId ? { customer_id: customerId } : {}),
        // M5 (C3) — redeem loyalty points as a discount (needs a customer).
        ...(customerId && redeemPoints > 0 ? { redeem_points: redeemPoints } : {}),
        // M3 (C2) — scanned 2D pack serials for track & trace.
        ...(serials.length > 0 ? { serials } : {}),
        // DDI-M5 — single-use acknowledgment token bound to check_hash.
        ...(ddiAckToken ? { ddi_ack_token: ddiAckToken } : {}),
        // WAVE 2 / D-05 — manual discount (+ the manager's single-use token, if any).
        ...(discountPercent ? { discount_percent: discountPercent } : {}),
        ...(discountPercent && token ? { discount_approval_token: token } : {}),
      };
      // WAVE 1 (R-04): same sale re-submitted (timeout / double click) reuses the key,
      // so the server returns the invoice it already created instead of a duplicate.
      return createPosSale({ ...sale, idempotency_key: saleIdempotencyKey(workspace, sale) });
    },
    onSuccess: (result: PosSaleResult) => {
      clearSaleIdempotencyKey(workspace);
      // Server change_amount is authoritative (M10); fall back to local math.
      const change =
        method === 'cash'
          ? (result.change_amount ?? (Number(tendered) - Number(result.total)).toFixed(2))
          : method === 'mixed' || method === 'store_credit'
            ? result.change_amount
            : null; // card / credit: exact, no change
      onDone({
        invoiceId: result.invoice_id,
        invoiceNumber: result.invoice_number,
        total: result.total,
        currency: result.currency_code,
        change,
        paymentMethod: method,
        pointsEarned: result.points_earned,
        pointsRedeemed: result.points_redeemed,
        discountAmount: result.discount_amount,
        taxAmount: result.tax_amount,
      });
    },
    onError: (e) => {
      const code = errCode(e);
      if ((code === 'E-DSC-001' || code === 'E-DSC-002') && discountPercent) {
        if (code === 'E-DSC-002') toast.error(t(`errors.${code}`));
        setApprovalOpen(true);
        return;
      }
      toast.error(t(`errors.${code}`));
      if (code === 'E-STK-001' || code === 'E-STK-002') {
        onStockError();
      }
    },
  });

  const tenderedNum = Number(tendered);
  const splitCashNum = Number(splitCash);
  const splitInvalid =
    method === 'mixed' &&
    (!Number.isFinite(splitCashNum) || splitCashNum <= 0 || splitCashNum >= clientTotal);
  // Cash tendered is checked against the cash portion only (a card tender is exact).
  const scCashRest = method === 'store_credit' && scRemainder > 0 && scRest === 'cash';
  const cashDue = method === 'mixed' ? splitCashNum : scCashRest ? scRemainder : clientTotal;
  const cashShort =
    method === 'cash' && (!Number.isFinite(tenderedNum) || tenderedNum < clientTotal);
  const splitTenderedShort =
    (method === 'mixed' || scCashRest) &&
    tendered !== '' &&
    (!Number.isFinite(tenderedNum) || tenderedNum < cashDue);
  const change =
    method === 'cash' && !cashShort
      ? tenderedNum - clientTotal
      : (method === 'mixed' || scCashRest) &&
          tendered !== '' &&
          !splitInvalid &&
          !splitTenderedShort
        ? tenderedNum - cashDue
        : null;
  const blocked = cashShort || splitInvalid || splitTenderedShort;

  return (
    <>
      <Modal open onClose={onClose} title={t('pos.payment')}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (!blocked && !saleMut.isPending) saleMut.mutate(undefined);
          }}
        >
          <p className="text-center text-2xl font-bold text-text">
            <span className="tabular-nums">{formatMoney(clientTotal, currency)}</span>
          </p>

          <div className="space-y-1.5">
            <Label>{t('pos.method')}</Label>
            <div className="flex gap-2">
              <Button
                type="button"
                variant={method === 'cash' ? 'primary' : 'outline'}
                onClick={() => setMethod('cash')}
              >
                {t('pos.cash')}
              </Button>
              <Button
                type="button"
                variant={method === 'card' ? 'primary' : 'outline'}
                onClick={() => setMethod('card')}
              >
                {t('pos.card')}
              </Button>
              <Button
                type="button"
                variant={method === 'mixed' ? 'primary' : 'outline'}
                onClick={() => setMethod('mixed')}
              >
                {t('pos.split')}
              </Button>
              {customerId && scBalance > 0 && (
                <Button
                  type="button"
                  variant={method === 'store_credit' ? 'primary' : 'outline'}
                  onClick={() => setMethod('store_credit')}
                >
                  {t('pos.store_credit')}
                </Button>
              )}
              {customerId && (
                <Button
                  type="button"
                  variant={method === 'credit' ? 'primary' : 'outline'}
                  onClick={() => setMethod('credit')}
                >
                  {t('pos.credit')}
                </Button>
              )}
            </div>
          </div>

          {method === 'mixed' && (
            <div className="space-y-3">
              <div className="space-y-1.5">
                <Label>{t('pos.split_cash_amount')}</Label>
                <Input
                  inputMode="decimal"
                  value={splitCash}
                  onChange={(e) => setSplitCash(e.target.value)}
                  autoFocus
                  className="h-12 text-center text-lg tabular-nums"
                />
                {splitCash !== '' && splitInvalid && (
                  <p className="text-sm text-danger">{t('pos.split_invalid')}</p>
                )}
                {customerId && (
                  <div className="flex items-center gap-2 text-sm text-text-secondary">
                    <span>{t('pos.split_rest_on')}</span>
                    <Button
                      type="button"
                      size="sm"
                      variant={splitRest === 'card' ? 'primary' : 'outline'}
                      onClick={() => setSplitRest('card')}
                    >
                      {t('pos.card')}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={splitRest === 'credit' ? 'primary' : 'outline'}
                      onClick={() => setSplitRest('credit')}
                    >
                      {t('pos.credit')}
                    </Button>
                  </div>
                )}
                {!splitInvalid && splitCash !== '' && (
                  <p className="text-sm text-text-secondary">
                    {splitRest === 'credit' ? t('pos.split_credit_rest') : t('pos.split_card_rest')}
                    :{' '}
                    <span className="tabular-nums font-bold">
                      {formatMoney(clientTotal - splitCashNum, currency)}
                    </span>
                  </p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label>{t('pos.split_tendered')}</Label>
                <Input
                  inputMode="decimal"
                  value={tendered}
                  onChange={(e) => setTendered(e.target.value)}
                  className="h-10 text-center tabular-nums"
                />
                {change !== null && (
                  <p className="text-sm text-primary-700">
                    {t('pos.change')}:{' '}
                    <span className="tabular-nums font-bold">{formatMoney(change, currency)}</span>
                  </p>
                )}
                {splitTenderedShort && (
                  <p className="text-sm text-danger">{t('pos.insufficient_cash')}</p>
                )}
              </div>
            </div>
          )}

          {method === 'store_credit' && (
            <div className="space-y-3">
              <p className="text-sm text-text-secondary">
                {t('pos.store_credit_use')}:{' '}
                <span className="font-bold tabular-nums">{formatMoney(scUse, currency)}</span>
                {' / '}
                {t('pos.store_credit_balance')}:{' '}
                <span className="tabular-nums">{formatMoney(scBalance, currency)}</span>
              </p>
              {scRemainder > 0 && (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center gap-2 text-sm text-text-secondary">
                    <span>
                      {t('pos.split_rest_on')} ({formatMoney(scRemainder, currency)})
                    </span>
                    {(['cash', 'card', 'credit'] as const).map((m) => (
                      <Button
                        key={m}
                        type="button"
                        size="sm"
                        variant={scRest === m ? 'primary' : 'outline'}
                        onClick={() => setScRest(m)}
                      >
                        {t(`pos.${m}`)}
                      </Button>
                    ))}
                  </div>
                  {scRest === 'cash' && (
                    <div className="space-y-1.5">
                      <Label>{t('pos.split_tendered')}</Label>
                      <Input
                        inputMode="decimal"
                        value={tendered}
                        onChange={(e) => setTendered(e.target.value)}
                        className="h-10 text-center tabular-nums"
                      />
                      {change !== null && (
                        <p className="text-sm text-primary-700">
                          {t('pos.change')}:{' '}
                          <span className="tabular-nums font-bold">
                            {formatMoney(change, currency)}
                          </span>
                        </p>
                      )}
                      {splitTenderedShort && (
                        <p className="text-sm text-danger">{t('pos.insufficient_cash')}</p>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {method === 'credit' && (
            <p className="rounded bg-warning-soft p-3 text-sm text-warning-text">
              {t('pos.credit_note')}
            </p>
          )}

          {method === 'cash' && (
            <div className="space-y-1.5">
              <Label>{t('pos.tendered')}</Label>
              <Input
                inputMode="decimal"
                value={tendered}
                onChange={(e) => setTendered(e.target.value)}
                autoFocus
                className="h-12 text-center text-lg tabular-nums"
              />
              {change !== null && (
                <p className="text-sm text-primary-700">
                  {t('pos.change')}:{' '}
                  <span className="tabular-nums font-bold">{formatMoney(change, currency)}</span>
                </p>
              )}
              {cashShort && tendered !== '' && (
                <p className="text-sm text-danger">{t('pos.insufficient_cash')}</p>
              )}
            </div>
          )}

          <div className="flex justify-end gap-2 border-t border-border pt-4">
            <Button type="button" variant="outline" onClick={onClose}>
              {t('users.cancel')}
            </Button>
            <Button type="submit" disabled={blocked || saleMut.isPending}>
              {saleMut.isPending ? t('pos.completing') : t('pos.complete_sale')}
            </Button>
          </div>
        </form>
      </Modal>
      {approvalOpen && discountPercent && (
        <DiscountApprovalModal
          branchId={branchId}
          percent={discountPercent}
          onCancel={() => setApprovalOpen(false)}
          onApproved={(token, by) => {
            setApprovalOpen(false);
            onApproval({ token, percent: discountPercent, by });
            saleMut.mutate(token); // the approval is for exactly this sale: send it now
          }}
        />
      )}
    </>
  );
}

// ------------------------------ prescription picker (P2-M8) ------------------------------

/**
 * Two-step picker: (1) an open prescription for this branch/customer, then
 * (2) the ONE item within it that matches the scanned medication and still
 * has remaining quantity. Only pending/partially_fulfilled prescriptions are
 * listed — cancelled/expired/fulfilled ones can never receive a new dispense
 * (sales_service enforces this server-side regardless; this is a UX filter).
 */
function PrescriptionPickerModal({
  branchId,
  medicationId,
  medName,
  customerId,
  onPick,
  onClose,
}: {
  branchId: string;
  medicationId: string;
  medName: string;
  customerId: string | null;
  onPick: (itemId: string, remainingHint: string) => void;
  onClose: () => void;
}) {
  const [openId, setOpenId] = useState<string | null>(null);

  const listQuery = useQuery({
    queryKey: ['pos-rx-open', branchId, customerId],
    queryFn: () => listPrescriptions(branchId, customerId ? { customerId } : {}),
    enabled: !!branchId,
  });
  const openPrescriptions = (listQuery.data ?? []).filter(
    (p) => p.status === 'pending' || p.status === 'partially_fulfilled',
  );

  const detailQuery = useQuery({
    queryKey: ['prescription', openId],
    queryFn: () => getPrescription(openId as string),
    enabled: !!openId,
  });

  return (
    <Modal
      open
      onClose={onClose}
      title={t('pos.rx_picker_title')}
      className="max-h-[80vh] max-w-lg overflow-y-auto"
    >
      <p className="mb-3 text-sm text-text-secondary">
        {t('pos.rx_for_item')}: <span className="font-semibold text-text">{medName}</span>
      </p>

      {!openId ? (
        listQuery.isLoading ? (
          <div className="flex justify-center py-8">
            <Spinner />
          </div>
        ) : openPrescriptions.length === 0 ? (
          <p className="py-6 text-center text-sm text-muted-text">{t('pos.rx_none_open')}</p>
        ) : (
          <div className="space-y-1">
            {openPrescriptions.map((p) => (
              <button
                key={p.id}
                type="button"
                className="flex w-full items-center justify-between rounded-[var(--radius-md)] border border-border px-3 py-2 text-start text-sm hover:bg-primary-50"
                onClick={() => setOpenId(p.id)}
              >
                <span className="font-medium text-text">{p.doctor_name}</span>
                <span className="flex items-center gap-2 text-xs text-muted-text">
                  {p.prescription_date}
                  <Badge tone={RX_STATUS_TONE[p.status] ?? 'neutral'}>
                    {t(`prescriptions.status_${p.status}`)}
                  </Badge>
                </span>
              </button>
            ))}
          </div>
        )
      ) : (
        <div className="space-y-3">
          <Button size="sm" variant="ghost" onClick={() => setOpenId(null)}>
            ← {t('pos.rx_back')}
          </Button>
          {detailQuery.isLoading || !detailQuery.data ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : (
            <div className="space-y-2">
              {detailQuery.data.items.map((item) => {
                const matches = item.medication_id === medicationId;
                const remaining = Number(item.remaining_qty_smallest);
                const selectable = matches && remaining > 0;
                return (
                  <div
                    key={item.id}
                    className={`flex items-center justify-between rounded-[var(--radius-md)] border px-3 py-2 text-sm ${
                      selectable
                        ? 'border-primary-200 bg-primary-50/40'
                        : 'border-border opacity-60'
                    }`}
                  >
                    <div>
                      <div className="font-medium text-text">
                        {item.trade_name_ar ?? item.trade_name}
                      </div>
                      <div className="text-xs text-muted-text">
                        {t('prescriptions.prescribed')}: {item.prescribed_qty}{' '}
                        {item.packaging_name_ar} · {t('prescriptions.remaining')}:{' '}
                        {item.remaining_qty_smallest}
                      </div>
                    </div>
                    {selectable ? (
                      <Button
                        size="sm"
                        onClick={() => onPick(item.id, item.remaining_qty_smallest)}
                      >
                        {t('pos.rx_select')}
                      </Button>
                    ) : (
                      <span className="text-xs text-text-subtle">
                        {matches ? t('pos.rx_fulfilled') : t('pos.rx_no_match')}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

// ---------------- POS: customer asked for an unavailable item ----------------

function PosAskModal({ branchId, onClose }: { branchId: string; onClose: () => void }) {
  const [name, setName] = useState('');
  const [qty, setQty] = useState('1');
  const [phone, setPhone] = useState('');

  const mut = useMutation({
    mutationFn: () =>
      createShortage({
        branchId,
        kind: 'market',
        source: 'customer_request',
        nameText: name.trim(),
        qtyNeeded: qty.trim() || '1',
        customerPhone: phone.trim() || undefined,
      }),
    onSuccess: () => {
      toast.success(t('shortages.added'));
      onClose();
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  return (
    <Modal open onClose={onClose} title={t('shortages.pos_title')}>
      <div className="space-y-3">
        <div className="space-y-1">
          <Label>{t('shortages.pos_name')}</Label>
          <Input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t('shortages.pos_name')}
          />
        </div>
        <div className="space-y-1">
          <Label>{t('shortages.pos_qty')}</Label>
          <Input
            className="w-28 tabular-nums"
            inputMode="decimal"
            value={qty}
            onChange={(e) => setQty(e.target.value)}
          />
        </div>
        <div className="space-y-1">
          <Label>{t('shortages.pos_phone')}</Label>
          <Input value={phone} onChange={(e) => setPhone(e.target.value)} />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>
            {t('common.close')}
          </Button>
          <Button disabled={!name.trim() || mut.isPending} onClick={() => mut.mutate()}>
            {t('common.ok')}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

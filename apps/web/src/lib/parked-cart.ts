/**
 * Parked-sale cart serialisation (WAVE 2 / B18).
 *
 * The parked cart is stored exactly as the POS built it, so resuming is "give me
 * that cart back" instead of asking the cashier to ring the items again. That
 * promise only holds if the two directions agree, so both live here as pure
 * functions and are covered by a test: the round trip must preserve every field
 * the POS needs (unit levels, prices, prescription links), and a malformed line
 * must be dropped rather than half-restored into a live cart.
 */

import type { ParkedSaleCartLine } from './api';

/** The POS cart line, structurally (pos/page.tsx owns the concrete type). */
export interface PosCartLineLike {
  medicationId: string;
  name: string;
  shelfLocation: string | null;
  levels: Array<{
    id: string;
    level: number;
    name_ar: string;
    selling_price: string;
    is_default_sale: boolean;
    smallest_unit_factor?: string | null;
  }>;
  packagingId: string;
  unitName: string;
  unitPrice: string;
  qty: string;
  requiresPrescription: boolean;
  controlled: boolean;
  prescriptionItemId: string | null;
  prescriptionRemainingHint: string | null;
}

/** A quantity as the API wants it: a plain decimal string, never "1.0" or "".
 * A line that cannot produce one is parked as 0, which the server refuses
 * (E-PRK-002) instead of storing a cart that cannot be resumed. */
function quantityOf(raw: string): string {
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? String(Number(value.toFixed(3))) : '0';
}

/** POS cart -> the payload the server stores. */
export function toParkedLines(cart: PosCartLineLike[]): ParkedSaleCartLine[] {
  return cart.map((line) => ({
    medicationId: line.medicationId,
    packagingId: line.packagingId,
    quantity: quantityOf(line.qty),
    name: line.name,
    shelfLocation: line.shelfLocation,
    levels: line.levels,
    unitName: line.unitName,
    unitPrice: line.unitPrice,
    requiresPrescription: line.requiresPrescription,
    controlled: line.controlled,
    prescriptionItemId: line.prescriptionItemId,
    prescriptionRemainingHint: line.prescriptionRemainingHint,
  }));
}

/** The stored payload -> POS cart lines, dropping anything unusable. */
export function fromParkedLines(lines: ParkedSaleCartLine[] | undefined): PosCartLineLike[] {
  return (lines ?? [])
    .filter((line) => !!line && !!line.medicationId && !!line.packagingId)
    .map((line) => ({
      medicationId: line.medicationId,
      packagingId: line.packagingId,
      name: line.name ?? '',
      shelfLocation: line.shelfLocation ?? null,
      levels: line.levels ?? [],
      unitName: line.unitName ?? '',
      unitPrice: line.unitPrice ?? '0',
      qty: quantityOf(String(line.quantity ?? '')),
      requiresPrescription: !!line.requiresPrescription,
      controlled: !!line.controlled,
      prescriptionItemId: line.prescriptionItemId ?? null,
      prescriptionRemainingHint: line.prescriptionRemainingHint ?? null,
    }));
}

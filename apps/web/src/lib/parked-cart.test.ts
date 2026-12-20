import { describe, expect, it } from 'vitest';

import type { ParkedSaleCartLine } from './api';
import { fromParkedLines, type PosCartLineLike, toParkedLines } from './parked-cart';

const line: PosCartLineLike = {
  medicationId: 'm1',
  name: 'بنادول إكسترا',
  shelfLocation: 'A1',
  levels: [
    {
      id: 'm1-box',
      level: 1,
      name_ar: 'علبة',
      selling_price: '45.00',
      is_default_sale: true,
      smallest_unit_factor: '1',
    },
  ],
  packagingId: 'm1-box',
  unitName: 'علبة',
  unitPrice: '45.00',
  qty: '2',
  requiresPrescription: false,
  controlled: false,
  prescriptionItemId: null,
  prescriptionRemainingHint: null,
};

describe('parked cart round trip', () => {
  it('keeps every field the POS needs to resume the cart', () => {
    const [stored] = toParkedLines([line]);
    expect(stored).toBeDefined();
    expect(stored?.quantity).toBe('2');
    const [restored] = fromParkedLines([stored as ParkedSaleCartLine]);
    expect(restored).toEqual(line);
  });

  it('normalises the quantity to a plain decimal string', () => {
    const [stored] = toParkedLines([{ ...line, qty: '1.500' }]);
    expect(stored?.quantity).toBe('1.5');
  });

  it('parks an unusable quantity as 0 so the server refuses the cart', () => {
    expect(toParkedLines([{ ...line, qty: 'abc' }])[0]?.quantity).toBe('0');
    expect(toParkedLines([{ ...line, qty: '-2' }])[0]?.quantity).toBe('0');
    expect(toParkedLines([{ ...line, qty: '' }])[0]?.quantity).toBe('0');
  });

  it('drops lines that lost their identity instead of half-restoring them', () => {
    const broken = [
      { ...toParkedLines([line])[0], medicationId: '' },
      { ...toParkedLines([line])[0], packagingId: '' },
    ] as ParkedSaleCartLine[];
    expect(fromParkedLines(broken)).toEqual([]);
    expect(fromParkedLines(undefined)).toEqual([]);
  });

  it('fills the display defaults a cart stored by an older build may lack', () => {
    const sparse: ParkedSaleCartLine = {
      medicationId: 'm9',
      packagingId: 'm9-box',
      quantity: '3',
    };
    const [restored] = fromParkedLines([sparse]);
    expect(restored).toMatchObject({
      medicationId: 'm9',
      packagingId: 'm9-box',
      qty: '3',
      name: '',
      shelfLocation: null,
      levels: [],
      unitPrice: '0',
      prescriptionItemId: null,
    });
  });
});

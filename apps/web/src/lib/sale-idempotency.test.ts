import { beforeEach, describe, expect, it } from 'vitest';

import { clearSaleIdempotencyKey, SALE_KEY_TTL_MS, saleIdempotencyKey } from './sale-idempotency';

let n = 0;
const newId = () => `key-${String(++n).padStart(8, '0')}`;

describe('saleIdempotencyKey', () => {
  beforeEach(() => {
    clearSaleIdempotencyKey();
    n = 0;
  });

  it('reuses the key for an identical sale (retry / double click)', () => {
    const sale = { lines: [{ id: 'a', q: '1' }], payment_method: 'cash' };
    const first = saleIdempotencyKey(sale, 1_000, newId);
    const retry = saleIdempotencyKey({ ...sale }, 5_000, newId);
    expect(retry).toBe(first);
  });

  it('issues a new key when the sale content changes', () => {
    const first = saleIdempotencyKey({ payment_method: 'cash' }, 1_000, newId);
    const second = saleIdempotencyKey({ payment_method: 'card' }, 2_000, newId);
    expect(second).not.toBe(first);
  });

  it('issues a new key after a success cleared it (identical basket = new sale)', () => {
    const sale = { payment_method: 'cash' };
    const first = saleIdempotencyKey(sale, 1_000, newId);
    clearSaleIdempotencyKey();
    expect(saleIdempotencyKey(sale, 2_000, newId)).not.toBe(first);
  });

  it('expires an abandoned key so it cannot swallow a later real sale', () => {
    const sale = { payment_method: 'cash' };
    const first = saleIdempotencyKey(sale, 1_000, newId);
    expect(saleIdempotencyKey(sale, 1_000 + SALE_KEY_TTL_MS - 1, newId)).toBe(first);
    expect(saleIdempotencyKey(sale, 1_000 + SALE_KEY_TTL_MS, newId)).not.toBe(first);
  });

  it('produces keys within the API length bounds (8..80)', () => {
    const key = saleIdempotencyKey({ x: 1 }, 1, () => crypto.randomUUID());
    expect(key.length).toBeGreaterThanOrEqual(8);
    expect(key.length).toBeLessThanOrEqual(80);
  });
});

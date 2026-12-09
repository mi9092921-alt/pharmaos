/**
 * Idempotency key for POST /api/v1/pos/sale (WAVE 1, R-04).
 *
 * The API returns the ORIGINAL invoice when the same key is replayed with an
 * identical sale, and rejects (409) the same key with a different sale. So the
 * key must follow the sale CONTENT, not the button click:
 *
 *   - same content re-submitted (timeout, double click, retry) -> same key
 *     -> the server answers with the invoice it already created;
 *   - content changed (other payment method, edited cart)      -> new key;
 *   - sale succeeded                                           -> cleared, so a
 *     genuinely new identical basket is a new sale, never a replay;
 *   - key older than TTL_MS                                    -> new key, so an
 *     abandoned ambiguous attempt can never swallow a later real sale.
 */

export const SALE_KEY_TTL_MS = 120_000;

interface Held {
  signature: string;
  key: string;
  at: number;
}

let held: Held | null = null;

export function saleIdempotencyKey(
  payload: unknown,
  now: number = Date.now(),
  newId: () => string = () => crypto.randomUUID(),
): string {
  const signature = JSON.stringify(payload);
  if (held && held.signature === signature && now - held.at < SALE_KEY_TTL_MS) {
    return held.key;
  }
  held = { signature, key: newId(), at: now };
  return held.key;
}

export function clearSaleIdempotencyKey(): void {
  held = null;
}

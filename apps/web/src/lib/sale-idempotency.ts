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

/** One pending attempt per POS workspace: tabs must not evict each other. */
const held = new Map<string, Held>();

export function saleIdempotencyKey(
  scope: string,
  payload: unknown,
  now: number = Date.now(),
  newId: () => string = () => crypto.randomUUID(),
): string {
  const signature = JSON.stringify(payload);
  const prior = held.get(scope);
  if (prior && prior.signature === signature && now - prior.at < SALE_KEY_TTL_MS) {
    return prior.key;
  }
  const next = { signature, key: newId(), at: now };
  held.set(scope, next);
  return next.key;
}

/** No scope = forget every workspace (the user changed). */
export function clearSaleIdempotencyKey(scope?: string): void {
  if (scope === undefined) held.clear();
  else held.delete(scope);
}

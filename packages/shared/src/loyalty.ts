/**
 * Loyalty redemption rate: this many points are worth ONE currency unit.
 * Single source of truth for the web UI. The API keeps the same value as
 * LOYALTY_POINTS_PER_CURRENCY (apps/api/.../services/customer_service.py);
 * apps/api/tests/test_loyalty_constant_parity.py fails if the two ever differ.
 */
export const LOYALTY_POINTS_PER_CURRENCY = 10;

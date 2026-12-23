/**
 * Display formatting helpers (wave UX-1) — Arabic UI, LATIN digits always:
 * tabular-nums + Inter + the printed receipt + numeric inputs all assume
 * Western numerals, so number formatting is pinned to `nu-latn` (plan decision,
 * CLAUDE.md money rule — the SERVER remains the money authority; these only
 * polish display).
 *
 * `getLocale()` is a deliberate stub returning 'ar' until the language
 * switcher lands (plan phase 5) — a single swap point, nothing else changes.
 */

export type Locale = 'ar' | 'en';

// Single source of truth lives in i18n — re-exported so existing
// format.ts consumers keep their import path when the switcher lands.
import { getLocale, t } from './i18n';

export { getLocale };

/** Arabic-script currency symbols for the default (ar) locale. */
const CURRENCY_SYMBOLS: Record<string, string> = {
  EGP: 'ج.م',
  SAR: 'ر.س',
  AED: 'د.إ',
  KWD: 'د.ك',
  QAR: 'ر.ق',
  OMR: 'ر.ع',
  BHD: 'د.ب',
  JOD: 'د.أ',
  USD: '$',
  EUR: '€',
  GBP: '£',
};

/** Latin symbols shared by both locales; in 'en' any other code falls back to
 * the ISO code itself ("EGP", "SAR", …) instead of the Arabic script. */
const CURRENCY_SYMBOLS_EN: Record<string, string> = {
  USD: '$',
  EUR: '€',
  GBP: '£',
};

/** Currency symbol for display, per the active locale; unknown codes fall
 * back to the ISO code. */
export function currencySymbol(code: string): string {
  if (getLocale() === 'en') return CURRENCY_SYMBOLS_EN[code] ?? code;
  return CURRENCY_SYMBOLS[code] ?? code;
}

const moneyFormatters = new Map<string, Intl.NumberFormat>();

/**
 * Amount + currency for display: "443.74 ج.م". Amounts arrive as server
 * DECIMAL strings or client numbers — both accepted; invalid input renders
 * the raw text rather than NaN.
 */
export function formatMoney(amount: string | number, code: string): string {
  const symbol = currencySymbol(code);
  const raw = typeof amount === 'number' ? String(amount) : amount.trim();
  if (raw === '' || !Number.isFinite(Number(raw))) return `${raw} ${symbol}`.trim();
  const locale = `${getLocale()}-u-nu-latn`;
  let fmt = moneyFormatters.get(locale);
  if (!fmt) {
    fmt = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    moneyFormatters.set(locale, fmt);
  }
  return `${fmt.format(Number(raw))} ${symbol}`;
}

const dateTimeFormatters = new Map<
  string,
  { date: Intl.DateTimeFormat; time: Intl.DateTimeFormat }
>();

function dateTimeFmt(): { date: Intl.DateTimeFormat; time: Intl.DateTimeFormat } {
  const locale = `${getLocale()}-u-nu-latn`;
  let fmt = dateTimeFormatters.get(locale);
  if (!fmt) {
    fmt = {
      // Explicit long month, not dateStyle 'medium': ICU renders medium for
      // Arabic as "09‏/12‏/2026", which a clerk reads as either 9 December or
      // 12 September. "9 ديسمبر 2026" cannot be misread.
      date: new Intl.DateTimeFormat(locale, {
        day: 'numeric',
        month: 'long',
        year: 'numeric',
      }),
      time: new Intl.DateTimeFormat(locale, { timeStyle: 'short' }),
    };
    dateTimeFormatters.set(locale, fmt);
  }
  return fmt;
}

/** LOCAL calendar day key of an instant — "today/last-seen" comparisons use
 * the device's own day (pilot-checklist contract), never UTC. */
function localDayKey(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

/**
 * Timestamps (created_at / last_seen, server TIMESTAMPTZ) in device-local
 * time: "اليوم 3:41 م" / "أمس 9:02 ص" / otherwise "1 نوفمبر 2026، 3:41 م" —
 * Latin digits, pinned locale; اليوم/أمس labels route through i18n so the
 * English UI reads "Today 3:41 PM".
 */
export function formatDateTime(value: string | Date): string {
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const { date, time } = dateTimeFmt();
  const now = new Date();
  if (localDayKey(d) === localDayKey(now)) return `${t('date.today')} ${time.format(d)}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (localDayKey(d) === localDayKey(yesterday)) return `${t('date.yesterday')} ${time.format(d)}`;
  const sep = getLocale() === 'ar' ? '،' : ',';
  return `${date.format(d)}${sep} ${time.format(d)}`;
}

/**
 * A date with NO time part (an API DATE column such as expense_date) in the
 * same long-month style as formatDateTime: "9 ديسمبر 2026". Accepts
 * "YYYY-MM-DD" or a Date; an unparseable value renders as-is.
 */
export function formatDate(value: string | Date): string {
  const d = value instanceof Date ? value : new Date(`${value}T00:00:00`);
  if (Number.isNaN(d.getTime())) return String(value);
  return dateTimeFmt().date.format(d);
}

/**
 * Quantity-like DECIMAL strings rendered to humans: "240.000" → "240",
 * "12.500" → "12.5". Keeps integers tight in badges/alerts without touching
 * server money formatting.
 */
export function formatQty(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  const raw = String(value).trim();
  if (raw === '' || !Number.isFinite(Number(raw))) return raw;
  return String(Number(raw));
}

/** Locale-aware list separator ("، " in Arabic, ", " in English). */
export function listSeparator(): string {
  return getLocale() === 'ar' ? '، ' : ', ';
}

/**
 * Money formatted the way the SERVER rounds it.
 *
 * Python's `Decimal.quantize` defaults to ROUND_HALF_EVEN; JavaScript's
 * `toFixed` rounds half AWAY from zero. They agree everywhere except an exact
 * half piaster, where the screen quoted one piaster more than the refund the API
 * actually computes (returns screen: half a box at 24.69 shows 12.35, the server
 * refunds 12.34). Round in integer piasters, half to even, then format.
 */
export function formatMoneyHalfEven(value: number): string {
  const piasters = value * 100;
  const floor = Math.floor(piasters);
  const rest = piasters - floor;
  let rounded = floor;
  if (rest > 0.5 + 1e-9) rounded = floor + 1;
  else if (Math.abs(rest - 0.5) <= 1e-9) rounded = floor % 2 === 0 ? floor : floor + 1;
  const sign = rounded < 0 ? '-' : '';
  const abs = Math.abs(rounded);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
}

/** Calendar day on this device (YYYY-MM-DD). `toISOString` would give the UTC day. */
export function localDateIso(date: Date = new Date()): string {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

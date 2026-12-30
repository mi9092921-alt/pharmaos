// What a money value is, and where a screen renders one without its currency.
//
// Two gates ask this question. check-display-formatting.mjs asks it about every value a screen
// formats for itself (dates, counts, percents) and it used to LIST the money renders without
// failing on them, because whether a bare money cell is right depends on whether the column header
// states the currency - a judgement the check cannot make. check-money-render.mjs asks only the
// money half, and fails on it, because the judgement turned out to have an answer: a screen that
// renders money through the formatter is right in every case the product has, and a screen that
// prints `198200.12` is wrong in every case, header or no header.
//
// The definition lives here so the two gates cannot disagree about what money is. That is the
// lesson the raw-value budget paid for: two scans of the same question is how the two answers start
// to diverge, and the divergence is always found by a person reading a review list they no longer
// trust.

/**
 * The name segments that hold money, matched one segment at a time. A substring test read
 * `cashier_full_name` as a cash amount, which is the sort of hit that makes a review list
 * untrustworthy.
 */
export const MONEY_SEGMENT = new Set([
  'price',
  'amount',
  'total',
  'subtotal',
  'balance',
  'discount',
  'paid',
  'change',
  'due',
  'cost',
  'cash',
  'float',
  'margin',
  'tax',
  'tendered',
  'refund',
  'credit',
  'debit',
  'expense',
  'value',
]);

/** A segment that turns a money word into something that is not money: a count, an id, a rate, a date. */
export const NOT_MONEY_SEGMENT = new Set([
  'count',
  'id',
  'no',
  'qty',
  'quantity',
  'percent',
  'rate',
  'pct',
  'at',
  'date',
  'name',
]);

/** Is this expression a money value? Judged by its own segments, not by a substring of the whole path. */
export function moneyName(expr) {
  const segments = expr
    .toLowerCase()
    .split(/[._[\]?]+/)
    .filter(Boolean);
  if (segments.some((segment) => NOT_MONEY_SEGMENT.has(segment))) return false;
  return segments.some((segment) => MONEY_SEGMENT.has(segment));
}

/**
 * The app's own money formatter, anywhere in the expression: `formatMoney(row.total, currency)` is
 * the answer, not the defect, and so is a ternary whose branches both go through it.
 */
export const MONEY_FORMATTER =
  /(?<![\w$])format(?:Money|Amount|MoneyHalfEven)\s*\(|(?<![\w$])currencySymbol\s*\(/;

/** A bare chain: `row.total`, `item.line_total`, `detail?.balance`. */
const CHAIN = /^[A-Za-z_$][\w$]*(?:(?:\?\.|\.)[A-Za-z_$][\w$]*)*$/;

/** A chain followed by a numeric method: the shape that printed `198200.12` on a screen. */
const CHAIN_METHOD = /^([A-Za-z_$][\w$.?]*)\.(?:toFixed|toPrecision|toLocaleString)\s*\([^()]*\)$/;

/** A chain put through a conversion that is not a formatter: `String(row.total)`, `Number(x)`. */
const CHAIN_COERCED = /^(?:String|Number|parseFloat|parseInt)\s*\(\s*([A-Za-z_$][\w$.?]*)\s*\)$/;

/** A template literal whose entire content is one interpolation: `` `${row.total}` ``. */
const TEMPLATE = /^`\$\{([^`]*)\}`$/;

/**
 * Every `{expression}` that sits where a person reads it, which is the text between two tags.
 *
 * WHAT `collapsed` MEANS, AND WHAT IT DOES NOT. `collapsed: true` says this one expression swallowed a JSX
 * subtree - the brace opened a block (`{rows.map((r) => {`) and the walk ended at that block's own closing
 * brace, so `expr` is everything inside it rather than one value. A caller may conclude that the simple
 * values inside that subtree are NOT in this list, and must not conclude that there are none: it means the
 * reader cannot see them, not that they are absent. A rule that filters a collapsed expression by name is
 * reading the wrong thing - match the shapes you mean (a simple chain, a template) directly, and use this
 * reader only for the render-or-prop question.
 *
 * The position is the whole point: `value={row.amount}` hands the value to a component that may
 * format it, and `>{row.amount}<` prints it. So this walks the braces rather than matching them with
 * one pattern, and it remembers whether the brace opened right after a `>` and closed right before a
 * `<`. Nested braces inside the expression are counted, so an object literal or a call does not end
 * the expression early.
 */
/**
 * Is the brace at `i` inside a JSX text run? Walk backwards to the nearest structural character:
 * `>` means a tag closed and the brace opens an interpolation a person reads; `=`, `(`, `)`, `,`,
 * `{`, `}` or `;` means a JavaScript block or object, which prints nothing. The literal text before
 * an interpolation - `Total: {row.total}` - is walked over rather than treated as a boundary, which
 * is the difference between reading a render and reading only the braces that start one.
 */
export function isJsxTextPosition(text, i) {
  return inJsxText(text, i);
}

function inJsxText(text, i) {
  for (let k = i - 1; k >= 0 && i - k < 4000; k -= 1) {
    const c = text[k];
    if (c === '>') return true;
    // A previous interpolation in the same run is walked over whole: `{t('x')}: {row.total}` is one
    // sentence with two values in it, and stopping at the `)` that closed the first would call the
    // second a block. That miss hid every "label: value" row written with a translation call.
    if (c === '}') {
      let depth = 0;
      for (; k >= 0 && i - k < 4000; k -= 1) {
        if (text[k] === '}') depth += 1;
        else if (text[k] === '{') {
          depth -= 1;
          if (depth === 0) break;
        }
      }
      continue;
    }
    // A closed group in the text is walked over whole, braces or parentheses: `(EGP)` and
    // `{t('x')}` are both part of the sentence, not the end of it.
    if (c === ')') {
      let depth = 0;
      for (; k >= 0 && i - k < 4000; k -= 1) {
        if (text[k] === ')') depth += 1;
        else if (text[k] === '(') {
          depth -= 1;
          if (depth === 0) break;
        }
      }
      continue;
    }
    if (c === '=' || c === '(' || c === ',' || c === '{' || c === ']' || c === ';') return false;
  }
  return false;
}

export function textInterpolations(text) {
  const found = [];
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] !== '{') continue;
    if (!inJsxText(text, i)) continue;
    // Walk to the matching brace, stepping over string and template literals.
    let depth = 0;
    let quote = null;
    let j = i;
    for (; j < text.length; j += 1) {
      const c = text[j];
      if (quote) {
        if (c === '\\') j += 1;
        else if (c === quote) quote = null;
        continue;
      }
      if (c === "'" || c === '"' || c === '`') {
        quote = c;
        continue;
      }
      if (c === '{') depth += 1;
      else if (c === '}') {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    if (depth !== 0) continue;
    const after = text.slice(j + 1).trimStart();
    // What follows decides whether this brace was a JSX text run or a block. A block ends where
    // JavaScript continues - `)`, `;`, `,`, `]`, `}`, `.`, `:`, `?` - and a text run ends where more
    // text, another interpolation or a tag begins. Without this, `{row.total}` followed by the word
    // "EGP" was invisible, which is a money render with its unit written by hand.
    if (/^[);,\]}.:?=]/.test(after)) continue;
    // `collapsed` says the expression swallowed a JSX subtree rather than printing one value: a brace
    // that opens a block (`{rows.map((r) => {` ) walks to its own closing brace and returns everything
    // inside as one expression. A caller that cannot tell "nothing here" from "one thing that swallowed
    // the subtree" will measure an empty population and call it clean.
    const expr = text.slice(i + 1, j);
    found.push({ index: i + 1, expr, collapsed: /=>\s*\{|\{\s*$/.test(expr) });
  }
  return found;
}

/**
 * The money renders in one file's text, as `{ index, literal, category }`.
 *
 * A finding is a text-position expression that IS a money value: a record's field (`row.total`), a
 * field with a numeric method on the end (`row.total.toFixed(2)` - the shape that shipped), a field
 * put through a conversion (`String(row.total)`), or a template holding one of those. A compound
 * expression is not this rule's shape - `{row.total > 0 && <Badge/>}` tests the value rather than
 * printing it, and a rule that flagged it would be wrong often enough to be switched off.
 *
 * A BARE LOCAL IS NOT A FINDING. `{value}` inside `function KpiCard({ label, value })` prints a
 * string the caller already formatted, and there are ten of those in the tree; a rule that called
 * them defects would make every well-built presentational component a finding, which is how a gate
 * gets switched off. So a local is listed for the review (`money-local`) and a record's field - the
 * shape that arrives from the API unformatted - is what fails.
 */
export function scanMoneyRenders(text) {
  const found = [];
  for (const { index, expr } of textInterpolations(text)) {
    const trimmed = expr.trim();
    if (!trimmed) continue;
    if (trimmed.includes('<')) continue;
    if (MONEY_FORMATTER.test(trimmed)) continue;
    const template = TEMPLATE.exec(trimmed);
    const body = template ? template[1].trim() : trimmed;
    const method = CHAIN_METHOD.exec(trimmed);
    const coerced = CHAIN_COERCED.exec(trimmed);
    const category = template
      ? 'money-template'
      : method
        ? 'money-method'
        : coerced
          ? 'money-coerced'
          : CHAIN.test(body)
            ? body.includes('.')
              ? 'money-bare'
              : 'money-local'
            : null;
    if (!category) continue;
    const name = method?.[1] ?? coerced?.[1] ?? body;
    if (!moneyName(name)) continue;
    found.push({ index, literal: `{${trimmed}}`, category });
  }
  return found;
}

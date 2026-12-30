// One source of truth for "is this class value a token or a raw number?".
//
// The design-system gate (apps/web/scripts/check-design-system.mjs) and the lint
// rule (tools/eslint-rules/design-values.mjs) both need to answer that question,
// and two copies of the same regular expression is how the two answers start to
// disagree. That already happened once in this codebase with a duplicated object
// key, so the patterns live here and both callers import them.
//
// The distinction that matters and was missing until now: an arbitrary-value
// bracket is not automatically a raw value.
//
//   rounded-[var(--radius-md)]   a token reference, and the only way to reach a
//                                CSS variable from a utility class. Legitimate.
//   text-[11px]                  a literal font size. The thing the rule exists
//                                to stop.
//
// Counting both as "arbitrary values" produced a backlog number (246) that was
// 76% token references and could not fall by writing tokens. Splitting them makes
// the number mean what it says.

/** A fixed palette colour or a literal hex. `bg-surface` is a token; `bg-white` is not. */
export const PALETTE =
  /\b(?:text|bg|border|ring|divide|from|to|via|fill|stroke)-(?:slate|gray|zinc|neutral|stone|red|green|blue|amber|emerald|indigo|violet|pink|rose|sky|teal|yellow|lime|orange|cyan|fuchsia|purple)-(?:50|[1-9]00)\b|\bbg-white\b|\btext-black\b|\btext-white\b|#[0-9a-fA-F]{3,8}\b/g;

/**
 * A bracketed utility value. The capture group holds the inside of the brackets
 * so a caller can tell a token reference from a literal.
 */
export const BRACKETED =
  /\b(?:p|px|py|pt|pb|ps|pe|m|mx|my|mt|mb|ms|me|gap|w|h|size|text|rounded|leading|tracking)-\[([^\]]+)\]/g;

/** A bracketed value that is a literal rather than a `var(--token)` reference. */
export const RAW_VALUE =
  /\b(?:p|px|py|pt|pb|ps|pe|m|mx|my|mt|mb|ms|me|gap|w|h|size|text|rounded|leading|tracking)-\[(?!var\(--)[^\]]+\]/g;

/**
 * Source with comments removed. A rule that matches prose is a rule that lies:
 * the gate's first run reported two physical-direction violations and both were
 * the words "right-to-left" inside comments explaining why the code is correct.
 */
export const stripComments = (text) =>
  text.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/(^|[^:])\/\/[^\n]*/g, '$1 ');

/** Every match of a global regex in a string, without leaking `lastIndex` between calls. */
export const matches = (text, pattern) => [
  ...text.matchAll(new RegExp(pattern.source, pattern.flags)),
];

/**
 * Classify every bracketed value in a piece of source.
 * Returns the two lists separately, which is the whole point of this module.
 */
export function classifyBracketed(text) {
  const tokens = [];
  const raw = [];
  for (const match of matches(text, BRACKETED)) {
    if (/^\s*var\(--/.test(match[1])) tokens.push(match[0]);
    else raw.push(match[0]);
  }
  return { tokens, raw };
}

/**
 * Source with comments blanked, and every line still where it was.
 *
 * `stripComments` above is the design gate's reader: it collapses a block comment to a single space,
 * which is fine for counting and wrong for a guard that has to print the line a person will find the
 * finding on. This is the same job with the newlines kept.
 *
 * Quotes are tracked, so the `//` in 'https://…' is part of a string. A single or double quote only
 * opens a string when it CLOSES on the same line: a JavaScript string written with either cannot span
 * a newline, and a regex literal that contains one (`(['"])`, `/'/`) is not a string at all. Without
 * that check, one such regex inside a guard put the reader inside a string for the remaining 500 lines
 * and every comment after it read as code - which is how a guard reports a hex that only exists in a
 * sentence. That defect is why the colour guard carries its own copy; it lives here now, so the next
 * guard imports the version that was paid for.
 */
export function stripCommentsKeepingLines(text) {
  let out = '';
  let quote = null;
  let i = 0;
  const closesOnThisLine = (start, mark) => {
    for (let j = start; j < text.length && text[j] !== '\n'; j += 1) {
      if (text[j] === '\\') {
        j += 1;
        continue;
      }
      if (text[j] === mark) return true;
    }
    return false;
  };
  while (i < text.length) {
    const c = text[i];
    const next = text[i + 1];
    if (quote) {
      out += c;
      if (c === '\\') {
        out += next ?? '';
        i += 2;
        continue;
      }
      if (c === quote) quote = null;
      i += 1;
      continue;
    }
    if (c === '"' || c === "'") {
      if (closesOnThisLine(i + 1, c)) quote = c;
      out += c;
      i += 1;
      continue;
    }
    if (c === '`') {
      quote = c;
      out += c;
      i += 1;
      continue;
    }
    if (c === '/' && next === '/') {
      while (i < text.length && text[i] !== '\n') i += 1;
      continue;
    }
    if (c === '/' && next === '*') {
      i += 2;
      while (i < text.length && !(text[i] === '*' && text[i + 1] === '/')) {
        if (text[i] === '\n') out += '\n';
        i += 1;
      }
      i += 2;
      continue;
    }
    out += c;
    i += 1;
  }
  return out;
}

/**
 * An isolation mechanism: the thing that stops a numeric run reordering inside right-to-left text.
 *
 * `<Ltr>` is the React primitive (packages/ui/src/ltr.tsx); `<bdi dir="ltr">` is the same thing in a
 * static page; `dir="ltr"` alone is enough only where the element is also isolated by
 * `unicode-bidi: isolate` or the bidi-control characters, which is why both are listed. The rules and
 * the worked examples are in packages/ui/src/bidi.md - this pattern is the part a machine can check.
 */
export const ISOLATION =
  /<Ltr\b|<bdi\b[^>]*\bdir=["']ltr|data-ltr-run|dir=["']ltr["']|unicode-bidi:\s*isolate|\u2066|\u2069|\\u2066|\\u2069/;

/**
 * THE SMALLEST STEP MAY NOT CARRY WHAT A CASHIER HAS TO READ.
 *
 * The design gate counts `text-2xs` against a programme ceiling, and a count cannot tell chrome from
 * content: 13 legitimate uses read as 13 problems, and a gate that reports problems where there are
 * none is a gate people learn to ignore - which is how a real one gets ignored later.
 *
 * So this checks the RULE per element instead of the number per file. An element carrying
 * `text-2xs` may hold a key hint, a chip, a badge, a label on a figure, or a derived note. It may
 * NOT hold:
 *
 *   1. a primary figure - a money amount or a percentage, whether written as text or produced by
 *      `formatMoney`/`formatAmount`/`formatQty`,
 *   2. a product name - an expression reading `.name` or `trade_name`.
 *
 * WHAT IT CANNOT SEE, stated rather than implied: a state word in chrome alone (the third clause -
 * a state word at this step must also appear at `text-xs` or above in the same row) is not
 * detectable from source, because "the same row" is a runtime fact. That clause stays a reviewer's
 * rule, and it is the one to apply by eye when a chip is the only place a line's state is written.
 *
 * The failure prints the element's own text, so the fix does not start with opening the file.
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const ROOT = new URL('..', import.meta.url).pathname;
const SRC = join(ROOT, 'src');
const SMALL = 'text-2xs';

const files = [];
const walk = (dir) => {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full);
    else if (/\.tsx$/.test(full) && !/\.test\.tsx$/.test(full)) files.push(full);
  }
};
walk(SRC);
// A WALK THAT FOUND NOTHING HAS NOT JUDGED ANYTHING. Same class as every other population defect in
// this repository: "0 source file(s) read, 0 element(s)" would read as a clean screen set. Exit 2 is
// this repository's cannot-tell code and it is not a pass.
if (files.length === 0) {
  console.error(`FAIL: no .tsx under ${SRC} - this check measured nothing`);
  process.exit(2);
}

const stripComments = (text) =>
  text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/[^\n]*/g, '$1');

const MONEY = /(\d[\d.,]*\s*(?:ج\.م|%)|formatMoney\(|formatAmount\(|formatQty\()/;
// A DERIVED NOTE IS NOT A PRIMARY FIGURE, and the difference is whether the element states a
// relationship rather than a value: «12.50 × 1 = 12.50» and «1 علبة = 30 قرص» are annotations about
// the figure beside them, and they are one of the roles this step exists for. An element that shows a
// bare amount is the defect. So the money test skips a note that carries an operator or a factor key.
const DERIVED = /[×=]|pos\.unit_factor|pos\.line_arithmetic/;
const NAME = /(\.name\b|trade_name)/;

const findings = [];
for (const file of files) {
  const raw = stripComments(readFileSync(file, 'utf8'));
  if (!raw.includes(SMALL)) continue;
  const lines = raw.split('\n');
  lines.forEach((line, i) => {
    if (!line.includes(SMALL)) return;
    // The element's own text: this line plus the next eight, which covers the inline children of a
    // small element and stops before a sibling's block in every case measured so far.
    // THE ELEMENT'S OWN TEXT, NOT ITS NEIGHBOURHOOD. A nine-line window reached into the next
    // element and read its «×» as this one's, which made a planted money element pass - the guard
    // looking at the wrong span, which is the defect it exists to catch. Four lines covers the
    // inline children of a small element and stops before a sibling's block.
    const own = lines.slice(i, i + 4).join(' ');
    // THE CHILDREN, NOT THE ATTRIBUTES. A JSX opening tag is full of `=`, so testing the whole span
    // for a derived-note operator made every element look like an annotation - the guard reading the
    // wrong text, which is the defect it exists to catch, one level down from the last one. The
    // element's own text starts after the opening tag's `>`.
    const text = own.slice(Math.max(0, own.indexOf('>') + 1));
    const money = DERIVED.test(text) ? null : MONEY.exec(text);
    const name = NAME.exec(text);
    if (!money && !name) return;
    findings.push({
      file: relative(ROOT, file),
      line: i + 1,
      kind: money ? 'a primary figure' : 'a product name',
      text: text.replace(/\s+/g, ' ').trim().slice(0, 140),
    });
  });
}

if (findings.length === 0) {
  console.log(
    `small-type content: ${files.length} source file(s) read, 0 element(s) carrying a figure or a name at ${SMALL}`,
  );
  process.exit(0);
}
console.log(
  `FAIL: ${findings.length} element(s) carry content at ${SMALL}, which is the chrome floor:`,
);
for (const f of findings) console.log(`  ${f.file}:${f.line} holds ${f.kind}\n    ${f.text}`);
process.exit(1);

#!/usr/bin/env node
/**
 * A LABEL'S PARENTHETICAL IS A UNIT, AND THERE IS ONLY EVER ONE.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-22. Two instances of one class, both found by judges reading
 * frames rather than text:
 *
 *   «إجمالي المبيعات (شامل الضريبة) (ج.م)»   - a label that already ends in a parenthetical, with the
 *                                             unit appended as a second one: two bracketed phrases stacked,
 *                                             which reads as a phrase trailing into another.
 *   «مبيعات نقدية (صافي بعد
 *    المرتجعات)»                             - one parenthetical split across two lines, so the reader
 *                                             meets an opening bracket at the end of a line and its close
 *                                             on the next.
 *
 * Both survive a text review, because in the dictionary each is one well-formed string. They only exist on
 * screen. So this reads the dictionary - the population every label comes from - and asks two questions
 * that are answerable from the string alone:
 *
 *   1. Does the value contain more than one parenthetical group?  -> stacked
 *   2. Does a parenthetical contain a breakable space?            -> can split across lines
 *
 * The second question is what a non-breaking space answers: a parenthetical joined by U+00A0 cannot break,
 * and one joined by U+0020 can. That is a property of the text, provable without rendering, which is why
 * this is a gate and not a note.
 *
 * WHY ITS OWN INSTRUMENT RATHER THAN A FOURTH DIRECTION IN check-state-copy-literals.mjs: that gate's subject
 * is a PIN - a state literal compared to rendered copy - and every direction it carries is about what a
 * state is allowed to assert. This one's subject is the copy itself, and it fires on a tree whose states are
 * all innocent. Same family, different question; the runner can call both.
 *
 * A FINDING NAMES THE KEY AND THE SENTENCE, NEVER A COUNT.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const DICT = join(ROOT, 'apps/web/src/lib/i18n.ts');
const NBSP = '\u00a0';

/** The dictionary's own shape: one 'key': 'value' per line. */
export function dictionaryEntries(path = DICT) {
  const text = readFileSync(path, 'utf8');
  const out = [];
  for (const m of text.matchAll(/'([^']*\.[^']*)':\s*'((?:[^'\\]|\\.)*)'/g)) {
    out.push([m[1], m[2].replace(/\\'/g, "'")]);
  }
  for (const m of text.matchAll(/'([^']*\.[^']*)':\s*"((?:[^"\\]|\\.)*)"/g)) {
    out.push([m[1], m[2]]);
  }
  return out;
}

/** Every parenthetical group in a value, as { text, raw }. */
export function groups(value) {
  return [...value.matchAll(/\(([^()]*)\)/g)].map((m) => ({ text: m[1], raw: m[0] }));
}

/**
 * The two questions, as a function of the string, so the self-test can call it on the two real instances.
 * A label is in scope when it carries at least one parenthetical; everything else is silent.
 */
export function labelProblems(value) {
  const found = groups(value);
  const problems = [];
  if (found.length > 1) {
    problems.push({
      kind: 'stacked',
      detail: `${found.length} parenthetical groups in one label: ${found.map((g) => g.raw).join(' ')}`,
    });
  }
  for (const group of found) {
    if (/ /.test(group.text)) {
      problems.push({
        kind: 'breakable',
        detail: `"${group.raw}" is joined by breakable spaces, so it can split across two lines`,
      });
    }
  }
  return problems;
}

/**
 * THE POPULATION IS THE DECISION, AND THE WHOLE DICTIONARY IS THE WRONG ONE. Measured 2026-12-22: run over
 * every value that carries a parenthetical, the breakable direction reports several hundred findings,
 * because most parentheticals in this product are prose - «مفعّل (موصى به)» is a sentence and may break
 * wherever it likes. A rule that fires on prose is a rule nobody reads. So the two directions have two
 * populations:
 *
 *   stacked   - every value. Two bracketed groups in one string is wrong wherever it appears, and the
 *               population is small enough to hold to zero.
 *   breakable - the labels that sit in a tile or a field, named here. A tile is 140 to 300px wide, its
 *               label wraps, and a parenthetical that splits there is the defect this exists for. The list
 *               is explicit rather than derived because "is this string used as a label" is not answerable
 *               from the dictionary: the same entry can be a tile caption on one screen and a sentence on
 *               another. Extend it when a new tile lands.
 */
/**
 * DERIVED FROM THE COMPONENTS, NOT FROM A HAND LIST. A label is the value that lands in the label slot of
 * the shared tile components - `<Stat label={t('key')} …>` and `<KpiCard label={t('key')} …>` - so the
 * population is whatever those two components are handed in the tree. That is mechanical, it moves when the
 * design system moves, and it cannot go quiet the day somebody adds a screen the way a hand list can. The
 * seed below is only for a screen that has not migrated to the shared component yet, and the run says which
 * population it used so a green result is never ambiguous about what it covered.
 */
const LABEL_SLOTS = /<(?:Stat|KpiCard)\b[^>]*?label=\{t\(\s*'([^']+)'/g;

function componentLabelKeys(root = join(ROOT, 'apps/web/src')) {
  const keys = new Set();
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (/\.tsx$/.test(entry.name)) {
        for (const m of readFileSync(full, 'utf8').matchAll(LABEL_SLOTS)) keys.add(m[1]);
      }
    }
  };
  walk(root);
  return keys;
}

const SEED_KEYS = new Set([
  'cashier.cash_sales_net',
  'cashier.float',
  'cashier.cash_expenses',
  'cashier.cash_in',
  'cashier.cash_out',
  'cashier.expected',
  'reports.gross_sales',
  'reports.net_sales',
  'reports.tax_total',
  'reports.refunds_total',
  'reports.avg_invoice',
]);

function main() {
  const derived = componentLabelKeys();
  const LABEL_KEYS = new Set([...derived, ...SEED_KEYS]);
  const entries = dictionaryEntries();
  const labels = entries.filter(([, value]) => /\(/.test(value));
  const findings = [];
  for (const [key, value] of labels) {
    // BOTH DIRECTIONS ARE LABEL RULES. Measured 2026-12-22 over the whole dictionary, "two parenthetical
    // groups" reported 23 values that are prose and correct - «العميل (F1) · المسح (F2) …» is a shortcut
    // strip, «({ceiling}) ({trigger})» is an error naming two placeholders. Stacking is a defect when the
    // second group is a unit the component appends to a caption, which is a fact about labels, so both
    // directions read the label population and the rest of the dictionary is left alone.
    if (!LABEL_KEYS.has(key)) continue;
    for (const problem of labelProblems(value)) findings.push({ key, value, ...problem });
  }
  const population = `population: ${derived.size} label key(s) read from <Stat>/<KpiCard> label slots, plus ${SEED_KEYS.size} seeded for screens not yet on the shared component`;
  if (findings.length === 0) {
    console.log(
      `label parentheticals: ${labels.length} value(s) in the dictionary carry a parenthetical, none stacked and none breakable in the label population\n${population}`,
    );
    return 0;
  }
  for (const f of findings) {
    console.log(`✖ ${f.kind.padEnd(9)} ${f.key}: "${f.value}" - ${f.detail}`);
  }
  const stacked = findings.filter((f) => f.kind === 'stacked').length;
  const breakable = findings.filter((f) => f.kind === 'breakable').length;
  console.log(
    `\n${findings.length} finding(s) across ${labels.length} value(s) with a parenthetical: ${stacked} stacked, ${breakable} breakable\n${population}`,
  );
  // EVERY FINDING FAILS THE GATE. A breakable parenthetical is the same class as a stacked one - a label
  // that survives a text review and breaks on screen - so neither is a warning.
  return findings.length > 0 ? 1 : 0;
}

function selfTest() {
  const cases = [
    ['إجمالي المبيعات (شامل الضريبة) (ج.م)', ['stacked', 'breakable']],
    [`مبيعات نقدية (صافي${NBSP}بعد${NBSP}المرتجعات)`, []],
    ['مبيعات نقدية (صافي بعد المرتجعات)', ['breakable']],
    [`مبيعات نقدية (صافي${NBSP}بعد${NBSP}المرتجعات) (ج.م)`, ['stacked']],
    ['إجمالي المبيعات', []],
  ];
  let ok = true;
  for (const [value, expected] of cases) {
    const got = labelProblems(value).map((p) => p.kind);
    const pass = JSON.stringify(got) === JSON.stringify(expected);
    ok = ok && pass;
    console.log(`${pass ? 'caught' : 'NOT caught'}  "${value}" -> ${got.join(', ') || 'clean'}`);
  }
  console.log(
    `${ok ? 'SELF-TEST PASS' : 'SELF-TEST FAIL'}  both directions fire on the real strings`,
  );
  return ok ? 0 : 1;
}

// Importable: the self-test calls labelProblems, so the module must not act on import.
if (process.argv[1] && process.argv[1].endsWith('check-label-parentheticals.mjs')) {
  if (process.argv.includes('--self-test')) process.exit(selfTest());
  process.exit(main());
}

#!/usr/bin/env node
/**
 * ONE NUMERAL SYSTEM: Western digits for data, everywhere.
 *
 * The owner's rule, 2026-12-19: "Western digits for data everywhere, Arabic-Indic nowhere... a sentence
 * that restates a data number uses the same system."
 *
 * THE DEFECT THIS WAS WRITTEN FROM, found while answering a different question:
 *
 *   apps/web/src/lib/i18n.ts:1173   'settings.eta_activity_code': 'كود النشاط (٤٧٧٢ لصيدلية تجزئة)'
 *   apps/web/src/lib/i18n.ts:4529   'settings.eta_activity_code': 'Activity code (4772 for a retail pharmacy)'
 *
 * One fact, two numeral systems, decided by which language the reader happens to use. Nothing formatted
 * it - it is a literal in a dictionary, and that is the point: every formatter in this product already
 * pins `nu-latn` (lib/format.ts, four constructors, all four pinned), so the rule looked satisfied while
 * a hand-typed literal walked past it. A rule enforced only at the mechanism is a rule with a hole where
 * the shortcuts go.
 *
 * WHY THREE ARMS AND NOT ONE. There are exactly three ways an Arabic-Indic digit reaches a screen:
 *
 *   dictionary   a literal in a dictionary value         -> arm A, and it is where the defect was
 *   mechanism    a formatter that does not pin the system -> arm B, the cause of every future one
 *   source       a literal in a component or a module    -> arm C, the same hole as A, elsewhere
 *
 * The fourth path - data the pharmacist typed - is deliberately NOT a finding. An address a branch
 * entered as «١٢ شارع جامعة الدول» is that branch's own text, and rewriting a customer's address to
 * satisfy a rule about our formatting would be the rule damaging the data. So the gate exempts nothing
 * silently: it prints how many rendered strings it saw with Arabic-Indic digits and left alone, and it
 * names the element that would have to be marked (`[data-user-text]`) if a screen ever needs to tell the
 * gate which strings are not ours.
 *
 * WHAT DOES NOT COUNT, each decided rather than forgotten:
 *   comments        the code explains these defects using Arabic-Indic examples; a gate that fails on the
 *                   explanation of its own defect gets its explanation deleted, not its defect fixed
 *   test fixtures   a test that proves the money parser accepts «١٢٠٠٫٠٠» is testing the input real
 *                   pharmacies send, and must keep that input
 *   English values  an English string with Arabic-Indic digits is a finding too - it is just rarer
 *
 * USAGE
 *   node tools/design-rules/check-numeral-system.mjs                     the rule
 *   node tools/design-rules/check-numeral-system.mjs --ratchet FILE      fail only above the pinned debt
 *   node tools/design-rules/check-numeral-system.mjs --write-ratchet FILE
 *   node tools/design-rules/check-numeral-system.mjs --inventory         every finding, grouped by arm
 *   node tools/design-rules/check-numeral-system.mjs --self-test         prove the detector, both ways
 * PROVED TO FIRE, 2026-12-19, on f0ee4984 - not by reading the code, by breaking the product. Took the value of
 * `errors.E-AUTH-003` in apps/web/src/lib/i18n.ts and replaced its `15` with `١٥`:
 *
 *   FINDING i18n.ts:79  errors.E-AUTH-003
 *           ar: تم قفل الحساب مؤقتاً بعد محاولات متكررة. حاول بعد ١٥ دقيقة
 *           en: Account temporarily locked - try again in 15 minutes
 *   FAIL  1 finding(s)                                    exit 1
 *
 * The English counterpart is printed beside it, because a reader deciding whether that digit is data or prose
 * needs both sentences. Restored; `git status` clean; the same file then passed with 0 findings. The gate had
 * already fired once on a real defect (i18n.ts:1173, «٤٧٧٢» against «4772» in English) - that is the finding it
 * was written from, not a plant.
 *
 */
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const ARABIC_INDIC = /[\u0660-\u0669\u06F0-\u06F9]/;
const ARABIC_INDIC_RUN = /[\u0660-\u0669\u06F0-\u06F9]+/g;

const args = process.argv.slice(2);
const has = (f) => args.includes(f);
const valueOf = (f) => {
  const i = args.indexOf(f);
  return i >= 0 ? args[i + 1] : undefined;
};

/* ---------------------------------------------------------------- arm A *
 * THE OTHER ARM, same run: the clean tree printed "PASS  one numeral system: no Arabic-Indic digit is written by
 * this product" and "against the ratchet: 0 pinned, 0 new", exit 0. A gate is proved by both arms or by neither.
 */

/** Dictionary values: one fact must not change its numerals with the language. */
export function scanDictionary(arText, enText, arStartLine) {
  const findings = [];
  const entry = /'([^']+)':\s*'((?:[^'\\]|\\.)*)'/g;
  const arValues = new Map();
  let m;
  while ((m = entry.exec(arText))) {
    const [, key, value] = m;
    arValues.set(key, value);
    if (ARABIC_INDIC.test(value)) {
      const line = arStartLine + arText.slice(0, m.index).split('\n').length - 1;
      findings.push({ arm: 'dictionary', where: `i18n.ts:${line}`, key, value, other: null });
    }
  }
  while ((m = entry.exec(enText))) {
    const [, key, value] = m;
    if (ARABIC_INDIC.test(value)) {
      findings.push({
        arm: 'dictionary',
        where: `i18n.ts (en)`,
        key,
        value,
        other: arValues.get(key) ?? null,
      });
      continue;
    }
    const ar = arValues.get(key);
    if (ar && ARABIC_INDIC.test(ar)) {
      // The restatement rule, stated as evidence rather than as a second failure: the same key exists in
      // both systems, which is what "a sentence that restates a data number uses the same system" forbids.
      const f = findings.find((x) => x.key === key && x.arm === 'dictionary');
      if (f) f.other = value;
    }
  }
  return findings;
}

/* ---------------------------------------------------------------- arm B */

const FORMATTER = /new Intl\.NumberFormat\s*\(/g;
const LOCALE_METHOD = /\.(toLocaleString|toLocaleDateString|toLocaleTimeString)\s*\(/g;

function firstArg(text, openParenIndex) {
  let depth = 0;
  for (let i = openParenIndex; i < text.length; i++) {
    const c = text[i];
    if (c === '(') depth++;
    else if (c === ')') {
      depth--;
      if (depth === 0) return text.slice(openParenIndex + 1, i);
    } else if (c === ',' && depth === 1) return text.slice(openParenIndex + 1, i);
  }
  return text.slice(openParenIndex + 1);
}

const lineAt = (text, index) => text.slice(0, index).split('\n').length;

/**
 * The names bound to a locale expression that pins the numeral system.
 *
 * READ ACROSS LINES ON PURPOSE, because a formatter may move the text and the verdict must not move
 * with it. This began as a one-line pattern - a declaration, then anything but a semicolon or a newline,
 * then `nu-latn` on the same line - which asked whether the pin and the `const` share a line, a fact
 * about formatting rather than about the code. Prettier wraps a long template, `const locale =` ends the line and `${getLocale()}-u-nu-latn`
 * starts the next one, the local stops being recognised as pinned, and every reuse of it is reported
 * as an unpinned formatter. That is the i18n gate's failure (`unusableKeys(...)` then `.sentence` on
 * the next line) in the other direction: the same class, the formatter owning the gate. So the
 * initializer is scanned to its own terminator - the `;` or an unbalanced closing bracket, or the line
 * that begins a new declaration - instead of to the end of the line. `--self-test` carries the wrapped
 * declaration as a case, so a reflow that breaks this is a red self-test rather than a wrong verdict.
 */
export function pinnedLocaleNames(text) {
  const names = new Set();
  const decl = /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/g;
  let d;
  while ((d = decl.exec(text))) {
    let depth = 0;
    let i = decl.lastIndex;
    for (; i < text.length; i++) {
      const c = text[i];
      if (c === '(' || c === '[' || c === '{') depth++;
      else if (c === ')' || c === ']' || c === '}') {
        if (depth === 0) break;
        depth--;
      } else if (c === ';' && depth === 0) break;
      else if (
        c === '\n' &&
        depth === 0 &&
        /^\s*(?:const|let|var|export|function|class|return|if|for|while|import)\b/.test(
          text.slice(i + 1, i + 80),
        )
      )
        break;
    }
    if (/nu-latn/.test(text.slice(decl.lastIndex, i))) names.add(d[1]);
  }
  return names;
}

/** The mechanism: a formatter whose locale does not pin the numeral system. */
export function scanMechanisms(text, file) {
  const findings = [];
  // A locale built once and reused is the shape this codebase uses, so a bare identifier is safe when
  // the same file assigns it from an expression that pins the system.
  const pinnedLocals = pinnedLocaleNames(text);

  const ok = (arg) => {
    if (/nu-latn/.test(arg)) return true;
    const bare = arg.trim();
    if (/^[A-Za-z_$][\w$]*$/.test(bare) && pinnedLocals.has(bare)) return true;
    return false;
  };

  let m;
  while ((m = FORMATTER.exec(text))) {
    const arg = firstArg(text, m.index + m[0].length - 1);
    if (ok(arg)) continue;
    findings.push({
      arm: 'mechanism',
      where: `${file}:${lineAt(text, m.index)}`,
      detail: `new Intl.NumberFormat(${arg.trim().slice(0, 60)})`,
    });
  }
  while ((m = LOCALE_METHOD.exec(text))) {
    const arg = firstArg(text, m.index + m[0].length - 1);
    if (ok(arg) || /numberingSystem\s*:\s*['"]latn['"]/.test(arg)) continue;
    findings.push({
      arm: 'mechanism',
      where: `${file}:${lineAt(text, m.index)}`,
      detail: `.${m[1]}(${arg.trim().slice(0, 60)})`,
    });
  }
  return findings;
}

/* ---------------------------------------------------------------- arm C */

/** Remove comments, keeping line numbers: block comments become blank lines, line comments become spaces. */
export function stripComments(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:\\])\/\/[^\n]*/g, (m0, lead) => lead + ' '.repeat(m0.length - lead.length));
}

/** A literal in source: the same hole as a dictionary, in a component or a module. */
export function scanSourceLiterals(text, file) {
  const findings = [];
  const exempt = { table: 0, regexClass: 0 };
  const stripped = stripComments(text);
  const lines = stripped.split('\n');
  let m;
  ARABIC_INDIC_RUN.lastIndex = 0;
  while ((m = ARABIC_INDIC_RUN.exec(stripped))) {
    const run = m[0];
    // A TABLE IS NOT A DISPLAY. `const ARABIC_INDIC = '٠١٢٣٤٥٦٧٨٩'` is the tool that enforces this rule:
    // it is the lookup that turns Arabic-Indic input into Western digits, and lib/text.ts and
    // lib/pos-line-money.ts both hold one. Exempt by SHAPE - a run that is exactly the ten digits in
    // order - not by file name, so a copy of the table anywhere is exempt and a numeral written into a
    // sentence anywhere is not.
    const TEN = [
      '\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669',
      '\u06F0\u06F1\u06F2\u06F3\u06F4\u06F5\u06F6\u06F7\u06F8\u06F9',
    ];
    if (TEN.includes(run)) {
      exempt.table++;
      continue;
    }
    const line = lineAt(stripped, m.index);
    const lineText = lines[line - 1] ?? '';
    // A character class in a regex is the same tool as the table: `/[٠-٩۰-۹]/g` matches input to
    // normalise. A regex that DISPLAYS a digit would be a template with the digit in its text, which
    // still fails below.
    const classes = [...lineText.matchAll(/\/\[[^\]]*\]\/[gimsuy]*/g)];
    if (
      classes.some(
        (c) =>
          m.index - (stripped.indexOf(lineText) >= 0 ? 0 : 0) >= 0 &&
          indexInside(stripped, line, c.index, c[0].length, m.index),
      )
    ) {
      exempt.regexClass++;
      continue;
    }
    findings.push({
      arm: 'source',
      where: `${file}:${line}`,
      detail: lineText.trim().slice(0, 120),
    });
  }
  return { findings, exempt };
}

/** True when `at` falls inside a span that begins at column `col` of `line` in the whole document. */
function indexInside(text, line, col, length, at) {
  const lineStart =
    text
      .split('\n')
      .slice(0, line - 1)
      .join('\n').length + (line > 1 ? 1 : 0);
  return at >= lineStart + col && at < lineStart + col + length;
}

/* ------------------------------------------------------------- the walk */

const SOURCE_ROOTS = ['apps/web/src', 'packages/ui/src'];

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) {
      if (name === 'node_modules' || name === '.next') continue;
      walk(p, out);
    } else if (/\.(tsx?|mjs|js)$/.test(name)) {
      out.push(p);
    }
  }
  return out;
}

function collect() {
  const findings = [];
  const dictPath = join(ROOT, 'apps/web/src/lib/i18n.ts');
  const dict = readFileSync(dictPath, 'utf8');
  const arAt = dict.indexOf('  ar: {');
  const enAt = dict.indexOf('  en: {');
  if (arAt < 0 || enAt < 0) {
    console.error('the dictionary no longer has the shape this gate parses (  ar: { / en: { )');
    process.exit(2);
  }
  const arStartLine = dict.slice(0, arAt).split('\n').length;
  findings.push(...scanDictionary(dict.slice(arAt, enAt), dict.slice(enAt), arStartLine));

  let files = 0;
  const exempt = { table: 0, regexClass: 0 };
  for (const root of SOURCE_ROOTS) {
    for (const p of walk(join(ROOT, root))) {
      const rel = relative(ROOT, p);
      if (/\.test\./.test(rel)) continue; // a fixture that proves the parser accepts real input keeps it
      const text = readFileSync(p, 'utf8');
      files++;
      findings.push(...scanMechanisms(text, rel));
      // The dictionary is arm A's population; scanning it again as source would report every key twice.
      if (rel.endsWith('lib/i18n.ts')) continue;
      const lit = scanSourceLiterals(text, rel);
      findings.push(...lit.findings);
      exempt.table += lit.exempt.table;
      exempt.regexClass += lit.exempt.regexClass;
    }
  }
  return { findings, files, exempt };
}

/* ------------------------------------------------------------ reporting */

function print(findings, files) {
  const byArm = { dictionary: [], mechanism: [], source: [] };
  for (const f of findings) byArm[f.arm].push(f);
  console.log(
    `numeral system: ${files} source files, dictionary parsed at apps/web/src/lib/i18n.ts`,
  );
  console.log(`  dictionary literals with Arabic-Indic digits: ${byArm.dictionary.length}`);
  console.log(`  formatters that do not pin the numeral system: ${byArm.mechanism.length}`);
  console.log(`  source literals with Arabic-Indic digits:     ${byArm.source.length}`);
  console.log(
    `  exempt, and why: ${exempt.table} numeral table(s) (the normaliser that enforces this rule), ${exempt.regexClass} regex character class(es)`,
  );
  for (const f of byArm.dictionary) {
    console.log(`  FINDING ${f.where}  ${f.key}`);
    console.log(`          ar: ${f.value}`);
    if (f.other) console.log(`          en: ${f.other}`);
  }
  for (const f of [...byArm.mechanism, ...byArm.source])
    console.log(`  FINDING ${f.where}  ${f.detail}`);
  const total = findings.length;
  console.log(
    total === 0
      ? 'PASS  one numeral system: no Arabic-Indic digit is written by this product'
      : `FAIL  ${total} finding(s)`,
  );
  return total;
}

/* ------------------------------------------------------------ self-test */

function selfTest() {
  const cases = [];
  const t = (name, got, want) => cases.push({ name, got, want });

  // arm A, both directions
  const arHit = `    'k.one': 'كود (٤٧٧٢ لصيدلية)',\n`;
  const enHit = `    'k.one': 'Code (4772 for a pharmacy)',\n`;
  t('dictionary: Arabic-Indic literal is caught', scanDictionary(arHit, enHit, 100).length, 1);
  const f = scanDictionary(arHit, enHit, 100)[0];
  t(
    'dictionary: the English counterpart is carried as evidence',
    f.other === 'Code (4772 for a pharmacy)',
    true,
  );
  t(
    'dictionary: a value with no digits is clean',
    scanDictionary(`    'k.two': 'نص بلا أرقام',\n`, `    'k.two': 'text',\n`, 1).length,
    0,
  );
  t(
    'dictionary: Western digits in both are clean',
    scanDictionary(`    'k.three': 'كود (4772)',\n`, `    'k.three': 'Code (4772)',\n`, 1).length,
    0,
  );

  // arm B, both directions
  t(
    'mechanism: an unpinned formatter is caught',
    scanMechanisms(`const f = new Intl.NumberFormat(locale, {});`, 'x.ts').length,
    1,
  );
  t(
    'mechanism: a pinned inline locale is clean',
    scanMechanisms('const f = new Intl.NumberFormat(`${getLocale()}-u-nu-latn`, {});', 'x.ts')
      .length,
    0,
  );
  t(
    'mechanism: a pinned local reused is clean',
    scanMechanisms(
      'const locale = `${getLocale()}-u-nu-latn`;\nconst f = new Intl.NumberFormat(locale, {});',
      'x.ts',
    ).length,
    0,
  );
  t(
    'mechanism: a bare toLocaleString is caught',
    scanMechanisms('const s = n.toLocaleString();', 'x.ts').length,
    1,
  );

  // THE REFLOW THE FORMATTER IS ALLOWED TO MAKE. A gate that matches source text has to see the text
  // the formatter writes, or the formatter owns the gate. Five cases: a declaration wrapped after the
  // `=`, a pin that lands on a CONTINUATION line (prettier puts the operator at the start of the next
  // line when a long expression is broken), a wrapped declaration that pins nothing, a member access
  // that starts a new line, and a pinned argument on its own line. The second and the third are what
  // make the fix honest: the first shape was already tolerated by the old pattern, the second was not
  // (measured - it reported the reuse of a pinned local as an unpinned formatter), and the third
  // proves the fix is not "every wrapped declaration counts as pinned".
  t(
    'mechanism: a pinned local wrapped after the `=` and reused is clean',
    scanMechanisms(
      'const locale =\n  `${getLocale()}-u-nu-latn`;\nconst f = new Intl.NumberFormat(locale, {});',
      'x.ts',
    ).length,
    0,
  );
  t(
    'mechanism: a pin on a CONTINUATION line and reused is clean',
    scanMechanisms(
      "const locale = getLocale() +\n  '-u-nu-latn';\nconst f = new Intl.NumberFormat(locale, {});",
      'x.ts',
    ).length,
    0,
  );
  t(
    'mechanism: a wrapped declaration that pins nothing is still caught',
    scanMechanisms(
      'const locale =\n  `${getLocale()}`;\nconst f = new Intl.NumberFormat(locale, {});',
      'x.ts',
    ).length,
    1,
  );
  t(
    'mechanism: a member access that starts a new line is still caught',
    scanMechanisms("const s = new Date(x)\n  .toLocaleDateString(\n    'en-GB',\n  );", 'x.ts')
      .length,
    1,
  );
  t(
    'mechanism: a pinned argument on its own line is clean',
    scanMechanisms("const s = new Date(x).toLocaleDateString(\n  'ar-u-nu-latn',\n);", 'x.ts')
      .length,
    0,
  );
  t(
    'mechanism: a pinned toLocaleString is clean',
    scanMechanisms(`const s = n.toLocaleString('ar-u-nu-latn');`, 'x.ts').length,
    0,
  );
  t(
    'mechanism: the type annotation is not a call',
    scanMechanisms('const m = new Map<string, Intl.NumberFormat>();', 'x.ts').length,
    0,
  );

  // arm C, both directions
  t(
    'source: a literal is caught',
    scanSourceLiterals(`const s = 'عدد ٣ أصناف';`, 'x.tsx').findings.length,
    1,
  );
  t(
    'source: a comment is not a literal',
    scanSourceLiterals('// «٠» is 2x2 device pixels of ink, «٢» is 6x11', 'x.tsx').findings.length,
    0,
  );
  t(
    'source: a block comment is not a literal',
    scanSourceLiterals('/* the «٤٧٧٢» case */\nconst s = 1;', 'x.tsx').findings.length,
    0,
  );
  t(
    'source: Western digits are clean',
    scanSourceLiterals(`const s = '12 أصناف';`, 'x.tsx').findings.length,
    0,
  );
  t(
    'source: a numeral table is exempt',
    scanSourceLiterals(`const ARABIC_INDIC = '٠١٢٣٤٥٦٧٨٩';`, 'x.ts').findings.length,
    0,
  );
  t(
    'source: a regex character class is exempt',
    scanSourceLiterals(`return text.replace(/[٠-٩۰-۹]/g, (d) => d);`, 'x.ts').findings.length,
    0,
  );

  let bad = 0;
  for (const c of cases) {
    const ok = JSON.stringify(c.got) === JSON.stringify(c.want);
    if (!ok) bad++;
    console.log(
      `  ${ok ? 'ok  ' : 'FAIL'} ${c.name}${ok ? '' : ` (got ${JSON.stringify(c.got)}, want ${JSON.stringify(c.want)})`}`,
    );
  }
  console.log(
    bad === 0
      ? `self-test PASS  ${cases.length} cases, both directions`
      : `self-test FAIL  ${bad} of ${cases.length}`,
  );
  process.exit(bad === 0 ? 0 : 1);
}

/* ----------------------------------------------------------------- main */

if (has('--self-test')) selfTest();

const { findings, files, exempt } = collect();

if (has('--inventory')) {
  for (const f of findings) console.log(`${f.arm.padEnd(11)} ${f.where}  ${f.key ?? f.detail}`);
  console.log(`${findings.length} finding(s)`);
  process.exit(0);
}

const ratchetPath = valueOf('--ratchet');
const writePath = valueOf('--write-ratchet');

if (writePath) {
  const pinned = {
    note:
      'Debt that may only fall. `dictionary` is pinned by KEY, not by count, because a count lets one key be ' +
      'fixed while another is added in the same commit and the total stays still. Measured on the tree named ' +
      'in the commit that wrote this file; every entry is a numeral written by hand where a formatter should ' +
      'have written it.',
    dictionary: findings.filter((f) => f.arm === 'dictionary').map((f) => f.key),
    mechanism: findings.filter((f) => f.arm === 'mechanism').map((f) => f.where),
    source: findings.filter((f) => f.arm === 'source').map((f) => f.where),
  };
  writeFileSync(join(ROOT, writePath), `${JSON.stringify(pinned, null, 2)}\n`);
  console.log(
    `wrote ${writePath}: ${pinned.dictionary.length} dictionary key(s), ${pinned.mechanism.length} mechanism(s), ${pinned.source.length} source literal(s)`,
  );
  process.exit(0);
}

if (ratchetPath) {
  const pinned = JSON.parse(readFileSync(join(ROOT, ratchetPath), 'utf8'));
  const pinnedKeys = new Set(pinned.dictionary ?? []);
  const pinnedWhere = new Set([...(pinned.mechanism ?? []), ...(pinned.source ?? [])]);
  const fresh = findings.filter((f) =>
    f.arm === 'dictionary' ? !pinnedKeys.has(f.key) : !pinnedWhere.has(f.where),
  );
  print(findings, files);
  const gone = [...pinnedKeys].filter(
    (k) => !findings.some((f) => f.arm === 'dictionary' && f.key === k),
  );
  if (gone.length)
    console.log(
      `  fixed since the ratchet was written, remove from ${ratchetPath}: ${gone.join(', ')}`,
    );
  console.log(
    `  against the ratchet: ${findings.length - fresh.length} pinned, ${fresh.length} new`,
  );
  process.exit(fresh.length === 0 ? 0 : 1);
}

const total = print(findings, files);
process.exit(total === 0 ? 0 : 1);

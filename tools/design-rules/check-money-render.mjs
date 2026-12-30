#!/usr/bin/env node
/**
 * A money value is rendered through the formatter, never printed as it arrives.
 *
 * THE INCIDENT. On 2026-12-18 the inventory lane found the same defect on two tabs in one night:
 * a stock value printed as `198200.12` - no currency, no thousands separator, no precision that
 * matches the rest of the app - on a screen whose whole subject is what the branch's stock is
 * worth. `formatMoney` already existed. Another tab on the same page already used it. The tabs
 * written later simply never went through it, and nothing said so.
 *
 * THE RULE. A text-position interpolation whose expression IS a money value is a finding: a bare
 * chain (`{row.total}`), a chain with a numeric method on the end (`{row.total.toFixed(2)}`, the
 * shape that shipped), or a template holding one of those (`` {`${row.amount}`} ``). The answer is
 * `formatMoney(value, currency)`, which carries the currency and the app's precision.
 *
 * WHAT DOES NOT COUNT, and why each one was decided rather than forgotten:
 *   a prop position      `value={row.amount}` hands the value to a component; a component that
 *                        formats it is right, and this rule cannot see inside it. Only the text
 *                        between two tags is a render - the check reads the position, not the name
 *   the formatter call   `{formatMoney(row.total, currency)}` is the answer, and so is a ternary
 *                        whose branches both go through it
 *   the formatter module apps/web/src/lib/ is where formatting belongs; the defect is formatting at
 *                        a screen
 *   a count, an id, a rate, a date, a name   `cash_count`, `sale_id`, `tax_rate`, `price_date`:
 *                        one segment that says "not money" is enough, which is why the name is read
 *                        a segment at a time instead of by substring
 *   a compound expression `{row.total > 0 && <Badge/>}` tests the value rather than printing it. A
 *                        rule that flagged it would be wrong often enough to be switched off
 *
 * The ratchet is per file and may only fall. The count is the backlog; a new render fails the gate.
 *
 * USAGE
 *   node tools/design-rules/check-money-render.mjs                      the rule: exit 1 on any hit
 *   node tools/design-rules/check-money-render.mjs --inventory          the survey, grouped by area
 *   node tools/design-rules/check-money-render.mjs --ratchet FILE       fail only above a recorded
 *                                                                       per-file count (may only fall)
 *   node tools/design-rules/check-money-render.mjs --write-ratchet FILE record today's count
 *   node tools/design-rules/check-money-render.mjs --self-test          prove the detector in both
 *                                                                       directions
 *   node tools/design-rules/check-money-render.mjs --only PATH          one file or one directory
 */
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { MONEY_FORMATTER, scanMoneyRenders } from './money.mjs';
import { stripCommentsKeepingLines } from './patterns.mjs';
import { staleRatchetEntries } from './ratchet.mjs';

const SELF = 'tools/design-rules/check-money-render.mjs';
const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

/** Where a file sits, for the inventory. First match wins; order is most specific first. */
const AREAS = [
  ['packages/ui (primitives, tokens)', /^packages\/ui\//],
  ['apps/web screens', /^apps\/web\/src\/app\//],
  ['apps/web components', /^apps\/web\/src\/components\//],
  ['apps/web lib', /^apps\/web\/src\/lib\//],
  ['apps/mobile', /^apps\/mobile\//],
  ['apps/desktop (electron pages)', /^apps\/desktop\//],
  ['harness', /^apps\/web\/harness\//],
  ['tooling', /^tools\//],
];

function areaOf(rel) {
  for (const [name, pattern] of AREAS) if (pattern.test(rel)) return name;
  return 'other';
}

/** A screen the product ships. Tests, harness, scripts, tooling and the formatter module are counted. */
function enforced(rel) {
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(rel)) return false;
  if (/^apps\/web\/harness\//.test(rel)) return false;
  if (/^apps\/web\/scripts\//.test(rel)) return false;
  if (/^tools\//.test(rel)) return false;
  if (/^apps\/web\/src\/lib\//.test(rel)) return false;
  return true;
}

const IGNORED_DIRS = new Set([
  // A SCORING SCRIPT IS NOT A PRODUCT SURFACE. skills/design-hillclimb/scripts/council.mjs was inside
  // this walk and two of the four findings this gate reported were in it: an instrument that charges a
  // judge's own script for printing a number without its unit is measuring the wrong population, which
  // is the same defect as a gate that reads a subset and calls it coverage - one layer over.
  'skills',
  'node_modules',
  '.git',
  '.next',
  '.turbo',
  'dist',
  'build',
  'coverage',
  'out',
  'evidence',
]);
const SOURCE = /\.(ts|tsx|js|jsx|mjs|cjs)$/;

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    if (IGNORED_DIRS.has(entry)) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (SOURCE.test(entry)) out.push(relative(ROOT, full));
  }
  return out;
}

const lineAt = (text, index) => text.slice(0, index).split('\n').length;

/** Scan one file's text. Returns hits with file, line, literal and category. */
export function scanFile(rel, raw) {
  const text = stripCommentsKeepingLines(raw);
  return scanMoneyRenders(text)
    .map((hit) => ({ ...hit, file: rel, line: lineAt(text, hit.index) }))
    .sort((a, b) => a.index - b.index);
}

/**
 * THE API SENDS MONEY AS A FORMATTED STRING, and a detector that only reads names cannot tell the difference
 * between `{receipt.total}` (a string the server formatted, currency symbol in the next cell) and
 * `{row.total}` (a number that would print raw). Declared types can: apps/web/src/lib/api.ts says
 * `total: string` for a receipt and `total: number` elsewhere, so a property declared string-only is money
 * formatted upstream and is listed rather than failed, while a field declared number - or declared both ways -
 * stays a finding.
 *
 * This is a rule fix, not an exception list: it reads the same declarations a reader would, and a new field
 * is classified by its type with nothing to register.
 */
function declaredMoneyTypes() {
  // ALSO INTERFACE-AWARE, because one name can be money in two shapes: `total: string` on a receipt (the
  // server formatted it) and `total: number` on a report row (it must be formatted here). A name-only map
  // cannot tell them apart, so the map is kept per interface as well as globally.
  const types = new Map();
  for (const rel of ['apps/web/src/lib/api.ts', 'apps/mobile/src/api/types.ts']) {
    let text = '';
    try {
      text = stripCommentsKeepingLines(readFileSync(join(ROOT, rel), 'utf8'));
    } catch {
      continue;
    }
    let iface = null;
    for (const line of text.split('\n')) {
      const open = /^export interface (\w+)/.exec(line);
      if (open) iface = open[1];
      const close = /^\}/.test(line);
      const m = /^\s{2,}([a-z_][a-z0-9_]*)\??:\s*([^;\n]+);/.exec(line);
      if (!m) {
        if (close) iface = null;
        continue;
      }
      const base = /number/.test(m[2]) ? 'number' : /string/.test(m[2]) ? 'string' : null;
      if (!base) continue;
      const seen = types.get(m[1]) ?? new Set();
      seen.add(base);
      types.set(m[1], seen);
      if (iface) {
        const key = `${iface}.${m[1]}`;
        const kinds = types.get(key) ?? new Set();
        kinds.add(base);
        types.set(key, kinds);
      }
    }
  }
  return types;
}

/** The property name an expression prints, for a bare chain or a String(...) coercion. */
function printedField(literal) {
  const expr = literal.replace(/^\{/, '').replace(/\}$/, '').trim();
  const m = /^(?:String\()?([A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)+)\)?$/.exec(expr);
  return m ? m[1].split('.').pop().replace(/\?$/, '') : null;
}

// ---------------------------------------------------------------------------------------------
// THE PYTHON SIDE: a print surface is a money surface, and it was outside this rule's population.
// ---------------------------------------------------------------------------------------------
/**
 * The printed receipt showed «1200.00» where every screen showed «1,200.00», on all five figures, because
 * apps/api/src/pharmaos_api/printing/escpos.py formatted money with f"{amount:.2f} {symbol}" - a format spec
 * with no grouping. check:money swept app pages, and the receipt template was never in its population: the same
 * disease as the nine check files nothing invoked and the page sweep that missed the roles page, one layer down.
 *
 * THE RULE HERE IS THE SAME RULE, READ IN ANOTHER LANGUAGE: a money value formatted for a human with a numeric
 * spec that has no grouping separator is a finding. It reads Python only because that is where the print
 * surfaces live; a CSV export or a label builder in another language is the next place to look, and it should be
 * added the same way rather than assumed covered.
 */
const PY_MONEY_NAME =
  /(amount|total|subtotal|price|discount|tax|change|tendered|balance|cost|value|shortfall)/i;

export function scanPythonMoney(text) {
  const findings = [];
  const lines = stripCommentsKeepingLines(text).split('\n');
  lines.forEach((line, index) => {
    // f"{expr:,.2f}" is the answer; f"{expr:.2f}" is the defect. Only specs with a precision are read, so a
    // plain {value} in a log line is not a money render.
    for (const m of line.matchAll(/\{([^{}:]+):([^}]*\.[0-9]+f)\}/g)) {
      const [, expr, spec] = m;
      if (spec.includes(',')) continue;
      if (!PY_MONEY_NAME.test(expr)) continue;
      findings.push({ line: index + 1, literal: `{${expr}:${spec}}` });
    }
    for (const m of line.matchAll(
      /format\(\s*([A-Za-z_][\w.]*)\s*,\s*['"]([^'"]*\.[0-9]+f)['"]\s*\)/g,
    )) {
      const [, expr, spec] = m;
      if (spec.includes(',')) continue;
      if (!PY_MONEY_NAME.test(expr)) continue;
      findings.push({ line: index + 1, literal: `format(${expr}, '${spec}')` });
    }
  });
  return findings;
}

const REMEDY =
  'formatMoney(value, currency) from apps/web/src/lib/format - a money value carries its currency and the app decides the precision; formatAmount(value) where the column header states the currency once';

// ---------------------------------------------------------------------------------------------
// The run
// ---------------------------------------------------------------------------------------------

function main(argv) {
  const flag = (name) => argv.includes(`--${name}`);
  const option = (name) => {
    const i = argv.indexOf(`--${name}`);
    return i === -1 ? null : argv[i + 1];
  };

  if (flag('self-test')) return selfTest();

  const only = option('only');
  const files = walk(ROOT).filter(
    (rel) =>
      rel !== SELF && // the detector is not a subject of its own rule: its strings are the proof
      (only ? rel === only || rel.startsWith(only.replace(/\/$/, '') + '/') : true),
  );
  // the guard moved below: the print arm is part of the population, so `--only` on a receipt module must be
  // able to reach it instead of reporting an empty sweep.

  // THE PRINT SURFACES. Python modules under apps/api/src are part of this rule's population now: the receipt
  // is the one money document that leaves the shop, and it was outside the sweep.
  const pyWalk = (dir, out = []) => {
    for (const entry of readdirSync(dir)) {
      if (IGNORED_DIRS.has(entry) || entry === '__pycache__') continue;
      const full = join(dir, entry);
      if (statSync(full).isDirectory()) pyWalk(full, out);
      else if (entry.endsWith('.py')) out.push(full);
    }
    return out;
  };
  // ONLY THE PRINT SURFACES. An API response that serialises a Decimal as "1200.00" is a wire format, not a
  // render: the client prints it with the currency in its own cell and formatMoney decides the grouping. The
  // document that leaves the shop is built here, in apps/api/src/pharmaos_api/printing, and that is what this
  // arm reads. Anything else that builds print or export text belongs on this list by name, not by accident.
  const pythonFiles = pyWalk(resolve(ROOT, 'apps/api/src/pharmaos_api/printing')).filter((abs) => {
    // `--only` is the auditor's one way to point this rule at a single subject, and it did not reach this arm:
    // `--only apps/api/src/pharmaos_api/printing/escpos.py` exited 2 with 'scanned no files', which reads as
    // "the receipt is not covered" from inside the arm that covers it. The filter is the same one the JS walk
    // uses, applied to the other half of the population.
    if (!only) return true;
    const rel = abs.replace(`${ROOT}/`, '');
    return rel === only || rel.startsWith(only.replace(/\/$/, '') + '/');
  });
  if (!files.length && !pythonFiles.length) {
    console.error('✖ scanned no files - the walk found nothing, so a pass would mean nothing');
    return 2;
  }
  const pythonFindings = [];
  for (const rel of pythonFiles) {
    const abs = resolve(ROOT, rel);
    for (const hit of scanPythonMoney(readFileSync(abs, 'utf8'))) {
      pythonFindings.push({
        file: rel.replace(`${ROOT}/`, ''),
        line: hit.line,
        literal: hit.literal,
        category: 'money-python',
      });
    }
  }

  const declared = declaredMoneyTypes();
  const violations = [];
  for (const rel of files) {
    for (const hit of scanFile(rel, readFileSync(join(ROOT, rel), 'utf8'))) {
      const field = printedField(hit.literal);
      // The object's own declared interface wins when the file names one (`receipt: InvoiceReceipt`).
      const objectName = field
        ? (hit.literal.match(/\{?\s*(?:String\()?([A-Za-z_$][\w$]*)\./) ?? [])[1]
        : null;
      const ifaceMatch = objectName
        ? new RegExp(`\\b${objectName}\\s*[?:]\\s*([A-Z][A-Za-z0-9_]*)`).exec(
            readFileSync(join(ROOT, rel), 'utf8'),
          )
        : null;
      const ifaceKinds = field && ifaceMatch ? declared.get(`${ifaceMatch[1]}.${field}`) : null;
      const kinds = ifaceKinds ?? (field ? declared.get(field) : null);
      // Declared string and never number: the server formatted it, so printing it is correct.
      const upstream =
        kinds !== null && kinds !== undefined && kinds.size === 1 && kinds.has('string');
      violations.push({
        ...hit,
        category: upstream ? 'money-upstream' : hit.category,
        enforced: enforced(rel),
        area: areaOf(rel),
      });
    }
  }

  const inventory = flag('inventory');
  const ratchetPath = option('ratchet');
  const writePath = option('write-ratchet');
  // A bare local is listed, not failed: `{value}` inside a presentational component prints a string
  // its caller already formatted, and the check cannot see the caller. Everything else is the rule.
  // A value declared string-only in the API types is money the server formatted; printing it is correct, so
  // it is listed (money-upstream) rather than counted as debt. The rule reads the declaration, so a field
  // declared number - or declared both ways in two interfaces - stays a finding.
  const failing = violations.filter(
    (v) => v.enforced && v.category !== 'money-local' && v.category !== 'money-upstream',
  );
  const upstream = violations.filter((v) => v.enforced && v.category === 'money-upstream');
  // The Python findings are their own list so the inventory names the language it read.
  for (const hit of pythonFindings)
    failing.push({ ...hit, enforced: true, area: 'apps/api (print surfaces)' });
  const locals = violations.filter((v) => v.enforced && v.category === 'money-local');
  const counted = violations.filter((v) => !v.enforced);

  if (inventory) {
    printInventory(failing, locals, counted, files.length + pythonFiles.length, upstream);
    return 0;
  }

  if (writePath) {
    const counts = {};
    for (const v of failing) counts[v.file] = (counts[v.file] ?? 0) + 1;
    const sorted = Object.fromEntries(
      Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)),
    );
    writeFileSync(join(ROOT, writePath), `${JSON.stringify(sorted, null, 2)}\n`);
    console.log(
      `wrote ${writePath}: ${failing.length} bare money render(s) in ${Object.keys(sorted).length} file(s)`,
    );
    return 0;
  }

  if (ratchetPath) {
    const budget = JSON.parse(readFileSync(join(ROOT, ratchetPath), 'utf8'));
    const byFile = new Map();
    for (const v of failing) {
      if (!byFile.has(v.file)) byFile.set(v.file, []);
      byFile.get(v.file).push(v);
    }
    const gained = [];
    const problems = [];
    for (const [file, hits] of byFile) {
      const max = budget[file] ?? 0;
      if (hits.length > max) gained.push({ file, hits, max, added: hits.length - max });
      else if (hits.length < max)
        problems.push(
          `${file} declares ${hits.length}, ratchet ${max} - lower it to ${hits.length} with --write-ratchet`,
        );
    }
    problems.push(...staleRatchetEntries(budget, byFile));

    if (gained.length) {
      const total = [...byFile.values()].reduce((sum, hits) => sum + hits.length, 0);
      const ceiling = Object.values(budget).reduce((sum, n) => sum + n, 0);
      for (const entry of gained) {
        console.error(
          `\n✖ ${entry.file} gained ${entry.added} bare money render(s) (now ${entry.hits.length}, ratchet ${entry.max})`,
        );
        for (const hit of entry.hits)
          console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
        console.error(`  → ${REMEDY}`);
      }
      console.error(
        `\n✖ the total is now ${total} render(s) in ${byFile.size} file(s); ${ratchetPath} allows ${ceiling}. ` +
          'The ratchet may only fall - a money value printed as it arrives carries no currency.',
      );
      return 1;
    }
    for (const problem of problems) console.error(`  ${problem}`);
    if (problems.length) {
      console.error(`✖ ${problems.length} file(s) disagree with the ratchet in ${ratchetPath}`);
      return 1;
    }
    // AN EMPTY RATCHET IS A PAID DEBT, NOT AN EMPTY POPULATION. With every line paid this printed
    // '0 bare money render(s) in 0 file(s), 0 measured' - indistinguishable from a sweep that looked at
    // nothing, which is exactly the shape a reader is right to distrust. It now says what the ratchet still
    // allows by name, how many files were actually scanned, and how many bare renders the scan found.
    const total = Object.values(budget).reduce((sum, n) => sum + n, 0);
    const named = Object.keys(budget);
    console.log(
      `✓ no file is above its ratchet: ${total} bare money render(s) allowed, ${named.length ? `named: ${named.join(', ')}` : 'in no file - every line of this debt is paid'}; ${files.length + pythonFiles.length} file(s) scanned, ${failing.length} bare render(s) found`,
    );
    return 0;
  }

  if (!failing.length) {
    console.log(
      `✓ every money value goes through the formatter (${files.length + pythonFiles.length} files scanned; ${counted.length} in lib, tests and tooling)`,
    );
    return 0;
  }
  const byFile = new Map();
  for (const v of failing) {
    if (!byFile.has(v.file)) byFile.set(v.file, []);
    byFile.get(v.file).push(v);
  }
  for (const [file, hits] of byFile) {
    console.error(`\n${file}  (${hits.length} render${hits.length === 1 ? '' : 's'})`);
    for (const hit of hits)
      console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
    console.error(`  → ${REMEDY}`);
  }
  console.error(
    `\n✖ ${failing.length} money value(s) printed as they arrive, in ${byFile.size} file(s). ` +
      'A number without its currency is a number a person has to guess the meaning of.',
  );
  return 1;
}

function printInventory(enforcedHits, locals, otherHits, scanned, upstream = []) {
  console.log(
    `scanned ${scanned} files; ${enforcedHits.length} render(s) in shipped screens, ${locals.length} bare local(s) listed, ${otherHits.length} in lib, tests and tooling\n`,
  );
  const byArea = new Map();
  for (const hit of enforcedHits) {
    if (!byArea.has(hit.area)) byArea.set(hit.area, []);
    byArea.get(hit.area).push(hit);
  }
  for (const [area, hits] of [...byArea.entries()].sort((a, b) => b[1].length - a[1].length)) {
    const files = new Set(hits.map((h) => h.file));
    const kinds = [...new Set(hits.map((h) => h.category))].join(', ');
    console.log(
      `${area.padEnd(34)} ${String(hits.length).padStart(4)} in ${String(files.size).padStart(2)} files  (${kinds}; gate)`,
    );
    for (const hit of hits)
      console.log(`    ${hit.file}:${hit.line}  ${hit.literal}  [${hit.category}]`);
    console.log('');
  }
  if (upstream.length) {
    console.log(
      'formatted upstream, listed not failed (the API type declares the field a string, so the server formatted it):',
    );
    for (const hit of upstream) console.log(`    ${hit.file}:${hit.line}  ${hit.literal}`);
    console.log('');
  }
  if (locals.length) {
    console.log(
      'a bare local, listed not failed (the component received a value its caller formatted):',
    );
    for (const hit of locals) console.log(`    ${hit.file}:${hit.line}  ${hit.literal}`);
    console.log('');
  }
  if (otherHits.length) {
    console.log('counted only, not failed (lib, tests, tooling):');
    for (const hit of otherHits) console.log(`    ${hit.file}:${hit.line}  ${hit.literal}`);
  }
}

// ---------------------------------------------------------------------------------------------
// The proof: every shape the detector must catch, and every shape it must not
// ---------------------------------------------------------------------------------------------

function selfTest() {
  const cases = [
    // what counts: a money value in the position a person reads
    ['<td>{row.total}</td>', 'money-bare', true],
    ['<td>{item.line_total}</td>', 'money-bare', true],
    ['<span>{detail?.balance}</span>', 'money-bare', true],
    ['<Ltr>{row.amount}</Ltr>', 'money-bare', true],
    ['<td>{row.total.toFixed(2)}</td>', 'money-method', true], // the shape that shipped
    ['<td>{row.price.toLocaleString()}</td>', 'money-method', true],
    ['<td>{`${row.amount}`}</td>', 'money-template', true],
    ['<td>{String(row.total)}</td>', 'money-coerced', true],
    ['<td>{Number(row.amount)}</td>', 'money-coerced', true],
    ['<p>{value}</p>', 'money-local', true], // listed, never failed - see the filter in main
    ['<span>{detail.subtotal} {detail.currency_code}</span>', 'money-bare', true], // text after, not a tag
    ['<p>Total: {row.total} EGP</p>', 'money-bare', true], // a unit written by hand
    ["<p>{t('x')}: {row.total}</p>", 'money-bare', true], // a previous interpolation in the same run
    ["<p>{t('x')} ({t('y')}) {row.amount}</p>", 'money-bare', true],
    // what does not: the formatter, the prop position, the wrong kind of name, a test not a render
    ['<td>{formatMoney(row.total, currency)}</td>', null, false],
    ['<td>{formatAmount(row.total)}</td>', null, false],
    ['<td>{row.total === null ? "-" : formatMoney(row.total, "EGP")}</td>', null, false],
    ['<Money value={row.amount} />', null, false], // a prop is a handoff, not a render
    ['<Card amount={detail.total} />', null, false],
    ['<td>{row.cash_count}</td>', null, false], // a count is not money
    ['<td>{sale.id}</td>', null, false],
    ['<td>{row.tax_rate}</td>', null, false],
    ['<td>{b.price_date}</td>', null, false],
    ['<td>{t("money.total")}</td>', null, false], // a key, not a value
    ['{row.total > 0 && <Badge />}', null, false], // a test, not a render
    ['<td>{row.total && row.currency}</td>', null, false],
    ['// was <td>{row.total}</td>, now formatted', null, false],
    ['<td>{row.name}</td>', null, false],
    ['<td className="p-2">{row.qty}</td>', null, false],
    ['<td>{currencySymbol(currency)}</td>', null, false],
    ['onClick={() => { setOpen(true); }}', null, false], // an arrow block is not a text run
    ['{items.map((i) => { return i; })}', null, false],
    ['useEffect(() => { tick(); }, []);', null, false],
  ];
  let bad = 0;
  for (const [source, expected, shouldCount] of cases) {
    const hits = scanMoneyRenders(stripCommentsKeepingLines(source));
    const matched = expected ? hits.some((hit) => hit.category === expected) : false;
    const ok = shouldCount ? matched : hits.length === 0;
    if (!ok) {
      bad += 1;
      console.error(
        `✖ ${shouldCount ? 'missed' : 'false positive'}: ${source}\n    expected ${expected ?? 'nothing'}, got ${
          hits.map((h) => h.category).join(', ') || 'nothing'
        }`,
      );
    }
  }
  // The enforcement boundary is part of the rule: the formatter module and a test are not findings.
  const boundary = [
    ['apps/web/src/lib/format.ts', false],
    ['apps/web/src/app/(app)/reports/page.tsx', true],
    ['apps/web/src/components/till-z-report.tsx', true],
    ['packages/ui/src/money.tsx', true],
    ['apps/web/src/app/(app)/reports/page.test.tsx', false],
  ];
  for (const [rel, shouldEnforce] of boundary) {
    if (enforced(rel) !== shouldEnforce) {
      bad += 1;
      console.error(
        `✖ enforcement: ${rel} should be ${shouldEnforce ? 'enforced' : 'counted only'}`,
      );
    }
  }
  // The exemption has to be exact, or a lookalike quietly becomes the answer.
  const exemption = [
    ['formatMoney(', true],
    ['formatAmount(', true],
    ['formatMoneyHalfEven(', true],
    ['myFormatMoney(', false],
    ['formatMoneyish(', false],
    ['reformatAmount(', false],
  ];
  for (const [call, shouldExempt] of exemption) {
    if (MONEY_FORMATTER.test(call) !== shouldExempt) {
      bad += 1;
      console.error(`✖ formatter exemption: ${call} should ${shouldExempt ? '' : 'not '}exempt`);
    }
  }
  // A bare local never fails, whatever its name - the gate's filter is part of the rule.
  if (!scanMoneyRenders('<p>{value}</p>').every((hit) => hit.category === 'money-local')) {
    bad += 1;
    console.error('✖ a bare local must be listed, not failed');
  }
  if (bad) {
    console.error(`\n✖ self-test: ${bad} case(s) failed`);
    return 1;
  }
  console.log(`✓ self-test: ${cases.length + boundary.length} cases, 0 failed`);
  return 0;
}

process.exitCode = main(process.argv.slice(2));

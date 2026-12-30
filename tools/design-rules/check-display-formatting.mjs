#!/usr/bin/env node
/**
 * A screen does not format its own date, number or money.
 *
 * Five sites printed a raw ISO date to a screen, a shortage quantity printed `10.000` where the screen
 * beside it printed `300`, and `mm/dd/yyyy` appeared inside an Arabic page out of a browser-native
 * input. Every one of those is the same defect: the formatting decision was made at the call site
 * instead of in the one module that owns it, so the same value read differently on two screens and
 * neither of them could be fixed by fixing the other.
 *
 * apps/web/src/lib/format.ts is the module that owns it: formatDate, formatDateTime, formatMoney,
 * formatAmount, formatCount, formatPercent, formatQty, formatDeduction, formatMoneyHalfEven. A screen
 * calls one of those. A screen that calls Intl, toFixed or toLocale* has opened a second formatter.
 *
 * WHAT COUNTS, in shipped screens and components:
 *   date        toISOString, toLocaleDateString, toLocaleTimeString, toLocaleString,
 *               new Intl.DateTimeFormat
 *   number      toFixed, new Intl.NumberFormat
 *   percent     a percent sign glued to a rendered expression - `{percent}%`, `${x}%` - because the
 *               number beside the unit is the number the reader compares down a column
 *   raw date    a date-shaped value interpolated into JSX with no formatter: `{row.expiry_date}`
 *
 * WHAT DOES NOT COUNT, and why each one is decided rather than forgotten:
 *   the formatter  apps/web/src/lib/format.ts, and the rest of lib: that is where a formatter belongs.
 *                  It is counted in the inventory and never fails - the defect is formatting AT a
 *                  screen, and a number in lib that never reaches a screen cannot be one
 *   machine key    `todayKey()` in lib/format.ts is the yyyy-mm-dd day key an <input type="date"> and a
 *                  query parameter both need: a machine value, not a display value, and allowed by name
 *                  rather than by a list. `new Date().toISOString().slice(0, 10)` was allowed here too
 *                  until 2026-12-18, when it turned out to be the UTC day: four screens defaulted a
 *                  return, an expense and a report range with it, and in Cairo that is yesterday's date
 *                  between 00:00 and 02:00. check-date-format.mjs now fires on that shape, so this file
 *                  points at the same function instead of disagreeing with it
 *   tests          a fixture asserts on a formatted string; it does not render a screen
 *   money          NOT THIS CHECK'S QUESTION ANY MORE. It used to list bare money renders without
 *                  failing on them, on the theory that a column header might state the currency once.
 *                  That theory cost two tabs in one night, so money has its own gate now
 *                  (tools/design-rules/check-money-render.mjs) which fails on a raw render and has a
 *                  ratchet. Both use the same detector in tools/design-rules/money.mjs, because two
 *                  scans of one question is how two answers start to disagree. See
 *                  packages/ui/src/money-render.md
 *
 * USAGE
 *   node tools/design-rules/check-display-formatting.mjs                 the rule: exit 1 on any hit
 *   node tools/design-rules/check-display-formatting.mjs --inventory     the survey, grouped by area
 *   node tools/design-rules/check-display-formatting.mjs --ratchet FILE  fail only above a recorded
 *                                                                        per-file count (may only fall)
 *   node tools/design-rules/check-display-formatting.mjs --write-ratchet FILE
 *   node tools/design-rules/check-display-formatting.mjs --self-test     prove the detector in both
 *                                                                        directions
 *   node tools/design-rules/check-display-formatting.mjs --only PATH     scan one file or subtree
 *
 * The rule this enforces, with the defects that motivated it: packages/ui/src/display-formatting.md
 *
 * A RULE THAT GENERATES ITS OWN VIOLATIONS. This gate counted `toFixed(` at a call site for a year while the
 * module it points at had formatMoney (a symbol), formatAmount (grouped) and formatQty - and NONE of them can
 * go into an `<input value>`, because a grouped or symbolised string does not parse back. So the rule asked for
 * something the module did not offer and six POS sites wrote `toFixed` by hand. That is not six careless
 * authors, it is one missing name: `toInputAmount` now exists in src/lib/format.ts, and the next red on this
 * rule should be answered by asking what shape is missing before it is answered by rewriting the seventh site.
 */
/* this is a gate: its report is stdout. The path rule in eslint.config.mjs says this once for tools/**; a per-file directive
   here would be a second copy of it, and a directive that suppresses nothing is worse than none. */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

import { stripCommentsKeepingLines } from './patterns.mjs';
import { staleRatchetEntries } from './ratchet.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SELF = 'tools/design-rules/check-display-formatting.mjs';

// ---------------------------------------------------------------------------------------------
// The vocabulary
// ---------------------------------------------------------------------------------------------

/** A call that turns an instant into text at the call site. */
const DATE =
  /\btoISOString\(|\btoLocaleDateString\(|\btoLocaleTimeString\(|\btoLocaleString\(|\bnew Intl\.DateTimeFormat\(/g;

/** A call that turns a number into text at the call site. */
const NUMBER = /\btoFixed\(|\bnew Intl\.NumberFormat\(/g;

/** A percent sign glued to a rendered expression: `{percent}%` or `${x}%`. */
const PERCENT = /\}%/g;

/**
 * A value interpolated into JSX in child position: `>` then `{expr}`. Attribute positions are excluded
 * on purpose - `value={total}` on an input is a form field, and `key={`${a}-${b}`}` is not text.
 */
const JSX_CHILD = /(?<=>)\s*\{\s*([A-Za-z_$][\w$.?]*)\s*\}/g;

/** A name that holds a date rather than text. */
const DATE_NAME = /(?:_at|_date|expiry|date|_on)$/i;

/** A formatter call anywhere in an expression means the expression is already formatted. */
const FORMATTER =
  /format(?:Date|DateTime|Money|Amount|Count|Percent|Qty|Deduction|MoneyHalfEven)\s*\(|currencySymbol\s*\(/;

/** The files that ARE the formatter, and the one conversion helper that is not a display value. */
const EXEMPT = [
  {
    pattern: /^apps\/web\/src\/lib\//,
    why: 'lib is where a formatter belongs; the defect is formatting at a screen',
  },
  {
    pattern: /^apps\/web\/src\/app\/\(app\)\/pos\/stock-issues\.ts$/,
    why: 'milli-unit arithmetic: the result is an integer count of thousandths used for stock maths, never shown to a person',
  },
  {
    pattern: /^apps\/web\/src\/app\/\(app\)\/system-health\/page\.tsx$/,
    why: 'sizeAr is a formatter that lives in the screen because its unit words are translated keys (health.unit_b, unit_kb...), which lib/format cannot call: toFixed is the primitive that picks 0 or 1 decimals for a byte count, and the number it produces is Latin by decision while the unit is an Arabic word',
  },
  {
    pattern: /^apps\/web\/src\/components\/backup-key-notice\.tsx$/,
    why: 'the two toISOString calls write an acknowledgement timestamp into localStorage and read it back for an age comparison; neither value is ever rendered, so there is no display format to apply',
  },
];

/** Where a file sits, for the inventory. */
const AREAS = [
  ['apps/web screens', /^apps\/web\/src\/app\//],
  ['apps/web components', /^apps\/web\/src\/components\//],
  ['packages/ui (primitives, tokens)', /^packages\/ui\//],
  ['apps/web lib', /^apps\/web\/src\/lib\//],
  ['apps/mobile', /^apps\/mobile\//],
  ['apps/desktop (electron pages)', /^apps\/desktop\//],
  ['harness', /^apps\/web\/harness\//],
  ['web scripts', /^apps\/web\/scripts\//],
  ['tooling', /^tools\//],
];

const IGNORED_DIRS = new Set([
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

function areaOf(rel) {
  for (const [name, pattern] of AREAS) if (pattern.test(rel)) return name;
  return 'other';
}

function exempt(rel) {
  return EXEMPT.find((entry) => entry.pattern.test(rel)) ?? null;
}

/** A screen the product ships. */
function enforced(rel) {
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(rel)) return false;
  if (exempt(rel)) return false;
  if (/^apps\/web\/src\/app\//.test(rel)) return true;
  if (/^apps\/web\/src\/components\//.test(rel)) return true;
  if (/^packages\/ui\/src\//.test(rel)) return true;
  return false;
}

/** EVERY ENFORCED FILE GETS A LINE, INCLUDING THE ONES WITH NOTHING TO REPORT. A gate that prints only
 * findings cannot distinguish "this file is clean" from "this file is not in the population", and tonight
 * that difference decided a score: "roles is clean" was an inference from silence, and two lanes measuring
 * different heads each reported the other's file as the finding. The population here is the shipped screens,
 * because those are the files a hit is enforced in; a file whose hits are not enforced would report a count
 * nobody acts on. --no-per-file suppresses it. */
function printPerFile(files, counts) {
  for (const rel of files) {
    const n = counts.get(rel) ?? 0;
    console.log(`  ${String(n).padStart(3)} hit(s)  ${rel}${n === 0 ? '  (clean)' : ''}`);
  }
}

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    if (IGNORED_DIRS.has(entry)) continue;
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) walk(full, out);
    else if (SOURCE.test(entry)) out.push(relative(ROOT, full));
  }
  return out;
}

const lineAt = (text, index) => text.slice(0, index).split('\n').length;

// ---------------------------------------------------------------------------------------------
// The detector
// ---------------------------------------------------------------------------------------------

/**
 * Is this call already the argument of the app's own formatter? `formatMoney(x.toFixed(2), currency)`
 * and `formatDateTime(new Date().toISOString())` both format through the one module; the inner call is a
 * conversion on the way there, not a second formatter. The check looks back for the call and makes sure
 * it has not closed before the match.
 */
function insideFormatterCall(text, index) {
  // Walk back over balanced parens to the call this expression sits inside.
  let depth = 0;
  for (let i = index - 1; i >= 0 && index - i < 240; i -= 1) {
    const c = text[i];
    if (c === ')') depth += 1;
    else if (c === '(') {
      if (depth === 0)
        return /format(?:Date|DateTime|Money|Amount|Count|Percent|Qty|Deduction|MoneyHalfEven)$/.test(
          text.slice(Math.max(0, i - 24), i).trimEnd(),
        );
      depth -= 1;
    }
  }
  return false;
}

/**
 * A formatting call, unless it is the machine key or an argument of the app's formatter.
 * `toISOString().slice(0, 10)` is the ISO day an input and a query parameter both take; it is not a
 * date a person reads.
 */
export function formattingCalls(text) {
  const found = [];
  for (const match of text.matchAll(DATE)) {
    if (match[0] === 'toISOString(') {
      const after = text.slice(match.index + match[0].length, match.index + match[0].length + 16);
      if (/^\)\.slice\(0,\s*10\)/.test(after)) continue; // the machine key
    }
    if (insideFormatterCall(text, match.index)) continue;
    found.push({ index: match.index, literal: match[0], category: 'date-format' });
  }
  for (const match of text.matchAll(NUMBER)) {
    if (insideFormatterCall(text, match.index)) continue;
    found.push({ index: match.index, literal: match[0], category: 'number-format' });
  }
  return found;
}

/** A percent glued to an expression that was formatted at the call site. */
export function gluedPercent(text) {
  return [...text.matchAll(PERCENT)].map((match) => ({
    index: match.index,
    literal: '…}%',
    category: 'percent-glued',
  }));
}

/** A date-shaped value interpolated into JSX with no formatter. */
export function bareValues(text) {
  const found = [];
  for (const match of text.matchAll(JSX_CHILD)) {
    const expr = match[1];
    const index = match.index + match[0].indexOf(expr);
    if (FORMATTER.test(match[0])) continue;
    if (DATE_NAME.test(expr)) found.push({ index, literal: `{${expr}}`, category: 'raw-date' });
  }
  return found;
}

/** What to write instead. */
function remedyFor(categories) {
  const parts = new Set(categories);
  const advice = [];
  if (parts.has('date-format') || parts.has('raw-date'))
    advice.push('formatDate() / formatDateTime() from apps/web/src/lib/format');
  if (parts.has('number-format'))
    advice.push(
      'formatCount() / formatQty() / formatAmount() - the one module that decides precision',
    );
  if (parts.has('percent-glued'))
    advice.push('formatPercent() - it carries the % and the precision');
  if (parts.has('money'))
    advice.push('formatMoney() / formatAmount() - a money value carries its currency');
  return advice.join('; ');
}

export function scanFile(rel, raw) {
  const text = stripCommentsKeepingLines(raw);
  const hits = [...formattingCalls(text), ...gluedPercent(text), ...bareValues(text)];
  return hits
    .map((hit) => ({ ...hit, file: rel, line: lineAt(text, hit.index) }))
    .sort((a, b) => a.index - b.index);
}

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
      rel !== SELF && (only ? rel === only || rel.startsWith(only.replace(/\/$/, '') + '/') : true),
  );
  if (!files.length) {
    console.error('✖ scanned no files - the walk found nothing, so a pass would mean nothing');
    return 2;
  }

  const violations = [];
  const exempted = [];
  for (const rel of files) {
    const hits = scanFile(rel, readFileSync(join(ROOT, rel), 'utf8'));
    if (!hits.length) continue;
    const rule = exempt(rel);
    if (rule) {
      exempted.push({ rel, why: rule.why, count: hits.length });
      continue;
    }
    for (const hit of hits) violations.push({ ...hit, enforced: enforced(rel), area: areaOf(rel) });
  }

  const inventory = flag('inventory');
  const ratchetPath = option('ratchet');
  const writePath = option('write-ratchet');
  const failing = violations.filter((v) => v.enforced);

  const perFileCounts = new Map();
  for (const v of failing) perFileCounts.set(v.file, (perFileCounts.get(v.file) ?? 0) + 1);
  const population = files.filter((rel) => enforced(rel));
  const perFile = !flag('no-per-file');
  const done = (code) => {
    if (perFile) printPerFile(population, perFileCounts);
    return code;
  };

  if (inventory) {
    printInventory(
      failing,
      violations.filter((v) => !v.enforced),
      exempted,
      files.length,
    );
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
      `wrote ${writePath}: ${failing.length} formatting hit(s) in ${Object.keys(sorted).length} file(s)`,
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
          `\n✖ ${entry.file} gained ${entry.added} formatting hit(s) (now ${entry.hits.length}, ratchet ${entry.max})`,
        );
        for (const hit of entry.hits)
          console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
        console.error(`  → ${remedyFor(entry.hits.map((hit) => hit.category))}`);
      }
      console.error(
        `\n✖ the total is now ${total} hit(s) in ${byFile.size} file(s); ${ratchetPath} allows ${ceiling}. ` +
          'The ratchet may only fall.',
      );
      return done(1);
    }
    for (const problem of problems) console.error(`  ${problem}`);
    if (problems.length) {
      console.error(`✖ ${problems.length} file(s) disagree with the ratchet in ${ratchetPath}`);
      return done(1);
    }
    const total = Object.values(budget).reduce((sum, n) => sum + n, 0);
    console.log(
      `✓ no file is above its ratchet: ${total} formatting hit(s) in ${Object.keys(budget).length} file(s), ${failing.length} measured`,
    );
    return done(0);
  }

  if (!failing.length) {
    const counted = violations.length - failing.length;
    console.log(
      `✓ no screen formats its own date or number (${files.length} files scanned; ${counted} in lib, tests and tooling). ` +
        'Money is its own gate: check:money',
    );
    return done(0);
  }
  const byFile = new Map();
  for (const v of failing) {
    if (!byFile.has(v.file)) byFile.set(v.file, []);
    byFile.get(v.file).push(v);
  }
  for (const [file, hits] of byFile) {
    console.error(`\n${file}  (${hits.length} hit${hits.length === 1 ? '' : 's'})`);
    for (const hit of hits)
      console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
    console.error(`  → ${remedyFor(hits.map((hit) => hit.category))}`);
  }
  console.error(
    `\n✖ ${failing.length} hit(s) in ${byFile.size} file(s). A value formatted at the call site is a second ` +
      'formatter, and the two screens showing the same number will not agree.',
  );
  return done(1);
}

function printInventory(enforcedHits, otherHits, exempted, scanned) {
  console.log(
    `scanned ${scanned} files; ${enforcedHits.length} hit(s) in shipped screens, ${otherHits.length} in lib, tests and tooling\n`,
  );
  const byArea = new Map();
  for (const hit of [...enforcedHits, ...otherHits]) {
    if (!byArea.has(hit.area)) byArea.set(hit.area, []);
    byArea.get(hit.area).push(hit);
  }
  for (const [area, hits] of [...byArea.entries()].sort((a, b) => b[1].length - a[1].length)) {
    const files = new Set(hits.map((h) => h.file));
    const kinds = [...new Set(hits.map((h) => h.category))].join(', ');
    const gate = hits[0].enforced ? 'gate' : 'counted only';
    console.log(
      `${area.padEnd(34)} ${String(hits.length).padStart(4)} in ${String(files.size).padStart(2)} files  (${kinds}; ${gate})`,
    );
    for (const hit of hits)
      console.log(`    ${hit.file}:${hit.line}  ${hit.literal}  [${hit.category}]`);
    console.log('');
  }
  if (exempted.length) {
    console.log('exempt by name, with a reason:');
    for (const entry of exempted)
      console.log(`    ${entry.rel}  ${entry.count} hit(s) - ${entry.why}`);
  }
}

// ---------------------------------------------------------------------------------------------
// The proof: every shape the detector must catch, and every shape it must not
// ---------------------------------------------------------------------------------------------

function selfTest() {
  const cases = [
    // what counts
    ['{new Date(x).toISOString()}', 'date-format', true],
    ['{new Date(row.at).toLocaleDateString()}', 'date-format', true],
    ['{d.toLocaleString()}', 'date-format', true],
    ['{new Intl.DateTimeFormat(locale).format(d)}', 'date-format', true],
    ['{total.toFixed(2)}', 'number-format', true],
    ['{new Intl.NumberFormat(locale).format(n)}', 'number-format', true],
    ['<p>{percent}%</p>', 'percent-glued', true],
    ['<p>{margin.toFixed(1)}%</p>', 'percent-glued', true],
    ['<td>{row.expiry_date}</td>', 'raw-date', true],
    ['<span>{device.last_seen_at}</span>', 'raw-date', true],
    // money is not this check's question: the cases live in check-money-render.mjs --self-test
    // what does not
    ['<td>{formatDate(row.expiry_date)}</td>', null, false],
    ['<td>{formatDateTime(device.last_seen_at)}</td>', null, false],
    ['<td>{formatMoney(row.total, currency)}</td>', null, false],
    ['<td>{formatCount(n)}</td>', null, false],
    ['<p>{formatPercent(rate)}</p>', null, false],
    ['<td>{formatAmount(row.total)}</td>', null, false],
    ["{row.total === null ? '—' : formatMoney(row.total, 'EGP')}", null, false],
    ['const day = new Date().toISOString().slice(0, 10);', null, false], // the machine key an input takes
    ['{formatDateTime(new Date().toISOString())}', null, false], // converted on the way to the formatter
    ['{formatMoney(Math.abs(x).toFixed(2), currency)}', null, false], // the formatter does the formatting
    ['<Input value={total} onChange={onChange} />', null, false], // an attribute, not a rendered value
    ['<tr key={`${row.id}-${i}`}>', null, false], // an id, not text
    ['<td>{row.cash_count}</td>', null, false], // a count is not money
    ['<td>{s.cashier_full_name}</td>', null, false], // a cashier is not a cash amount
    ['<td>{t(`devices.state.${state}`)}</td>', null, false], // a dictionary key is not a value
    ['// was toFixed(2) at the call site', null, false],
  ];
  let bad = 0;
  for (const [source, expected, shouldCount] of cases) {
    const hits = scanFile('apps/web/src/app/x/page.tsx', source);
    const matched = expected ? hits.some((hit) => hit.category === expected) : false;
    const ok = shouldCount ? matched : hits.length === 0;
    if (!ok) {
      bad += 1;
      console.log(
        `FAIL ${shouldCount ? 'missed' : 'false positive'}: ${JSON.stringify(source)} -> ${JSON.stringify(hits.map((h) => h.literal))}`,
      );
    }
  }
  // A comment must not hide a hit on the next line, and must not move the line it is on.
  const mixed = scanFile(
    'apps/web/src/app/x/page.tsx',
    '// was toFixed(2)\nconst a = x.toFixed(2);\n',
  );
  if (mixed.length !== 1 || mixed[0].line !== 2) {
    bad += 1;
    console.log(`FAIL the comment stripper moved or hid a hit: ${JSON.stringify(mixed)}`);
  }
  console.log(`${bad === 0 ? '✓' : '✖'} self-test: ${cases.length + 1} cases, ${bad} failed`);
  return bad === 0 ? 0 : 1;
}

process.exit(main(process.argv.slice(2)));

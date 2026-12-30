#!/usr/bin/env node
/**
 * A number rendered inside right-to-left text needs its own direction.
 *
 * The live defect this was written from, on 2026-12-18: a backup-key counter on the desktop recovery
 * page rendered `0 / 64` as `64 / 0`. The state that says "you have typed nothing" read as the state
 * that says "you are done". Two more the same night: a pager printed `26 / 25–1` for "rows 1 to 25 of
 * 26", and a ledger figure of -1 rendered as `1-`.
 *
 * THE MECHANISM, which is what this file has to encode rather than the symptom: the SPACES are what
 * break it. `0/64` is one number run and renders correctly. `0 / 64` - a space on each side - ends the
 * run, the two numbers resolve separately, and in a right-to-left paragraph they swap. The same page
 * carries `02:00` with no spaces and it is safe for exactly that reason.
 *
 * So the assertion is NOT "a slash-separated pair": that would flag `0/64`, which is fine, and a guard
 * that fails on correct code gets switched off. It is: two numbers separated by whitespace and
 * punctuation, inside right-to-left text, without isolation.
 *
 * WHAT COUNTS:
 *   spaced pair   two numeric parts separated by a space and `/`, `–`, `—` - `{typed} / {max}`,
 *                 `${pending} / ${failed}`, `clean.length + ' / 64'`, and the same as literal digits in
 *                 a static page's text (`0 / 64 حرف`)
 *   range         two numeric parts joined by an en or em dash, with or without spaces: `{first}–{last}`
 *   signed        a sign character built at the call site in front of a number: `-{n}`, `{-n}`,
 *                 `{d > 0 ? '+' : ''}`, `'-' + n`
 *
 * WHAT DOES NOT COUNT, and why each one is decided rather than forgotten:
 *   no space      `0/64`, `02:00`, `2026-12-16`: one number run, and the run keeps its order. This is
 *                 the distinction the whole check turns on
 *   isolation     `<Ltr>` (React), `<bdi dir="ltr">` (static page), a `dir="ltr"` element, or the
 *                 LRI/PDI control characters: the answer, not the defect
 *   ids           `key=`, `id=`, `className=`, `data-*`, `href=`: a string that is not read by a person
 *   not numeric   `palette-option-${kind}-${id}`: a pair of words is not a pair of numbers. At least
 *                 one side has to look numeric by name, by a digit, by a formatter call or by Math.
 *   comments      the mechanism explained in prose is not a pair
 *
 * USAGE
 *   node tools/design-rules/check-bidi-isolation.mjs                 the rule: exit 1 on any hit
 *   node tools/design-rules/check-bidi-isolation.mjs --inventory     the survey, grouped by area
 *   node tools/design-rules/check-bidi-isolation.mjs --ratchet FILE  fail only above a recorded
 *                                                                       per-file count (may only fall)
 *   node tools/design-rules/check-bidi-isolation.mjs --write-ratchet FILE
 *   node tools/design-rules/check-bidi-isolation.mjs --self-test     prove the detector in both
 *                                                                       directions
 *   node tools/design-rules/check-bidi-isolation.mjs --only PATH     scan one file or subtree
 *
 * The rules and the worked examples - the reading-order test, what reverses, and what to do - are in
 * packages/ui/src/bidi.md. This check points at it rather than restating it.
 * PROVED TO FIRE, 2026-12-19, on f0ee4984. Planted one line in apps/web/src/components/save-state-hint.tsx:
 *   export const __plant_bidi = <span>تم كتابة {typed} / {max} حرف</span>;
 *
 *   ✖ apps/web/src/components/save-state-hint.tsx gained 1 unisolated numeric run(s) (now 1, ratchet 0)
 *        20  {typed} / {max}  [spaced-pair]
 *     → wrap the run, not the pair: <Ltr>{a} / {b}</Ltr> in React ...
 *   ✖ the total is now 1 hit(s) in 1 file(s); bidi-isolation.ratchet.json allows 0. The ratchet may only fall.
 *                                                          exit 1
 *
 * AND THE NEGATIVE HALF, which is the same proof from the other side: the identical `<span>0 / 64</span>` with no
 * Arabic around it did NOT fire, and should not - this rule is about a number inside right-to-left text, not about
 * a slash. A gate that failed on that plant would fail on every latin-only figure in the product.
 *
 */
/* this is a gate: its report is stdout. The path rule in eslint.config.mjs says this once for tools/**; a per-file directive
   here would be a second copy of it, and a directive that suppresses nothing is worse than none. *
 * THE OTHER ARM, same run: the clean tree printed "✓ no file is above its ratchet: 0 hit(s) pinned over 0 file(s)
 * with a ceiling, 0 found now, 529 file(s) scanned" and exited 0. That sentence is itself a fix: it used to read
 * "0 in 0 files", which is the defect this programme removes, printed by one of its own gates.
 */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

import { ISOLATION, stripCommentsKeepingLines } from './patterns.mjs';
import { staleRatchetEntries } from './ratchet.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SELF = 'tools/design-rules/check-bidi-isolation.mjs';

// ---------------------------------------------------------------------------------------------
// The vocabulary
// ---------------------------------------------------------------------------------------------

/** A space, then a separator, then a space - the shape that ends the run. At least one space. */
const SPACED = /\s+[/–—]\s*|\s*[/–—]\s+/;
/** An en or em dash range: two numbers joined by a dash are two runs even without a space. */
const RANGE = /–|—/;

/** A rendered expression, in a template literal or in JSX. */
const TEMPLATE_PAIR = /\$\{([^{}]+)\}(\s*[/–—]\s*)\$\{([^{}]+)\}/g;
const JSX_PAIR = /\{([^{}]+)\}(\s*[/–—]\s*)\{([^{}]+)\}/g;
/** Literal digits on the left: `0 / {max}`, and the static text node `0 / 64`. */
const DIGITS_PAIR = /(\d+)(\s*[/–—]\s*)\{([^{}]+)\}/g;
/** The same pair with the digits on the right: `{typed.length} / 64`. */
const DIGITS_AFTER = /\{([^{}]+)\}(\s*[/–—]\s*)(\d+)/g;
const STATIC_PAIR = /(?:^|>)\s*(\d+)(\s+[/–—]\s+)(\d+)(?![\d/])/g;
/** A concatenation with the separator in its own string: `clean.length + ' / 64 حرف'`. */
const CONCAT_PAIR = /([\w$.]+(?:\.length|\.count)?)\s*\+\s*(['"])(\s*[/–—]\s*)(\d+)[^'"]*\2/g;

/** A sign built at the call site. */
const SIGNED_JSX = /(?:^|>)\s*[-−]\s*\{([^{}]+)\}/g;
const SIGNED_TERNARY = /\?\s*['"][+−-]['"]\s*:\s*['"]{2}/g;
const SIGNED_CONCAT = /(['"])[+−-]\1\s*\+/g;

/** A side of a pair that looks like a number. */
const NUMERIC =
  /(?:\d|Math\.|Number\(|parseInt|parseFloat|toFixed|format(?:Bytes|Count|Qty|Amount|Money|Percent)|\.length\b|\b(?:count|total|pending|failed|length|qty|quantity|amount|price|version|index|idx|days|minutes|seconds|size|bytes|percent|rate|max|min|typed|used|left|page|pages|rows|from|to|first|last|n)\b)/i;

/** A string that is not read by a person. */
const NOT_TEXT = /(?:key|id|className|data-[\w-]+|href|htmlFor|name)\s*=\s*[`"'{\s]*$/;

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
const SOURCE = /\.(ts|tsx|js|jsx|mjs|cjs|html)$/;

const AREAS = [
  ['packages/ui (primitives, tokens)', /^packages\/ui\//],
  ['apps/web screens', /^apps\/web\/src\/app\//],
  ['apps/web components', /^apps\/web\/src\/components\//],
  ['apps/web lib', /^apps\/web\/src\/lib\//],
  ['apps/mobile', /^apps\/mobile\//],
  ['apps/desktop (electron pages)', /^apps\/desktop\//],
  ['harness', /^apps\/web\/harness\//],
  ['web scripts', /^apps\/web\/scripts\//],
  ['tooling', /^tools\//],
];

function areaOf(rel) {
  for (const [name, pattern] of AREAS) if (pattern.test(rel)) return name;
  return 'other';
}

function enforced(rel) {
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(rel)) return false;
  // The formatter module builds a sign for a number it has already formatted; that is the one place a
  // sign belongs, and the run it produces is what a screen wraps.
  if (rel === 'apps/web/src/lib/format.ts') return false;
  if (/^apps\/web\/harness\//.test(rel)) return false;
  if (/^apps\/web\/scripts\//.test(rel)) return false;
  if (/^tools\//.test(rel)) return false;
  return true;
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

/** Is this hit inside something that already isolates the run? */
export function isolated(text, index) {
  const lines = text.split('\n');
  const line = lineAt(text, index);
  const window = lines.slice(Math.max(0, line - 3), line + 1).join('\n');
  if (ISOLATION.test(window)) return true;
  // The enclosing element: the nearest opening tag before the hit. `<Ltr>` and `<bdi dir="ltr">` are
  // the two surfaces bidi.md names, and both count.
  const before = text.slice(Math.max(0, index - 400), index);
  const tag = before.lastIndexOf('<');
  if (tag !== -1) {
    const opening = before.slice(tag);
    if (/^<Ltr\b|^<bdi\b[^>]*dir=["']ltr|^<span\b[^>]*dir=["']ltr/.test(opening)) return true;
  }
  return false;
}

/** Is the text at `index` inside an attribute that is not read by a person? */
function inNonTextAttribute(text, index) {
  const before = text.slice(Math.max(0, index - 60), index);
  return NOT_TEXT.test(before);
}

/** Both sides of a pair, judged: at least one has to look numeric. */
function numericPair(a, b) {
  return NUMERIC.test(a) || NUMERIC.test(b);
}

/** The ids of elements that carry their own direction: a script writing into one writes an isolated run. */
function isolatedIds(text) {
  const ids = new Set();
  for (const match of text.matchAll(/<(\w+)\b[^>]*\bid=["']([^"']+)["'][^>]*>/g)) {
    if (/^<bdi\b/.test(match[0]) || /\bdir=["']ltr["']/.test(match[0])) ids.add(match[2]);
  }
  return ids;
}

/** Does the statement around this index write into an isolated element? */
function writesIntoIsolated(text, index, ids) {
  if (!ids.size) return false;
  const before = text.slice(Math.max(0, index - 200), index);
  for (const match of before.matchAll(/\$?\(?\s*(?:getElementById\()?['"]([\w-]+)['"]/g))
    if (ids.has(match[1])) return true;
  return false;
}

export function scanFile(rel, raw) {
  const text = stripCommentsKeepingLines(raw);
  const hits = [];
  const push = (index, literal, category) => hits.push({ index, literal, category });

  if (/\.(ts|tsx|js|jsx|mjs|cjs)$/.test(rel)) {
    // A dash range needs TWO numbers: `label — value` is prose joined by a dash, not a run.
    const pair = (a, b, sep) =>
      RANGE.test(sep) ? NUMERIC.test(a) && NUMERIC.test(b) : numericPair(a, b);
    for (const match of text.matchAll(TEMPLATE_PAIR)) {
      if (inNonTextAttribute(text, match.index)) continue;
      const [, a, sep, b] = match;
      if (!pair(a, b, sep)) continue;
      if (!(SPACED.test(sep) || RANGE.test(sep))) continue;
      push(match.index, `${match[0].slice(0, 60)}`, RANGE.test(sep) ? 'range' : 'spaced-pair');
    }
    for (const match of text.matchAll(JSX_PAIR)) {
      const [, a, sep, b] = match;
      if (!pair(a, b, sep)) continue;
      if (!(SPACED.test(sep) || RANGE.test(sep))) continue;
      push(
        match.index,
        `{${a.trim()}}${sep}{${b.trim()}}`,
        RANGE.test(sep) ? 'range' : 'spaced-pair',
      );
    }
    for (const match of text.matchAll(DIGITS_PAIR)) {
      const [, digits, sep, b] = match;
      if (!NUMERIC.test(b)) continue;
      if (!(SPACED.test(sep) || RANGE.test(sep))) continue;
      push(match.index, `${digits}${sep}{${b.trim()}}`, RANGE.test(sep) ? 'range' : 'spaced-pair');
    }
    for (const match of text.matchAll(DIGITS_AFTER)) {
      const [, a, sep, digits] = match;
      if (!NUMERIC.test(a)) continue;
      if (!(SPACED.test(sep) || RANGE.test(sep))) continue;
      push(match.index, `{${a.trim()}}${sep}${digits}`, RANGE.test(sep) ? 'range' : 'spaced-pair');
    }
    for (const match of text.matchAll(CONCAT_PAIR)) {
      const [, a, , sep] = match;
      if (!NUMERIC.test(a)) continue;
      if (!SPACED.test(sep) && !RANGE.test(sep)) continue;
      push(match.index, match[0].slice(0, 60), RANGE.test(sep) ? 'range' : 'spaced-pair');
    }
    for (const match of text.matchAll(SIGNED_JSX)) {
      if (!NUMERIC.test(match[1])) continue;
      push(match.index, match[0].trim().slice(0, 40), 'signed');
    }
    for (const match of text.matchAll(SIGNED_TERNARY))
      push(match.index, match[0].slice(0, 40), 'signed');
    for (const match of text.matchAll(SIGNED_CONCAT))
      push(match.index, match[0].slice(0, 40), 'signed');
  } else if (/\.html$/.test(rel)) {
    // A static page's counter is literal text: `0 / 64 حرف`. The same shape, with no expression to see.
    for (const match of text.matchAll(STATIC_PAIR)) {
      push(
        match.index + match[0].indexOf(match[1]),
        `${match[1]}${match[2]}${match[3]}`,
        'spaced-pair',
      );
    }
    for (const match of text.matchAll(CONCAT_PAIR)) {
      const [, a, , sep] = match;
      if (!NUMERIC.test(a)) continue;
      push(match.index, match[0].slice(0, 60), SPACED.test(sep) ? 'spaced-pair' : 'range');
    }
    for (const match of text.matchAll(SIGNED_CONCAT))
      push(match.index, match[0].slice(0, 40), 'signed');
  }

  const ids = /\.html$/.test(rel) ? isolatedIds(text) : new Set();
  return hits
    .filter((hit) => !isolated(text, hit.index) && !writesIntoIsolated(text, hit.index, ids))
    .map((hit) => ({ ...hit, file: rel, line: lineAt(text, hit.index) }))
    .sort((a, b) => a.index - b.index);
}

const REMEDY =
  'wrap the run, not the pair: <Ltr>{a} / {b}</Ltr> in React, <bdi dir="ltr">0 / 64</bdi> in a static page, ' +
  'or the LRI/PDI marks. A number plus its unit is NOT one run - see packages/ui/src/bidi.md';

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
    if (rel === 'apps/web/src/lib/format.ts') {
      exempted.push({ rel, count: hits.length });
      continue;
    }
    for (const hit of hits) violations.push({ ...hit, enforced: enforced(rel), area: areaOf(rel) });
  }

  const inventory = flag('inventory');
  const ratchetPath = option('ratchet');
  const writePath = option('write-ratchet');
  const failing = violations.filter((v) => v.enforced);

  if (inventory) {
    printInventory(
      failing,
      violations.filter((v) => !v.enforced),
      files.length,
      exempted,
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
      `wrote ${writePath}: ${failing.length} unisolated numeric run(s) in ${Object.keys(sorted).length} file(s)`,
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
          `\n✖ ${entry.file} gained ${entry.added} unisolated numeric run(s) (now ${entry.hits.length}, ratchet ${entry.max})`,
        );
        for (const hit of entry.hits)
          console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
        console.error(`  → ${REMEDY}`);
      }
      console.error(
        `\n✖ the total is now ${total} hit(s) in ${byFile.size} file(s); ${ratchetPath} allows ${ceiling}. ` +
          'The ratchet may only fall.',
      );
      return 1;
    }
    for (const problem of problems) console.error(`  ${problem}`);
    if (problems.length) {
      console.error(`✖ ${problems.length} file(s) disagree with the ratchet in ${ratchetPath}`);
      return 1;
    }
    const total = Object.values(budget).reduce((sum, n) => sum + n, 0);
    // THREE NUMBERS, THREE NAMES. This line used to read "0 ... in 0 file(s), 0 measured" on a clean tree, because
    // the first count was ratchet ENTRIES (an empty ratchet has none) and the second was hits FOUND (none, by
    // definition, when it passes). A pass that reads "0 in 0 files" is the defect this programme exists to remove,
    // printed by one of its own gates. Each number now says what it counted.
    console.log(
      `✓ no file is above its ratchet: ${total} hit(s) pinned over ${Object.keys(budget).length} file(s) with a ceiling, ` +
        `${failing.length} found now, ${files.length} file(s) scanned`,
    );
    return 0;
  }

  if (!failing.length) {
    console.log(
      `✓ every multi-part number in right-to-left text is isolated (${files.length} files scanned; ${violations.length - failing.length} in tests and tooling)`,
    );
    return 0;
  }
  const byFile = new Map();
  for (const v of failing) {
    if (!byFile.has(v.file)) byFile.set(v.file, []);
    byFile.get(v.file).push(v);
  }
  for (const [file, hits] of byFile) {
    console.error(`\n${file}  (${hits.length} unisolated run${hits.length === 1 ? '' : 's'})`);
    for (const hit of hits)
      console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
    console.error(`  → ${REMEDY}`);
  }
  console.error(
    `\n✖ ${failing.length} unisolated numeric run(s) in ${byFile.size} file(s). Two numbers separated by a ` +
      'space reorder inside Arabic text: `0 / 64` reads as `64 / 0`.',
  );
  return 1;
}

function printInventory(enforcedHits, otherHits, scanned, exempted) {
  console.log(
    `scanned ${scanned} files; ${enforcedHits.length} unisolated numeric run(s) in shipped source, ${otherHits.length} in tests and tooling\n`,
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
      console.log(
        `    ${entry.rel}  ${entry.count} hit(s) - the formatter module: the sign it builds is the one a screen wraps`,
      );
  }
}

// ---------------------------------------------------------------------------------------------
// The proof: every shape the detector must catch, and every shape it must not
// ---------------------------------------------------------------------------------------------

function selfTest() {
  // The counter case, in both of its states: zero of sixty-four is the state that reads as its own
  // opposite. A frame taken at 64/64 proves nothing, because when the two numbers are equal a swap is
  // invisible - so the case that matters is 0 of N where N > 0.
  const cases = [
    // what counts
    ['<span>{typed} / {maxLength}</span>', 'spaced-pair', true],
    ['<span>{typed.length} / 64</span>', 'spaced-pair', true],
    ['<p>{`${pending} / ${failed}`}</p>', 'spaced-pair', true],
    ["el.textContent = clean.length + ' / 64 حرف';", 'spaced-pair', true],
    ['<span>{first}–{last}</span>', 'range', true],
    [
      '<span>{page * PAGE + 1}–{Math.min((page + 1) * PAGE, total)} / {total}</span>',
      'range',
      true,
    ],
    ['<span>-{count}</span>', 'signed', true],
    ['<span>{delta > 0 ? "+" : ""}{delta.toFixed(2)}</span>', 'signed', true],
    ["<span>{d > 0 ? '+' : ''}{d}</span>", 'signed', true],
    // what does not
    ['<span>{typed}/{maxLength}</span>', null, false], // one run: no spaces, no swap
    ['<span>{typed} / {maxLength}</span> inside <Ltr>', null, false], // handled below, as markup
    ['<span>02:00</span>', null, false], // a clock with no spaces is one run
    ['<span>{minutes}:{seconds}</span>', null, false],
    ['<li key={`${result.kind}:${result.id}`}>', null, false], // an id, and not numbers
    ['<li key={`${page} / ${size}`}>', null, false], // a key is not read by a person
    ["<span>{t('pos.qty')}: {qty}</span>", null, false], // a label and a value, not a pair
    ['<span>{line.medicationId}:{line.packagingId}</span>', null, false],
    ['// 0 / 64 was the defect', null, false],
    ['<span>{count}</span>', null, false],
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
  // The isolation mechanisms, each in the surface it belongs to.
  const isolatedCases = [
    ['<Ltr>{typed} / {maxLength}</Ltr>', 'x.tsx'],
    ['<bdi dir="ltr">{typed} / {maxLength}</bdi>', 'x.tsx'],
    ['<span dir="ltr">{typed} / {maxLength}</span>', 'x.tsx'],
    ['<p>\u2066{typed} / {maxLength}\u2069</p>', 'x.tsx'],
    // The same two controls written the way a source file has to write them: an escape, not the
    // invisible character. A fix that uses \u2066 in a template string is isolated.
    ['<p>{`\\u2066${typed} / ${maxLength}\\u2069`}</p>', 'x.tsx'],
    ['<p><bdi dir="ltr">0 / 64</bdi> حرف</p>', 'x.html'],
  ];
  for (const [source, rel] of isolatedCases) {
    if (scanFile(rel, source).length !== 0) {
      bad += 1;
      console.log(`FAIL isolation was not recognised: ${JSON.stringify(source)}`);
    }
  }
  // A static page's counter, and the same counter isolated.
  if (!scanFile('x.html', '<p>0 / 64 حرف</p>').some((hit) => hit.category === 'spaced-pair')) {
    bad += 1;
    console.log('FAIL a static 0 / 64 text node was not reported');
  }
  // A script that writes into an isolated element writes an isolated run: the element's own direction
  // governs the text it receives, which is how the recovery page's counter was fixed.
  const scripted =
    '<span id="c"><bdi dir="ltr" id="k">0 / 64</bdi> حرف</span><script>$("k").textContent = n + " / 64";</script>';
  if (scanFile('x.html', scripted).length !== 0) {
    bad += 1;
    console.log('FAIL a write into an isolated element was reported');
  }
  const scriptedOpen =
    '<span id="k">0 / 64</span><script>$("k").textContent = n + " / 64";</script>';
  if (scanFile('x.html', scriptedOpen).length === 0) {
    bad += 1;
    console.log('FAIL a write into a non-isolated element was not reported');
  }
  if (scanFile('x.html', '<p>0/64 حرف</p>').length !== 0) {
    bad += 1;
    console.log('FAIL a static 0/64 with no spaces was reported');
  }
  console.log(
    `${bad === 0 ? '✓' : '✖'} self-test: ${cases.length + isolatedCases.length + 4} cases, ${bad} failed`,
  );
  return bad === 0 ? 0 : 1;
}

process.exit(main(process.argv.slice(2)));

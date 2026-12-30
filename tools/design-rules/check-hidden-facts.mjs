// HIDDEN FACTS: a cell that disappears at one width must have a phone copy in its own row.
//
// THE INSTANCE. The inventory stock table hides four value cells below `sm` - on hand, threshold, shelf,
// price - and the same row carries one `sm:hidden` line that prints all four, named, with the money carrying
// its own label. That is the convention the screen states in its own comment: "below sm the four value cells
// are hidden and their contents live here". The batch-number column beside them carries the opposite note -
// "No max-sm:hidden: a fact that disappears at one width fails 'always' exactly as a tooltip does" - and it
// follows it: no class, a real cell, visible at 390.
//
// WHY THE OBVIOUS GATE IS WRONG. A bare search for `max-sm:hidden` on a fact-bearing element fires on the
// inventory table, where the shelf column is not deleted at 390 - it MOVES into the phone line. The stores
// lane found that before the gate existed, which is the only reason this file is not a list of false
// positives. So the rule is not "no max-sm:hidden": it is "no max-sm:hidden on a fact whose row does not
// reproduce it at that width".
//
// WHAT THIS GATE CAN AND CANNOT SEE. It reads source, so it can see the mechanism - a hidden cell and a
// `sm:hidden` sibling in the same `<tr>` - and it cannot see whether the sibling prints the SAME VALUE. A row
// that hides the shelf cell and prints a phone line without the shelf passes this gate and is still wrong.
// That limit is stated here rather than papered over: the gate catches the row that forgot the phone copy,
// which is the failure that repeats; the value comparison needs a rendered frame and belongs to a gate that
// has one.
//
// Usage: node tools/design-rules/check-hidden-facts.mjs [--inventory] [--self-test] [--plant]

import { execFileSync } from 'node:child_process';
import {
  existsSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SRC_FLAG = process.argv.indexOf('--src');
// `--src` exists so the floor can be PROVED on a directory that is really empty, not just asserted against a
// number in a unit test. Nothing else should pass it.
const SRC = SRC_FLAG === -1 ? 'apps/web/src' : process.argv[SRC_FLAG + 1];
const argv = process.argv.slice(2);
const inventory = argv.includes('--inventory');
const baselineFlag = argv.indexOf('--baseline');
const baselinePath = baselineFlag === -1 ? null : argv[baselineFlag + 1];
const HIDE_AT_SMALL = /max-sm:hidden/;
// A WALK THAT FINDS NOTHING IS NOT A CLEAN TREE. The population today is 91 modules; a scan that comes back
// empty because the path moved, a build deleted the directory, or the walk was pointed somewhere else would
// otherwise print "every hidden cell has a phone copy" and exit 0. The floor is a real number measured on this
// tree, and it is checked before any verdict - the sentence goes to the person reading, the exit code to the
// register, and both are needed.
const MODULE_FLOOR = 60;

/** The refusal, as a pure function so --self-test can prove it without an empty directory on disk. */
export function populationRefusal(count, floor = MODULE_FLOOR) {
  if (count >= floor) return null;
  return (
    `${count} module(s) scanned, floor is ${floor} - refusing to report a clean tree. ` +
    'An empty or shrunken walk means the path moved or the source was not there, not that the tree is clean.'
  );
}
// `sm:hidden` IS A SUBSTRING OF `max-sm:hidden`, so a naive test finds a phone copy in the very cell it is
// asking about and the gate can never fail. The lookbehind is the difference between a gate and a rubber
// stamp - the self-test's second arm is the one that caught it.
const PHONE_COPY = /(?<!max-)sm:hidden/;

function files(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === '.next') continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) files(full, out);
    else if (entry.endsWith('.tsx') && !entry.includes('.test.')) out.push(full);
  }
  return out;
}

/** The `<tr>` block that contains `at`, or null when the cell is not inside one. */
function rowAround(lines, at) {
  let start = -1;
  for (let i = at; i >= 0; i -= 1) {
    if (/<tr\b/.test(lines[i])) {
      start = i;
      break;
    }
    if (/<\/tr>/.test(lines[i])) break;
  }
  if (start < 0) return null;
  let end = lines.length - 1;
  for (let i = start; i < lines.length; i += 1) {
    if (/<\/tr>/.test(lines[i])) {
      end = i;
      break;
    }
  }
  return { start, end };
}

/**
 * THE SECOND RULE: TWO ACTIONS IN A CELL THAT CANNOT WRAP. A `<td>` whose class is `flex` without `flex-wrap`
 * holding more than one `<Button>` clips its labels at 390 - the customers and receivables tables both did,
 * and both were found by reading a rendered clip rather than by this scan. A family closed by a grep is a
 * family that reopens the first time nobody greps, so the grep lives here.
 */
function scanActionCells(file) {
  const lines = readFileSync(file, 'utf8').split('\n');
  const found = [];
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!/<td\b/.test(line)) continue;
    const cls = /className="([^"]*)"/.exec(line)?.[1] ?? '';
    // `flex-wrap` AND `flex-col` ARE BOTH RESOLUTIONS. A cell that wraps or stacks is not the defect; the
    // first version of this arm charged the receivables cell after it had been fixed by stacking, which is the
    // gate reporting the fix as the fault.
    if (!/(^|\s)flex(\s|$)/.test(cls) || /flex-wrap/.test(cls) || /flex-col/.test(cls)) continue;
    const block = lines.slice(i, i + 14).join('\n');
    const buttons = (block.match(/<Button\b/g) ?? []).length;
    if (buttons < 2) continue;
    found.push({
      file: relative(ROOT, file),
      line: i + 1,
      buttons,
      text: line.replace(/\s+/g, ' ').trim().slice(0, 110),
    });
  }
  return found;
}

function scan(file) {
  const lines = readFileSync(file, 'utf8').split('\n');
  const found = [];
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!/<t[dh]\b/.test(line)) continue;
    if (!HIDE_AT_SMALL.test(line)) continue;
    // A SPACER CELL IS NOT A FACT. `<td className="… max-sm:hidden" />` carries nothing, so hiding it hides
    // nothing; the finance table's first hit is one of these.
    if (/\/>\s*$/.test(line)) continue;
    const row = rowAround(lines, i);
    const rowText = row ? lines.slice(row.start, row.end + 1).join('\n') : '';
    // THE PHONE COPY IS A `sm:hidden` ELEMENT IN THE SAME ROW, or a component given a `phone` prop - the two
    // mechanisms this product uses. Nothing else counts: a phone copy in another component is a copy nobody
    // can prove renders in this row.
    const phoneCopy = PHONE_COPY.test(rowText) || /\bphone\b/.test(rowText);
    found.push({
      file: relative(ROOT, file),
      line: i + 1,
      tag: /<th\b/.test(line) ? 'th' : 'td',
      text: line.replace(/\s+/g, ' ').trim().slice(0, 110),
      rowStart: row ? row.start + 1 : null,
      phoneCopy,
    });
  }
  return found;
}

/**
 * THE JUDGEMENT, AS ONE FUNCTION OVER TWO SETS, so --self-test can prove every arm without a tree.
 *
 * A BASELINE IS KEYED BY file:line ON PURPOSE. A line key goes STALE the moment an edit moves the cell, and
 * that is the property wanted: a baseline that survives edits silently is a baseline that becomes permanent.
 * The cost is that a moved cell has to be re-read and re-pinned, which is one minute and the whole point.
 */
export function judge(findings, baselineKeys) {
  const known = findings.filter((f) => baselineKeys.has(`${f.file}:${f.line}`));
  const fresh = findings.filter((f) => !baselineKeys.has(`${f.file}:${f.line}`));
  const fired = new Set(findings.map((f) => `${f.file}:${f.line}`));
  const stale = [...baselineKeys].filter((k) => !fired.has(k));
  return { known, fresh, stale };
}

if (argv.includes('--self-test')) {
  const cases = [
    [
      'a hidden cell with a phone copy in its row',
      [
        '<tr>',
        '<td className="max-sm:hidden">x</td>',
        '<span className="sm:hidden">x</span>',
        '</tr>',
      ],
      true,
    ],
    [
      'a hidden cell with no phone copy',
      ['<tr>', '<td className="max-sm:hidden">x</td>', '<td>y</td>', '</tr>'],
      false,
    ],
    [
      'a hidden header with a phone copy',
      [
        '<tr>',
        '<th className="max-sm:hidden">h</th>',
        '<span className="sm:hidden">h</span>',
        '</tr>',
      ],
      true,
    ],
    [
      'a hidden cell outside any row',
      ['<div>', '<td className="max-sm:hidden">x</td>', '</div>'],
      false,
    ],
  ];
  let ok = true;
  for (const [label, lines, want] of cases) {
    const row = rowAround(
      lines,
      lines.findIndex((l) => /<t[dh]\b/.test(l)),
    );
    const rowText = row ? lines.slice(row.start, row.end + 1).join('\n') : '';
    const got = PHONE_COPY.test(rowText) || /\bphone\b/.test(rowText);
    if (got !== want) {
      ok = false;
      console.error(`  self-test: ${label} -> ${got}, wanted ${want}`);
    }
  }
  if (!ok) {
    console.error('SELF-TEST FAILED  the row lookup or the phone-copy test is wrong');
    process.exit(2);
  }
  // THE BASELINE ARMS. Two of the three behaviours can be proved here without a tree; the third - a known red
  // that stops firing - is the one that keeps a baseline from becoming permanent, so it gets its own arm.
  const A = { file: 'a.tsx', line: 10, tag: 'td', phoneCopy: false };
  const B = { file: 'b.tsx', line: 20, tag: 'td', phoneCopy: false };
  const arms = [
    [
      'a baseline entry that still fires does not fail the run',
      [A],
      new Set(['a.tsx:10']),
      { fresh: 0, stale: 0, known: 1 },
    ],
    [
      'a new red fails even with a baseline present',
      [A, B],
      new Set(['a.tsx:10']),
      { fresh: 1, stale: 0, known: 1 },
    ],
    [
      'an entry that stops firing is STALE',
      [],
      new Set(['a.tsx:10']),
      { fresh: 0, stale: 1, known: 0 },
    ],
  ];
  for (const [label, findings, keys, want] of arms) {
    const got = judge(findings, keys);
    const okArm =
      got.fresh.length === want.fresh &&
      got.stale.length === want.stale &&
      got.known.length === want.known;
    if (!okArm) {
      ok = false;
      console.error(
        `  self-test: ${label} -> fresh ${got.fresh.length}, stale ${got.stale.length}, known ${got.known.length}; wanted ${JSON.stringify(want)}`,
      );
    }
  }
  // THE FLOOR ARM, PROVED ON A REAL EMPTY DIRECTORY. A pure function returning a string is not the same as the
  // gate refusing: this runs the gate itself against an empty dir and requires exit 2 and the sentence.
  {
    const empty = mkdtempSync(join(tmpdir(), 'hidden-facts-empty-'));
    try {
      const out = execFileSync(process.execPath, [fileURLToPath(import.meta.url), '--src', empty], {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      ok = false;
      console.error(`  self-test: an empty walk exited 0 and printed: ${out.trim().slice(0, 120)}`);
    } catch (e) {
      const text = `${e.stdout ?? ''}${e.stderr ?? ''}`;
      if (e.status !== 2 || !/refusing to report a clean tree/.test(text)) {
        ok = false;
        console.error(
          `  self-test: an empty walk exited ${e.status} and did not say why: ${text.trim().slice(0, 160)}`,
        );
      }
    } finally {
      rmSync(empty, { recursive: true, force: true });
    }
  }
  // THE FLOOR ARM. An empty walk must refuse rather than report a clean tree, and a full walk must not.
  if (
    !populationRefusal(0) ||
    !populationRefusal(MODULE_FLOOR - 1) ||
    populationRefusal(MODULE_FLOOR)
  ) {
    ok = false;
    console.error(
      '  self-test: the population floor is wrong - an empty walk must refuse and a full one must not',
    );
  }
  if (!ok) {
    console.error(
      'SELF-TEST FAILED  the row lookup, the phone-copy test, the baseline judgement or the floor is wrong',
    );
    process.exit(2);
  }
  console.log(
    'SELF-TEST PASS  six arms: a hidden cell with a phone copy passes, without one fails, a baseline entry ' +
      'that still fires passes, a new red fails beside a baseline, an entry that stops firing is STALE, and an ' +
      'empty walk refuses rather than reporting a clean tree',
  );
  process.exit(0);
}

// A PATH THAT IS NOT THERE IS ZERO MODULES, NOT A CRASH. scandir on a missing directory throws before the floor
// is ever consulted, and a stack trace is not the sentence the person reading needs.
const SRC_DIR = isAbsolute(SRC) ? SRC : join(ROOT, SRC);
const all = existsSync(SRC_DIR) ? files(SRC_DIR) : [];
const refusal = populationRefusal(all.length);
if (refusal) {
  console.error(`NOT RUN  ${refusal}`);
  process.exit(2);
}
// THE PLANT. A gate that has only ever said "clean" cannot be told from a gate that is broken, and this one
// had never been shown to fail before it was wired into the runner. `--plant` writes three rows into a temp
// directory and requires: the row that hides a fact with no phone copy is CAUGHT, the row that reproduces it in
// a `sm:hidden` sibling is NOT, and a `flex` cell holding two buttons with no flex-wrap is CAUGHT. If any arm
// disagrees the gate exits 2 rather than claiming a pass it cannot prove.
if (argv.includes('--plant')) {
  const dir = mkdtempSync(join(tmpdir(), 'hidden-facts-plant-'));
  try {
    const bad = join(dir, 'planted-hidden-row.tsx');
    writeFileSync(
      bad,
      [
        'export const P = () => (',
        '  <table><tbody><tr>',
        '    <td className="max-sm:hidden">{row.on_hand}</td>',
        '    <td>{row.name}</td>',
        '  </tr></tbody></table>',
        ');',
        '',
      ].join('\n'),
    );
    const good = join(dir, 'planted-hidden-row-with-copy.tsx');
    writeFileSync(
      good,
      [
        'export const P = () => (',
        '  <table><tbody><tr>',
        '    <td className="max-sm:hidden">{row.on_hand}</td>',
        '    <td className="sm:hidden">{row.on_hand}</td>',
        '  </tr></tbody></table>',
        ');',
        '',
      ].join('\n'),
    );
    const actions = join(dir, 'planted-action-cell.tsx');
    writeFileSync(
      actions,
      [
        'export const P = () => (',
        '  <table><tbody><tr>',
        '    <td className="flex gap-2"><Button>a</Button><Button>b</Button></td>',
        '  </tr></tbody></table>',
        ');',
        '',
      ].join('\n'),
    );
    const badHits = scan(bad).filter((h) => h.tag === 'td' && !h.phoneCopy);
    const goodHits = scan(good).filter((h) => h.tag === 'td' && !h.phoneCopy);
    const actionHits = scanActionCells(actions);
    const arms = [
      ['a hidden fact with no phone copy is caught', badHits.length === 1],
      ['the same row with a sm:hidden copy is not charged', goodHits.length === 0],
      ['two actions in a flex cell with no wrap is caught', actionHits.length === 1],
    ];
    const blind = arms.filter(([, ok]) => !ok);
    for (const [name, ok] of arms) console.log(`  ${ok ? 'PASS' : 'FAIL'}  ${name}`);
    if (blind.length) {
      console.error(
        `\n✖ PLANT NOT CAUGHT: ${blind.map(([name]) => name).join('; ')}. A gate that cannot fail its own ` +
          'plant reports clean on a tree with the defect in it, so this run exits 2 rather than 0.',
      );
      process.exit(2);
    }
    console.log('plant caught: 3 of 3 arms, the gate is not blind');
    process.exit(0);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const hits = all.flatMap(scan);
const actionCells = all.flatMap(scanActionCells);
if (inventory) {
  console.log(`scanned ${all.length} module(s); ${hits.length} cell(s) hidden below sm\n`);
  for (const hit of hits)
    console.log(
      `  ${hit.file}:${hit.line} <${hit.tag}> ${hit.phoneCopy ? 'phone copy in row' : 'NO PHONE COPY'}  ${hit.text}`,
    );
  process.exit(0);
}
// A HEADER IS JUDGED BY ITS COLUMN, NOT BY ITS OWN ROW. `<th>`s live in the header row, which never carries the
// phone copy - the data row does. So the verdict is on cells; headers are printed as context and counted.
const bad = [
  ...hits.filter((h) => h.tag === 'td' && !h.phoneCopy),
  ...actionCells.map((a) => ({ ...a, tag: 'td', phoneCopy: true, kind: 'action-cell' })),
];
const baselineKeys = baselinePath
  ? new Set(
      (JSON.parse(readFileSync(resolve(ROOT, baselinePath), 'utf8')).known ?? []).map((e) =>
        typeof e === 'string' ? e : e.key,
      ),
    )
  : new Set();
for (const hit of bad)
  console.error(
    hit.kind === 'action-cell'
      ? `\n✖ ${hit.file}:${hit.line} holds ${hit.buttons} action(s) in a \`flex\` cell with no flex-wrap, so the ` +
          `labels clip at 390 instead of stacking:\n    ${hit.text}`
      : `\n✖ ${hit.file}:${hit.line} <${hit.tag}> is hidden below sm and its row (line ${hit.rowStart}) has no ` +
          `sm:hidden sibling and no phone component:\n    ${hit.text}`,
  );
// STALENESS IS CHECKED EVEN WHEN NOTHING FIRES. The first version of this block only ran when a red existed,
// so an entry whose fix had landed - the exact case a baseline exists to retire - reported a clean run. A
// baseline that can go stale in silence is a baseline that becomes permanent.
const { known, fresh, stale } = judge(bad, baselineKeys);
if (bad.length || stale.length) {
  for (const hit of known)
    console.log(`  known red ${hit.file}:${hit.line} - in ${baselinePath}, does not fail this run`);
  // The action-cell arm is separate from the baseline on purpose: it has no known reds, so any hit is new.
  const actionOnly = fresh.filter((f) => f.kind === 'action-cell');
  if (actionOnly.length) process.exit(1);
  for (const key of stale)
    console.error(
      `\n✖ STALE ${key} - the baseline names a red that no longer fires. Delete the entry in the same commit as ` +
        'the fix: a baseline that quietly stops applying hides the next one.',
    );
  if (fresh.length) {
    console.error(
      `\n✖ ${fresh.length} hidden cell(s) with no phone copy, of ${hits.length} hidden cell(s) and ${hits.filter((h) => h.tag === 'th').length} hidden header(s) in ${all.length} module(s).`,
    );
  }
  if (fresh.length || stale.length) process.exit(stale.length && !fresh.length ? 3 : 1);
  console.log(
    `✓ every hidden cell has a phone copy in its row, except ${known.length} known red(s) named in ${baselinePath}: ` +
      `${hits.length} hidden cell(s) and ${hits.filter((h) => h.tag === 'th').length} hidden header(s) in ${all.length} module(s)`,
  );
  process.exit(0);
}
console.log(
  `✓ every hidden cell has a phone copy in its row: ${hits.length} hidden cell(s) and ${hits.filter((h) => h.tag === 'th').length} hidden header(s) in ${all.length} module(s)`,
);

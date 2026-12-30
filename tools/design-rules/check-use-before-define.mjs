#!/usr/bin/env node
/**
 * A READ BEFORE ITS DECLARATION IS A TEMPORAL DEAD ZONE ERROR THAT NEITHER THE COMPILER NOR ANY GATE
 * COULD SEE, and the ratchet that lets the rule land tonight without a seven-file diff landing under
 * another lane.
 *
 * WHY THIS EXISTS: `apps/web/src/app/(app)/compliance/page.tsx` read `branchId` in a `useMemo` above
 * the hook that declares it. `tsc --noEmit` was clean, because the read sits inside a callback and
 * TypeScript does not model the temporal dead zone. At runtime it threw
 * `Uncaught ReferenceError: Cannot access 'branchId' before initialization` on mount and painted
 * `<div id="root"></div>` - a blank page that the capture harness caught and a type-check never would.
 * The rule that finds this (`@typescript-eslint/no-use-before-define`, `variables: true`) was in
 * eslint.config.mjs's vocabulary and nowhere in the file: the repo had no such rule at all, so the
 * question was never "why did the gate not fire", it was "there is no gate".
 *
 * WHY A RATCHET AND NOT A CLEAN RUN: turning the rule on across `apps/web/src` reports seven
 * pre-existing hits in five files. They are all the same shape and most are probably harmless, because
 * the callback runs on an event rather than during render - and "probably harmless" is the exact
 * sentence that was wrong about the page above. A gate that demands zero tonight would be red for
 * reasons nobody is working on, and a red that has been there for days is blindness, not debt: the cost
 * of a pre-existing red is every red that arrives after it and goes unseen. So each of the seven is
 * recorded here, by file and identifier, and the gate fails if any of them is joined by an eighth, or
 * if one is fixed and its line left in the file. The list may only shrink.
 *
 * WHY IT RUNS ESLINT INSTEAD OF LOOKING FOR THE PATTERN ITSELF: a second detector is a second answer.
 * Two answers to one question drift, and the one that drifts silently is the one a reader trusts. So
 * this spawns the repo's own eslint with the rule FORCED ON via `--rule`, which means the rule cannot be
 * quietly removed from eslint.config.mjs and still have this gate report green - the config states the
 * rule, this gate states the rule, and the gate's copy is the one that fails.
 *
 * WHY ENTRIES ARE KEYED BY file+identifier AND NOT BY LINE: `pos/page.tsx` is five thousand lines and
 * edited by every lane, so a line-keyed ratchet goes red on commits that have nothing to do with a
 * temporal dead zone - and a gate that fails on correct work is as expensive as one that passes on
 * broken work. The recorded line is printed and refreshed by --write-ratchet; the count per
 * file+identifier is what fails.
 *
 * Usage:
 *   node tools/design-rules/check-use-before-define.mjs
 *   node tools/design-rules/check-use-before-define.mjs --write-ratchet
 *   node tools/design-rules/check-use-before-define.mjs --self-test
 */
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const ESLINT = join(ROOT, 'node_modules/.bin/eslint');
const RATCHET = join(HERE, 'use-before-define.ratchet.json');
const SCOPE = 'apps/web/src';
const RULE = '@typescript-eslint/no-use-before-define';
const RULE_OPTIONS =
  '{"functions":false,"classes":false,"variables":true,"allowNamedExports":false}';
const COMMAND = `eslint --format json --rule '{"${RULE}":["error",${RULE_OPTIONS}]}' ${SCOPE}`;

const argv = process.argv.slice(2);
const write = argv.includes('--write-ratchet');
const selfTest = argv.includes('--self-test');

/**
 * NOT RUN IS NOT GREEN. A ratchet that passes where eslint is absent reports the same green as one that
 * found nothing, and the whole programme's recurring defect is a gate whose green means "nothing ran".
 */
if (!existsSync(ESLINT)) {
  console.error(
    `FAIL check-use-before-define: NOT RUN - no eslint at ${ESLINT.replace(ROOT + '/', '')}. ` +
      'Run pnpm install; a missing linter is a red, not a pass.',
  );
  process.exit(1);
}

/** One eslint run over one path, as hits: {file, line, column, identifier}. */
function measure(target) {
  let stdout = '';
  try {
    stdout = execFileSync(
      ESLINT,
      ['--format', 'json', '--rule', `{"${RULE}":["error",${RULE_OPTIONS}]}`, target],
      {
        cwd: ROOT,
        encoding: 'utf8',
        maxBuffer: 64 * 1024 * 1024,
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    );
  } catch (error) {
    // eslint exits 1 when it has findings, which is the ordinary case here. Anything else is NOT RUN.
    if (typeof error.stdout !== 'string' || error.stdout.trim() === '') {
      console.error(
        `FAIL check-use-before-define: NOT RUN - eslint produced no report. ${error.stderr || error.message}`,
      );
      process.exit(1);
    }
    stdout = error.stdout;
  }
  let report;
  try {
    report = JSON.parse(stdout);
  } catch {
    console.error('FAIL check-use-before-define: NOT RUN - eslint did not emit JSON.');
    process.exit(1);
  }
  const hits = [];
  for (const file of report) {
    const rel = file.filePath.startsWith(ROOT + '/')
      ? file.filePath.slice(ROOT.length + 1)
      : file.filePath;
    for (const message of file.messages) {
      if (message.ruleId !== RULE) continue;
      const named = /^'(.+?)' was used before it was defined/.exec(message.message);
      hits.push({
        file: rel,
        line: message.line,
        column: message.column,
        identifier: named ? named[1] : message.message,
      });
    }
  }
  hits.sort((a, b) => (a.file === b.file ? a.line - b.line : a.file < b.file ? -1 : 1));
  return hits;
}

const keyOf = (entry) => `${entry.file}\u0000${entry.identifier}`;

/**
 * The whole judgement, as one function over two sets, so --self-test can prove both refusals without a
 * second eslint run: a hit that is not recorded, and a recorded line whose hit is gone.
 */
function compare(hits, entries) {
  const recorded = new Map();
  for (const entry of entries) {
    const key = keyOf(entry);
    recorded.set(key, [...(recorded.get(key) ?? []), entry]);
  }
  const found = new Map();
  for (const hit of hits) {
    const key = keyOf(hit);
    found.set(key, [...(found.get(key) ?? []), hit]);
  }
  const added = [];
  const fixed = [];
  const moved = [];
  for (const [key, group] of found) {
    const allowance = recorded.get(key) ?? [];
    if (group.length > allowance.length) {
      for (const hit of group.slice(allowance.length)) added.push(hit);
    }
    for (let i = 0; i < Math.min(group.length, allowance.length); i += 1) {
      if (group[i].line !== allowance[i].line)
        moved.push({ entry: allowance[i], now: group[i].line });
    }
  }
  for (const [key, group] of recorded) {
    const present = found.get(key) ?? [];
    if (present.length < group.length) {
      for (const entry of group.slice(present.length)) fixed.push(entry);
    }
  }
  return { added, fixed, moved };
}

function loadRatchet() {
  if (!existsSync(RATCHET)) {
    console.error(
      `FAIL check-use-before-define: NOT RUN - no ratchet at ${RATCHET.replace(ROOT + '/', '')}. ` +
        'Create it with --write-ratchet in the commit that adds the rule.',
    );
    process.exit(1);
  }
  return JSON.parse(readFileSync(RATCHET, 'utf8'));
}

if (selfTest) {
  const syntheticHits = [
    { file: 'a.tsx', line: 10, column: 3, identifier: 'alpha' },
    { file: 'a.tsx', line: 20, column: 3, identifier: 'beta' },
  ];
  const syntheticEntries = [
    { file: 'a.tsx', line: 10, identifier: 'alpha' },
    { file: 'a.tsx', line: 20, identifier: 'beta' },
  ];
  const problems = [];
  const same = compare(syntheticHits, syntheticEntries);
  if (same.added.length || same.fixed.length)
    problems.push('an exact match was reported as a difference');
  const eighth = compare(
    [...syntheticHits, { file: 'b.tsx', line: 5, column: 1, identifier: 'gamma' }],
    syntheticEntries,
  );
  if (eighth.added.length !== 1 || eighth.added[0].identifier !== 'gamma') {
    problems.push('a new hit was NOT caught (the ratchet would pass on an eighth)');
  }
  const repaired = compare([syntheticHits[0]], syntheticEntries);
  if (repaired.fixed.length !== 1 || repaired.fixed[0].identifier !== 'beta') {
    problems.push(
      'a fixed entry was NOT caught (the ratchet would keep a line for code that is gone)',
    );
  }
  const shifted = compare([{ ...syntheticHits[0], line: 40 }, syntheticHits[1]], syntheticEntries);
  if (shifted.moved.length !== 1 || shifted.added.length || shifted.fixed.length) {
    problems.push('a moved line was not reported as a move, or was counted as a fix');
  }

  // And once for real: plant the exact shape the compliance page shipped, in the scope the gate covers,
  // and prove the measurement sees it. Removed in the same breath, even if the assertion fails.
  const probe = join(ROOT, SCOPE, 'zz-use-before-define-probe.tsx');
  // A GATE THAT WRITES INTO THE TREE IT MEASURES MUST NEVER DO IT ON A TREE IT DID NOT FIND CLEAN. The probe is
  // removed in the finally below on every path this script controls, but an interrupt between the write and the
  // removal leaves a file inside apps/web/src, where the next gate reads it as a real file - and a temp dir is
  // not an option, because the linter has to see the file inside the app. So: refuse on a dirty tree, and refuse
  // when a probe from an earlier run is already there. Both refusals name the reason and exit 2, because a
  // self-test that silently skipped its plant would report a pass it did not prove.
  const dirty = execFileSync('git', ['status', '--porcelain'], {
    cwd: ROOT,
    encoding: 'utf8',
  }).trim();
  if (dirty) {
    console.error(
      'REFUSING --self-test: the tree is dirty, and this self-test writes a probe file into ' +
        `${SCOPE} and removes it. A write into the tree it measures is only safe on a tree it found clean - ` +
        'an interrupt mid-probe leaves a file the next gate reads as real. Commit or stash, then run it again.',
    );
    process.exit(2);
  }
  if (existsSync(probe)) {
    console.error(
      `REFUSING --self-test: ${probe} is already there - a probe from an earlier run that did not finish. ` +
        'Delete it and look at why it was left, because the last run of this gate may have measured it as a real file.',
    );
    process.exit(2);
  }
  try {
    writeFileSync(probe, 'const value = later;\nconst later = 1;\nexport default value;\n', 'utf8');
    const hits = measure(probe);
    if (hits.length !== 1 || hits[0].identifier !== 'later') {
      problems.push(
        `planted probe reported ${hits.length} hit(s) (${hits.map((h) => h.identifier).join(', ') || 'none'}), expected 1 for 'later'`,
      );
    }
    const judgement = compare(hits, []);
    if (judgement.added.length !== 1)
      problems.push('the planted probe was not reported as a new hit');
  } finally {
    rmSync(probe, { force: true });
  }

  if (problems.length) {
    for (const problem of problems) console.error(`✖ ${problem}`);
    console.error(
      `FAIL check-use-before-define: self-test - ${problems.length} refusal(s) did not fire`,
    );
    process.exit(1);
  }
  console.log(
    '✓ self-test: a new hit is caught, a fixed line is caught, a moved line is a note, and the planted TDZ shape is seen',
  );
  process.exit(0);
}

const hits = measure(SCOPE);

if (write) {
  const next = {
    measured_at: new Date().toISOString().slice(0, 10),
    command: COMMAND,
    scope: `${SCOPE}/**/*.{ts,tsx}`,
    rule: RULE,
    why: 'Each entry is a const read before its declaration line inside a callback - a temporal dead zone error TypeScript cannot see. The list may only fall: fix one and delete its line in the same commit.',
    total: hits.length,
    entries: hits.map(({ file, line, identifier }) => ({ file, line, identifier })),
  };
  writeFileSync(RATCHET, `${JSON.stringify(next, null, 2)}\n`, 'utf8');
  console.log(
    `✓ wrote ${RATCHET.replace(ROOT + '/', '')}: ${hits.length} hit(s) in ${new Set(hits.map((h) => h.file)).size} file(s)`,
  );
  process.exit(0);
}

const ratchet = loadRatchet();
const { added, fixed, moved } = compare(hits, ratchet.entries);

if (added.length) {
  for (const hit of added) {
    console.error(
      `✖ NEW  ${hit.file}:${hit.line}  '${hit.identifier}' is read before its declaration line. ` +
        'This throws on mount and paints a blank page; tsc will not tell you. Move the read below the declaration.',
    );
  }
}
if (fixed.length) {
  for (const entry of fixed) {
    console.error(
      `✖ FIXED  ${entry.file}  '${entry.identifier}' (recorded at line ${entry.line}) has no hit left. ` +
        'The ratchet may only fall - delete its line from tools/design-rules/use-before-define.ratchet.json.',
    );
  }
}

if (added.length || fixed.length) {
  console.error(
    `FAIL check-use-before-define: ${added.length} new, ${fixed.length} stale, against ${ratchet.entries.length} recorded`,
  );
  process.exit(1);
}

for (const { entry, now } of moved) {
  console.log(
    `…  ${entry.file}  '${entry.identifier}' moved from line ${entry.line} to ${now}; --write-ratchet refreshes the note`,
  );
}
console.log(
  `✓ use-before-define: ${hits.length} hit(s) in ${new Set(hits.map((h) => h.file)).size} file(s), all recorded, none new ` +
    `(${ratchet.entries.length} in the ratchet, which may only fall)`,
);

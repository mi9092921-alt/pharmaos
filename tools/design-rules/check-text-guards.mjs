#!/usr/bin/env node
/**
 * THE TEXT GUARDS, AS ONE GATE.
 *
 * The defect this was written from, 2026-12-21: a seeded branch name reached
 * the database as a run of u-hex groups (u, four hex digits, repeated) where
 * «صيدلية الرف» belonged. A shell ate the backslashes, the value looked like a value, and it
 * sat there through a full 34-route screenshot run with every exit code zero.
 * Nothing in this tree could have seen it: the i18n gate compares keys and
 * tokens, the numeral gate compares numeral systems, the escape gate reads
 * template literals - and a seeded Arabic column is none of those subjects.
 *
 * Five gates, each answering one question, in the order that matters:
 *
 *   G2  escaped or mojibake text        the cheapest, and the one that would
 *                                       have caught the branch name
 *   G1  wrong script for the field      an Arabic-facing field with no Arabic,
 *                                       or an English-facing field with Arabic
 *   G3  dictionary direction            an ar entry identical to its en entry,
 *                                       an ar entry with no Arabic
 *   G4  mixed script inside one word    a token holding both scripts, or a
 *                                       Latin word with a Cyrillic/Greek lookalike
 *   G5  numerals in seed/import data    one value mixing both numeral systems
 *
 * WHY G5 IS NARROW: the dictionary and screen arms of the numeral rule already
 * belong to check:numeral-system, which has three arms, a ratchet and its own
 * self-test. Two gates on one rule produce two reds for one defect. G5 covers
 * only what that gate cannot see - a value in a seeded row or an imported CSV.
 *
 * WHY THE SELF-TEST RUNS HERE: a gate that has never been red is the defect.
 * The self-test plants a violation in a fixture tree for every gate, requires
 * the exit code and the file:line, and then requires the same gate to pass the
 * clean tree; it also proves the allowlist refuses an entry with no reason and
 * that a ratchet pin holds a known defect green while a stale pin is red. It
 * costs about a second and it is the only evidence that these five can fail.
 *
 * WHAT THIS DOES NOT COVER, named rather than hidden: it reads text, not
 * pixels, so it cannot prove an Arabic value is the RIGHT Arabic; it cannot
 * see a value that arrives from the API at runtime; and it treats "Arabic-
 * facing" and "English-facing" as the structure says (an `ar` dictionary entry,
 * a `*_ar` column) - a field named `name` that holds Arabic in an English
 * column is outside every derivation it has.
 *
 * Usage:
 *   node tools/design-rules/check-text-guards.mjs                 the rule
 *   node tools/design-rules/check-text-guards.mjs --no-selftest    skip the proof
 *   node tools/design-rules/check-text-guards.mjs --fail-fast      stop at the first red
 *   node tools/design-rules/check-text-guards.mjs --json           machine-readable (per gate)
 */
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '../..');
const GUARDS = path.join(ROOT, 'scripts', 'guards');

const ORDER = [
  ['G2', 'g2-escaped-text.mjs'],
  ['G1', 'g1-wrong-script.mjs'],
  ['G3', 'g3-dictionary-direction.mjs'],
  ['G4', 'g4-mixed-word.mjs'],
  ['G5', 'g5-numerals.mjs'],
];

const argv = process.argv.slice(2);
if (argv.includes('--help') || argv.includes('-h')) {
  process.stdout.write(
    [
      'Run the five text guards (G2, G1, G3, G4, G5) over the repository.',
      '',
      'Usage: node tools/design-rules/check-text-guards.mjs [--no-selftest] [--fail-fast] [gate flags]',
      '',
      'Gate flags are passed through: --root, --dict, --seed, --allowlist, --ratchet, --strict, --json, --quiet.',
      'The self-test runs first unless --no-selftest is given.',
    ].join('\n') + '\n',
  );
  process.exit(0);
}

const skipSelfTest = argv.includes('--no-selftest');
const failFast = argv.includes('--fail-fast');
const passThrough = argv.filter((arg) => arg !== '--no-selftest' && arg !== '--fail-fast');

function spawn(script, args, options = {}) {
  return spawnSync(process.execPath, [script, ...args], {
    cwd: ROOT,
    encoding: 'utf8',
    ...options,
  });
}

if (!skipSelfTest) {
  const self = spawn(path.join(GUARDS, 'selftest.mjs'), []);
  const output = `${self.stdout ?? ''}${self.stderr ?? ''}`;
  // A SELF-TEST THAT COULD NOT RUN IS NOT A SELF-TEST THAT PASSED. A missing
  // node, a deleted script or a signal is NOT RUN, and NOT RUN is red.
  if (self.error || self.status === null) {
    process.stdout.write(
      `text guards: 0/5 gates passed (self-test NOT RUN - ${String(self.error?.message ?? 'killed by a signal')})\n`,
    );
    process.exit(1);
  }
  const summary = output.split('\n').filter((line) => line.startsWith('text guards self-test'));
  if (self.status !== 0) {
    process.stdout.write(output);
    process.stdout.write(
      '\ntext guards: 0/5 gates passed (the self-test failed: a gate that cannot be proved red is not trusted)\n',
    );
    process.exit(1);
  }
  process.stdout.write(`  self-test: ${summary.join(' ') || 'passed'}\n`);
}

const results = [];
for (const [id, file] of ORDER) {
  const started = Date.now();
  const result = spawn(path.join(GUARDS, file), ['--root', ROOT, ...passThrough], {
    stdio: 'inherit',
  });
  // Same rule one level down: a gate that never ran measured nothing, and a
  // crash is loud rather than green. `error` is set when the spawn itself
  // failed (ENOENT), and a null status means a signal killed it.
  const notRun = Boolean(result.error) || result.status === null;
  results.push({
    id,
    status: notRun ? null : result.status,
    notRun,
    why: notRun ? String(result.error?.message ?? 'killed by a signal') : '',
    ms: Date.now() - started,
  });
  if ((notRun || result.status !== 0) && failFast) break;
}

const failed = results.filter((result) => result.notRun || result.status !== 0);
const notRun = ORDER.length - results.length;

process.stdout.write('\n');
for (const result of results) {
  const state = result.notRun
    ? `NOT RUN (${result.why})`
    : result.status === 0
      ? 'PASS'
      : `FAIL (exit ${result.status})`;
  process.stdout.write(`  ${result.id} ${state} · ${result.ms} ms\n`);
}
if (notRun > 0) process.stdout.write(`  ${notRun} gate(s) not run (--fail-fast)\n`);
process.stdout.write(
  `text guards: ${results.length - failed.length}/${ORDER.length} gates passed${
    failed.length ? ` - failing: ${failed.map((result) => result.id).join(', ')}` : ''
  }\n`,
);

process.exitCode = failed.length === 0 ? 0 : 1;

#!/usr/bin/env node
/**
 * A KEY NOBODY CAN PROVE EXISTS HAS NO AUTHOR.
 *
 * `t()` returns its own key when the dictionary has no entry. For a static key that is the right default:
 * a missing label shows up, somebody sees `roles.title` on a screen, and fixes it. For an interpolated key
 * it is the wrong default, because there is no author to see it: the first API error code this build has
 * not learned printed "errors.E-CAT-999" in Latin inside an Arabic sentence, and the same shape put
 * `inventory` / `sales` / `settings` where the roles headings belong and printed raw keys and JSON in the
 * about screen's «تفاصيل فنية» panel. Three screens, one cause.
 *
 * So the rule is mechanical: `t(` with a template literal is a finding. A dynamic lookup belongs in a
 * function that can answer null and let the generic sentence stand - errorTextForCode does that now.
 *
 * THE RATCHET, AND WHY IT IS HONEST. The first run measured 101 such calls in 40 files. A gate that starts
 * 101 red is a gate somebody deletes at 2am, and the fix is per-site work that belongs to the lanes that own
 * the screens. So the count is recorded and may only fall: a new interpolated key exits 1, and a run that
 * measures fewer exits 3 STALE so the record is lowered in the same commit instead of being left as slack.
 *
 * Usage: node tools/design-rules/check-dynamic-keys.mjs [--plant] [--write-ratchet]
 */
import { execFileSync } from 'node:child_process';
import { readFileSync, readdirSync, writeFileSync, statSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const SRC = join(ROOT, 'apps/web/src');
const RATCHET = join(HERE, 'dynamic-keys.ratchet.json');

// A RECORD WITHOUT A DATE IS NOT A RECORD. This wrote `process.env.GATE_SHA ?? 'unrecorded'`, and nothing
// in the repository ever set GATE_SHA - so every record this gate has written says "unrecorded", and the
// read path then called it "an unknown sha". Four gates in this tree already refuse a record that cannot
// name the commit it was measured at (check-target-size.mjs:1460, sweep-nested-reads.mjs:142,
// check-title-facts.mjs:140, check-three-states.mjs:325); this is the same refusal, on both sides: the
// write falls back to the commit git can name, and a record that still carries no date is refused instead
// of being read as a number.
const gitSha = () => {
  try {
    return execFileSync('git', ['rev-parse', '--short', 'HEAD'], { encoding: 'utf8' }).trim();
  } catch (error) {
    console.error(
      `dynamic-keys: NOT RUN - cannot read the commit (git: ${String(error.message).split('\n')[0]}), and a record with no sha is a number without provenance`,
    );
    process.exit(78);
  }
};

const walk = (dir, out = []) => {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      walk(full, out);
      continue;
    }
    if (/\.(ts|tsx)$/.test(name) && !/\.test\.(ts|tsx)$/.test(name)) out.push(full);
  }
  return out;
};

/** Comments are not code: a comment explaining this rule must not count as a violation of it. */
const stripComments = (text) =>
  text.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/(^|[^:])\/\/[^\n]*/g, '$1');

const scan = (text) => {
  const findings = [];
  const lines = stripComments(text).split('\n');
  lines.forEach((line, index) => {
    // `t(` immediately followed by a backtick is an interpolated key. `t('...')` and `t("...")` are
    // literals, and a literal that is missing from the dictionary is a finding for check:i18n, not here.
    // THREE SHAPES, ONE CAUSE: a key that has no author.
    //   1. t(`prefix.${value}`)   an interpolated key: nobody can prove the entry exists
    //   2. t(key)                 a key held in a variable: the same, one step removed
    //   3. t(...) === <same key>  using t()'s own fallback as the probe for a missing entry, which is the
    //                             fallback doing duty as an API - the exchange panel reads
    //                             t(`returns.status_${s}`) === `returns.status_${s}` to decide whether to
    //                             show the key itself, so the key ships when the entry is missing
    let hit = null;
    if (/\bt\(\s*`/.test(line)) hit = 'interpolated key';
    else if (/\bt\(\s*[A-Za-z_$][A-Za-z0-9_$]*\s*[,)]/.test(line)) hit = 'key from a variable';
    else if (/\bt\([^;]*\)\s*===/.test(line)) hit = 't() fallback used as a probe';
    if (hit) findings.push({ line: index + 1, kind: hit, text: line.trim().slice(0, 120) });
  });
  return findings;
};

if (process.argv.includes('--plant')) {
  // THE PLANT IS THE SHAPE THE DEFECT HAD, written into a synthetic source and scanned by the same function.
  const planted = scan(
    "const a = t(`errors.${code}`);\nconst b = t(key);\nconst c = t('roles.title');\n",
  );
  const caught = planted.length === 2 && planted[0].line === 1 && planted[1].line === 2;
  console.log(
    `dynamic keys: plant ${caught ? 'caught' : 'NOT CAUGHT'} - an interpolated key and a key from a variable are findings, a literal key is not`,
  );
  process.exit(caught ? 0 : 1);
}

const files = walk(SRC);
if (files.length === 0) {
  console.error('dynamic keys: the walk found no source - a scan of nothing is not a clean tree');
  process.exit(2);
}

const findings = [];
for (const file of files) {
  for (const hit of scan(readFileSync(file, 'utf8'))) {
    findings.push({ file: relative(ROOT, file), ...hit });
  }
}
const byFile = new Map();
for (const finding of findings) byFile.set(finding.file, (byFile.get(finding.file) ?? 0) + 1);

const recorded = existsSync(RATCHET) ? JSON.parse(readFileSync(RATCHET, 'utf8')) : null;
const summary = `dynamic keys: ${findings.length} key(s) that no author can see fail, in ${byFile.size} of ${files.length} file(s) scanned`;

if (process.argv.includes('--write-ratchet')) {
  writeFileSync(
    RATCHET,
    `${JSON.stringify(
      {
        count: findings.length,
        // THE COUNT ALONE CANNOT BE DRIVEN DOWN. A lane that fixes its own line and still sees the total
        // rise has no way to tell which of a hundred findings is the new one: it goes looking in the wrong
        // file, or concludes the fix did not work and reverts it. The per-file counts are what let a run
        // name the file whose number rose.
        by_file: Object.fromEntries([...byFile.entries()].sort(([a], [b]) => a.localeCompare(b))),
        measured_at: process.env.GATE_SHA ?? gitSha(),
        why: 'Every entry is a t() call with a template literal: a key no author can see fail, because t() returns the key and the key ships. The number may only fall. The fix per site is a resolver that answers null and lets the generic sentence stand, as errorTextForCode does.',
      },
      null,
      2,
    )}\n`,
  );
  console.log(`${summary}\nwrote ${relative(ROOT, RATCHET)}: ${findings.length}`);
  process.exit(0);
}

if (!recorded) {
  console.log(
    `${summary}\nREFUSING: no ${relative(ROOT, RATCHET)} - record the count with --write-ratchet before this row can pass`,
  );
  process.exit(2);
}

// A RECORD THAT CANNOT BE DATED IS NOT A BASELINE. 'unrecorded' is the value this gate used to write when
// nothing set GATE_SHA, and reading it back as a comparison is a green row nobody can attribute to a tree.
if (!recorded.measured_at || recorded.measured_at === 'unrecorded') {
  console.error(
    `\ndynamic-keys: the record carries no measured_at (it says ${JSON.stringify(recorded.measured_at ?? null)}). A count without the commit it was measured at is a number without provenance, and this row would be green off it. Re-record with --write-ratchet on a commit.`,
  );
  process.exit(2);
}

if (findings.length > recorded.count) {
  // EVERY FINDING, NOT THE FIRST FORTY. This printed forty of a hundred and three and then said "1 new", so
  // the one line the lane had to fix was the one line the report withheld - a count nobody could act on,
  // which is the same defect as a number whose population is narrower than its name.
  for (const finding of findings)
    console.log(`  ✖ ${finding.file}:${finding.line}  ${finding.text}`);
  const before = recorded.by_file ?? {};
  const rose = [...byFile.entries()]
    .map(([file, count]) => ({ file, count, was: before[file] ?? 0 }))
    .filter((row) => row.count > row.was)
    .sort((a, b) => b.count - b.was - (a.count - a.was));
  if (rose.length) {
    console.log(
      `  NEW SINCE THE RECORD: ${rose.map((row) => `${row.file} +${row.count - row.was}`).join(', ')}`,
    );
  } else if (recorded.by_file) {
    console.log(
      '  NEW SINCE THE RECORD: no file rose - the total moved without a file moving, which means a file was renamed or a count was read twice',
    );
  } else {
    console.log(
      `  NEW SINCE THE RECORD: cannot say - the record at ${recorded.measured_at} carries no per-file counts, so no file can be named. Re-record with --write-ratchet to make the next run name them.`,
    );
  }
  console.log(
    `${summary}, recorded ${recorded.count} - ${findings.length - recorded.count} new. A dynamic key has no author to see it fail: route it through a resolver that answers null.`,
  );
  process.exit(1);
}
if (findings.length < recorded.count) {
  console.log(
    `${summary}, recorded ${recorded.count} - STALE by ${recorded.count - findings.length}. Lower the record with --write-ratchet in this commit.`,
  );
  process.exit(3);
}
console.log(`${summary}, recorded ${recorded.count} - no new interpolated key`);

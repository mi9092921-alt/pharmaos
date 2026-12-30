#!/usr/bin/env node
/**
 * installer/check-migration-count.mjs — the number a person reads on install day.
 *
 * Why this exists. `installer/README.md` told the reader that first run applies "30 ترحيل". On 30
 * December 2026 the tree carried 250 migration files, and the runner applies every `*.sql` in
 * `supabase/migrations` in filename order (`migrations_runner._load_migrations`). The guide was not
 * off by a rounding: it described a tree from months earlier, and the number a support call reads
 * out loud was the one thing on that page nobody could check. Task ٦.١١ of `docs/erp-plan-v5.md` is
 * exactly that: "what a human will read on install day", corrected against the tree.
 *
 * WHY IT NO LONGER COMPARES A HAND-WRITTEN NUMBER. The first version of this script read the count
 * the guide stated and failed when the tree disagreed. That was still a number in prose, and on the
 * same day it was written, eleven migrations landed from other lanes between the commit that wrote
 * "250" and the assembly that shipped them: the check went red on the very tree it was supposed to
 * vouch for, and the row that closed on "passes 250/250" was false by the time a reader saw it. A
 * document that states a count is wrong from the first migration after it is written, and nobody
 * learns that until somebody runs the check. So the guide states no count. It names the command
 * that prints one, and this script prints the count of the tree it is standing in, every run. The
 * defect the check exists for — a number in the guide that no longer matches the tree — is refused
 * by construction: a hand-written count in that sentence is now itself the failure.
 *
 * Usage:
 *   node installer/check-migration-count.mjs                    # judge this tree's guide
 *   node installer/check-migration-count.mjs --count            # just print the tree's count
 *   node installer/check-migration-count.mjs --readme <path>    # another copy of the guide
 *   node installer/check-migration-count.mjs --plant            # prove both halves go red
 */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const MIGRATIONS_DIR = join(REPO_ROOT, 'supabase', 'migrations');
const COMMAND = 'node installer/check-migration-count.mjs';

function argValue(flag) {
  const i = process.argv.indexOf(flag);
  return i === -1 ? null : process.argv[i + 1];
}

function treeCount() {
  return readdirSync(MIGRATIONS_DIR).filter((name) => name.endsWith('.sql')).length;
}

/** The guide's `migrate` lines — where a reader meets the install-day step. */
function migrateLines(text) {
  return text.split(/\r?\n/).filter((line) => /`migrate`/.test(line));
}

/**
 * Judge one copy of the guide against one tree.
 *
 * Three failures, all of them the same defect seen from a different side: a count written by hand
 * where the tree can change under it, a pointer to a command that is not there, and the whole step
 * gone. The count is searched for across the whole guide, not only the migrate line, because a
 * number that drifts is a number that drifts wherever it was written.
 */
function judge(readmePath, expected) {
  const text = readFileSync(readmePath, 'utf8');
  const lines = migrateLines(text);
  if (lines.length === 0) {
    console.error(
      `FAIL  ${readmePath}: no \`migrate\` step found. The install-day step has to be stated where ` +
        'the reader meets it; restore it and name the command that prints the count ' +
        `(${COMMAND}).`,
    );
    return 1;
  }
  // Arabic-Indic digits too: a count is a count in either numeral system, and the guide is Arabic.
  const stated = /([0-9\u0660-\u0669]+)\s*ترحيل/.exec(text);
  if (stated !== null) {
    console.error(
      `FAIL  ${readmePath}: the guide states "${stated[1]} ترحيل". A hand-written count is the ` +
        'defect this check exists for: it read 30 when the tree held 250, and 250 when the tree ' +
        `held 261 (this tree holds ${expected}). Remove the number and let the sentence name the ` +
        `command that prints one (${COMMAND}); a count in prose is wrong from the next migration on.`,
    );
    return 1;
  }
  if (!lines.some((line) => line.includes(COMMAND))) {
    console.error(
      `FAIL  ${readmePath}: the migrate step states no count, which is right, but it does not ` +
        `name the command that prints one (${COMMAND}). A reader who cannot run it has no number ` +
        'at all, which is the other half of the original defect.',
    );
    return 1;
  }
  console.log(
    `PASS  ${readmePath}: no hand-written count anywhere in the guide, and the migrate step names the command.`,
  );
  console.log(`COUNT ${expected} migrations in supabase/migrations on this tree.`);
  return 0;
}

if (process.argv.includes('--count')) {
  console.log(treeCount());
  process.exit(0);
}

if (process.argv.includes('--plant')) {
  // A check nobody has seen go red is a check that might be comparing a value to itself. Both ways
  // this one is supposed to fail are planted here: a guide that states a wrong count, and a guide
  // that dropped the sentence entirely. Both must be refused.
  const { mkdtempSync, writeFileSync, rmSync } = await import('node:fs');
  const { tmpdir } = await import('node:os');
  const dir = mkdtempSync(join(tmpdir(), 'migration-count-'));
  const cases = [
    ['a guide that states a count', '`migrate` (3 ترحيل + RBAC seeds من SQL المجمّد) → wizard\n'],
    ['a guide with no migrate step at all', 'التشغيل الأول: التثبيت ثم wizard\n'],
    [
      'a guide that names no command',
      '`migrate` (كل ملفات supabase/migrations + RBAC seeds) → wizard\n',
    ],
    [
      'a guide whose count hides in another section',
      '`migrate` (كل ملفات supabase/migrations؛ `node installer/check-migration-count.mjs`) → wizard\n\nيطبّق ٣٠٠ ترحيلاً.\n',
    ],
  ];
  let red = 0;
  for (const [label, body] of cases) {
    const planted = join(dir, 'README.md');
    writeFileSync(planted, body, 'utf8');
    if (judge(planted, treeCount()) !== 0) {
      console.log(`PASS  planted: ${label} was refused.`);
      red += 1;
    } else {
      console.error(`FAIL  planted: ${label} passed, so this check cannot go red on it.`);
    }
  }
  rmSync(dir, { recursive: true, force: true });
  if (red !== cases.length) {
    console.error(
      `FAIL  ${cases.length - red} of ${cases.length} plants passed; the check proves nothing.`,
    );
    process.exit(1);
  }
  console.log(`PASS  all ${cases.length} plants were refused, so the check measures the guide.`);
  process.exit(0);
}

const readme = argValue('--readme') ?? join(REPO_ROOT, 'installer', 'README.md');
process.exit(judge(readme, treeCount()));

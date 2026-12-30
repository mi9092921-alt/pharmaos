#!/usr/bin/env node
/**
 * IS THE CONTRAST ROW STABLE? THE REGISTER ASKS THE RECORD, IT DOES NOT MEASURE.
 *
 * The contrast sweep is a browser pass over 36 page-state-width rows and takes about two minutes. It
 * is not stable: five sequential runs on one bundle on 25 Dec 2026 produced five different failing
 * sets, and a --repeat 2 run had exchange/result failing at both widths in both runs while the single
 * run right after had it clean. A row that is red on one run and green on the next is an instrument
 * that cannot repeat itself, and a register that reports it as red teaches the reader to fix the wrong
 * screens.
 *
 * SO THE MEASUREMENT AND THE VERDICT ARE TWO THINGS, and they run in two places. The nightly job runs
 * `check-contrast-rendered.mjs --repeat 5 --record`, which compares the failing sets across its runs
 * and writes one of three verdicts. This row READS that record. The register must not run the repeat
 * itself: it takes 25 to 40 minutes on every push already, and making one row five times slower inside
 * it would cost more than the instability does - and a register people skip measures nothing at all.
 *
 * THE THREE STATES ARE NOT TWO. green (no failing row in any run), red (the same failing set in every
 * run), UNSTABLE (the runs disagreed). UNSTABLE has its own exit code, 75, so it can never be read as
 * either of the others, and the record carries the run count and every set so the sentence can name
 * them.
 *
 * THE RECORD IS ON A REF, NOT IN THE TREE, AND THIS READER HAS NO BRANCH FALLBACK. Until 28 Dec 2026
 * the bot committed its verdict onto the branch it had just measured, which made the tip a commit the
 * record could never name - so this file carried a sameTree / carried / covered dance to decide whether
 * a verdict about one commit could stand for another, and every register that consumed it had to be
 * told about record commits. The verdict is now written to `contrast-record`, one file per measured
 * sha, and the question this row asks is the only one a record can answer: DOES THE REF HOLD A VERDICT
 * FOR THIS SHA? There is no dance left, because a record keyed by a sha cannot be about another tree.
 *
 * DATED FINDING, 30 DEC 2026: UNTIL THAT DAY EVERY RECORD ON THIS REF WAS ABOUT MAIN, AND THE RUN THAT
 * PRODUCED IT WAS ABOUT A BRANCH COMMIT. The producer (contrast-stability.yml) checked out `ref: main`
 * unconditionally, for every trigger, so a push to integration or plan-execution rendered main's tree and
 * filed the verdict under main's sha. Measured on run 52644445115, the push of b795ed4 to integration: the
 * bundle said sourceCommit=2cc4cc87595786a585ddbf8f4be14fa45556ac5c (main's tip), and the record step
 * wrote contrast-stability/2cc4cc87....json while printing "nothing is written to integration".
 *
 * What that means for a reader of the records, stated exactly, because the loose version is wrong in a way
 * that would make people distrust good records: a record's sha WAS always rendered - it is a main tip, and
 * the tree behind it really was that commit's - so the records on this ref are true statements about main.
 * What was never rendered is the RUN's sha: no integration or plan-execution commit has ever been
 * contrast-certified, and a green contrast job in a design run on a branch was evidence about main wearing
 * that branch's run number. That is the shape that makes a reader trust the wrong commit, and it is also
 * why this row answered NOT RUN on those pushes: it asked for the pushed sha or its parent, and the ref
 * held neither.
 *
 * Fixed in the producer on 30 Dec 2026 (commit 07bca0b): the checkout is the sha the run is about, with an
 * assertion right after it that fails before the sweep spends its budget if the two ever differ. A record
 * written before that date is still valid for the sha in its filename, and it says nothing about any
 * branch.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, '..', '..');

// WHERE THE VERDICT LIVES. A branch of its own, keyed by the sha the sweep measured, exactly as the API
// gate's record is - one mechanism for one defect beats two, and the API gate's version is the one this
// copies rather than reinvents.
const RECORD_REF = process.env.CONTRAST_RECORD_REF ?? 'contrast-record';
const RECORD_DIR = 'contrast-stability';

// THE PATH A RECORD COMMIT MAY CARRY, AND NOTHING ELSE - FROZEN 28 DEC 2026. It can now only describe
// HISTORY: the writer stopped committing to the branch, so nothing new can appear here. A path added to
// this list means a writer started committing to a branch again, which is the defect the ref ends.
const RECORD_PATHS = ['apps/web/harness/contrast-stability.json'];

const git = (args, cwd = REPO) => {
  try {
    // stderr is discarded: this reader probes for files that are legitimately absent, and git's "fatal:"
    // lines for a probe are noise a reader of the register should not have to skip past.
    return execFileSync('git', args, {
      cwd,
      encoding: 'utf8',
      timeout: 20000,
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
  } catch {
    return null;
  }
};

const refPresent = (repo) =>
  git(['rev-parse', '--verify', `refs/heads/${RECORD_REF}`], repo) !== null;

const refNames = (repo) => {
  const listing = git(['ls-tree', '--name-only', `${RECORD_REF}:${RECORD_DIR}`], repo);
  return listing
    ? listing
        .split('\n')
        .map((l) => l.trim())
        .filter(Boolean)
    : [];
};

const refRecord = (repo, name) => git(['show', `${RECORD_REF}:${RECORD_DIR}/${name}`], repo);

const FETCH_HINT = `git fetch --no-tags origin +refs/heads/${RECORD_REF}:refs/heads/${RECORD_REF}`;

/**
 * WHICH RECORD ANSWERS FOR THIS TREE, and whether it is the tree's own or a record-only child's.
 * Returns { name, body, arm } or null. Both arms read the ref; neither reads the tree.
 */
export function resolveRecord(repo = REPO) {
  const head = git(['rev-parse', 'HEAD'], repo);
  if (!head) return { error: 'cannot establish which commit this is: no git, or no checkout.' };
  if (!refPresent(repo))
    return {
      error:
        `the ref ${RECORD_REF} is not in this clone, so the contrast verdict cannot be read at all and ` +
        `this row's state is unknown. Fetch it by name: ${FETCH_HINT}. There is no in-tree copy to fall ` +
        'back to: since 28 Dec 2026 the record lives only on the ref.',
    };
  const names = refNames(repo);
  const own = `${head}.json`;
  if (names.includes(own))
    return { name: own, body: refRecord(repo, own), arm: 'this-sha', sha: head };

  // THE TRANSITIONAL ARM: a record-only child of a certified parent. It exists because record commits
  // are still in this history, it says on the line that it answered, and it goes away with the last of
  // them - together with RECORD_PATHS.
  const parent = git(['rev-parse', `${head}^`], repo);
  if (parent && names.includes(`${parent}.json`)) {
    const changed = git(['diff', '--name-only', `${parent}..${head}`], repo) ?? '';
    const paths = changed
      .split('\n')
      .map((p) => p.trim())
      .filter(Boolean);
    if (paths.length > 0 && paths.every((p) => RECORD_PATHS.includes(p)))
      return {
        name: `${parent}.json`,
        body: refRecord(repo, parent),
        arm: 'parent',
        sha: parent,
        paths,
      };
  }
  return {
    error:
      `the ref ${RECORD_REF} holds no verdict for ${head.slice(0, 12)} (${RECORD_DIR}/${own} is not ` +
      `there), and none for its parent ${parent ? parent.slice(0, 12) : 'unknown'} as a record-only ` +
      'commit.',
  };
}

function judge(record, resolved) {
  const {
    runs,
    verdict,
    sets = [],
    counts = {},
    sha = resolved.sha ?? 'an unrecorded commit',
    taken_at = 'unknown',
  } = record;
  const where =
    `READ FROM THE REF: ${RECORD_REF}:${RECORD_DIR}/${resolved.name} - ` +
    `recorded ${taken_at} on ${sha} over ${runs} run(s), ` +
    (resolved.arm === 'parent'
      ? `TRANSITIONAL ARM: carried by this commit, whose only change is ${resolved.paths.join(', ')}`
      : 'for this commit');

  if (verdict === 'green') {
    console.log(`PASS  every page-state-width row measured clean in all ${runs} run(s), ${where}`);
    return 0;
  }
  if (verdict === 'red') {
    console.log(`FAIL  ${sets[0] || 'a failing row'} in every one of ${runs} run(s), ${where}`);
    return 1;
  }
  if (verdict === 'unstable') {
    console.log(
      `UNSTABLE  ${sets.length} different failing set(s) over ${runs} run(s), ${where} - this row is ` +
        'not red and it is not green; the instrument cannot repeat itself:',
    );
    for (const set of sets)
      console.log(`  ${counts[set] ?? '?'} of ${runs}: ${set || '(no failing row)'}`);
    return 75;
  }
  // A RECORD WITH A VERDICT NOBODY DEFINED IS NOT A VERDICT. Refuse rather than guess which of the three
  // it was: a reader that treats an unknown word as green is the failure mode this file exists to stop.
  console.log(
    `NOT RUN  the record at ${RECORD_REF}:${RECORD_DIR}/${resolved.name} says verdict "${verdict}", ` +
      'which is not green, red or unstable; a word this check does not know is not a verdict',
  );
  return 78;
}

/**
 * THE CONTROL IS PART OF THE INSTRUMENT. Every arm below builds a throwaway repository and asks the real
 * resolver, so no fallback can be re-introduced without a red here.
 */
export function selfTest() {
  const dir = mkdtempSync(join(tmpdir(), 'contrast-ref-'));
  const run = (cwd, ...args) => git(args, cwd);
  const commit = (cwd, message, stamp) => {
    const env = { ...process.env };
    if (stamp) env.GIT_AUTHOR_DATE = env.GIT_COMMITTER_DATE = stamp;
    execFileSync('git', ['-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', message], {
      cwd,
      env,
      timeout: 20000,
    });
  };
  const writeTreeRecord = (cwd, content) => {
    const path = join(cwd, RECORD_PATHS[0]);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, content);
  };
  const results = [];
  try {
    execFileSync('git', ['init', '-q', '-b', 'main', dir], { timeout: 20000 });
    writeFileSync(join(dir, 'a.txt'), 'first\n');
    run(dir, 'add', '-A');
    commit(dir, 'base');
    const certified = run(dir, 'rev-parse', 'HEAD');

    // THE REF, keyed by the sha the sweep measured.
    run(dir, 'checkout', '-q', '-b', 'record-holding');
    execFileSync('git', ['-C', dir, 'checkout', '-q', '-b', RECORD_REF], { timeout: 20000 });
    execFileSync('mkdir', ['-p', join(dir, RECORD_DIR)], { timeout: 20000 });
    writeFileSync(join(dir, RECORD_DIR, `${certified}.json`), JSON.stringify({ sha: certified }));
    run(dir, 'add', '-A');
    commit(dir, 'the verdict');
    run(dir, 'checkout', '-q', 'record-holding');

    // arm 1: the ref holds THIS sha -> a record, from this sha.
    let got = resolveRecord(dir);
    results.push(['the ref holds this sha: a verdict for this commit', got?.arm === 'this-sha']);

    // arm 2: a record-only child of the certified sha -> carried, by the transitional arm.
    writeTreeRecord(dir, '{"stale":true}\n');
    run(dir, 'add', '-A');
    commit(dir, 'a record-only child');
    got = resolveRecord(dir);
    results.push(['a record-only child of the certified sha: carried', got?.arm === 'parent']);

    // arm 3: the same child with a source file in it -> NOT carried.
    run(dir, 'reset', '-q', '--hard', certified);
    writeTreeRecord(dir, '{"stale":true}\n');
    writeFileSync(join(dir, 'a.txt'), 'changed\n');
    run(dir, 'add', '-A');
    commit(dir, 'a record plus a source change');
    got = resolveRecord(dir);
    results.push(['the same child carrying a source file: NOT carried', !got?.arm && !!got?.error]);

    // arm 4: a child whose parent is not certified -> NOT carried.
    run(dir, 'reset', '-q', '--hard', certified);
    writeFileSync(join(dir, 'a.txt'), 'second\n');
    run(dir, 'add', '-A');
    commit(dir, 'a source change nobody measured');
    got = resolveRecord(dir);
    results.push(['a child whose parent is not certified: NOT carried', !!got?.error]);

    // arm 5: the ref holds nothing for this sha AND a stale tree copy is sitting in the tree -> RED path.
    // The tree copy is exactly what a fallback would read, so this arm is the one that proves there is none.
    writeTreeRecord(dir, JSON.stringify({ sha: certified, verdict: 'green' }));
    run(dir, 'add', '-A');
    commit(dir, 'a stale tree copy with no verdict on the ref for this sha');
    got = resolveRecord(dir);
    results.push([
      'ref empty for this sha with a stale tree copy: refused',
      !!got?.error && !got?.body,
    ]);

    // arm 6: the ref not fetched at all -> refused, naming the fetch.
    run(dir, 'branch', '-D', RECORD_REF);
    got = resolveRecord(dir);
    results.push([
      'the ref not fetched at all: refused, naming the fetch',
      !!got?.error && got.error.includes(FETCH_HINT),
    ]);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
  let bad = 0;
  for (const [name, ok] of results) {
    if (!ok) bad += 1;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}`);
  }
  return bad ? 1 : 0;
}

if (process.argv.includes('--self-test')) process.exit(selfTest());

// THE RECORD, READ ONCE - for the same reason and on the same day as check-api-gate-fresh: the bounded
// wait needed a token to tell a slow writer from a missing one, the job that runs this row has none, and
// the reader took the no-writer path every time it mattered. What is left says only what the record says:
// there is no verdict for this sha, and none for its parent as a record-only commit.
let resolved = resolveRecord(REPO);
if (resolved.error) {
  console.log(`NOT RUN  ${resolved.error}`);
  process.exit(78);
}
let record;
try {
  record = JSON.parse(resolved.body);
} catch (error) {
  console.log(
    `NOT RUN  the record at ${RECORD_REF}:${RECORD_DIR}/${resolved.name} is not readable JSON ` +
      `(${error.message}); a record nobody can parse is not a verdict`,
  );
  process.exit(78);
}
process.exit(judge(record, resolved));

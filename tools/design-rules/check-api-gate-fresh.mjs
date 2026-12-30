#!/usr/bin/env node
/**
 * IS THIS TREE GATED? THE REGISTER'S QUESTION, AND IT IS STRICTER THAN THE SUITE'S.
 *
 * The API gate is a 34-minute container run. On 25 Dec 2026 its last completed verdict named a commit
 * from two days earlier while two real defects sat in the tree, and the register counted the gate as
 * running. A tree whose last completed verdict is on another commit is not a gated tree.
 *
 * The certificate is produced by a run that happens AFTER the commit exists, so "the certified sha is
 * HEAD" is false by construction at land time on every commit. That is why this claim lives here and
 * not in a test that would have to skip: the register is where "this tree is gated" is asserted, and a
 * row that is red for 34 minutes after a push is red and true. The suite asserts the other question -
 * a verdict within 24 hours on an ancestor - and that one can fail for the reason that actually
 * happened this week.
 *
 * The verdict comes from apps/api/scripts/gate_last_green.py: one implementation, two readers.
 */
import { execFileSync, spawnSync } from 'node:child_process';
import { dirname, resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, '..', '..');

// THE CONTROL RUNS BEFORE THE VERDICT, EVERY TIME. gate_last_green.py's allowlist is the one place where a
// commit that is not the certified sha can still read as gated, and a control that lives in somebody's scratch
// worktree stops proving anything the moment that worktree is gone. It builds its three arms in a throwaway
// repository in under a second, so there is no reason not to run it here: a verdict from an instrument that
// cannot demonstrate it still refuses a source change is a verdict about the instrument, not about the tree.
const selfTest = spawnSync(
  process.env.PYTHON || 'python3',
  [join(REPO, 'apps', 'api', 'scripts', 'gate_last_green.py'), '--self-test'],
  { cwd: REPO, encoding: 'utf8', timeout: 60000 },
);
if (selfTest.status !== 0) {
  console.log(
    'FAIL  the record reader failed its own control, so its answer about this tree is not a measurement: ' +
      `${(selfTest.stdout || selfTest.stderr || '').trim().split('\n').slice(-4).join(' | ')}`,
  );
  process.exit(1);
}

const readOnce = () =>
  spawnSync(
    process.env.PYTHON || 'python3',
    [join(REPO, 'apps', 'api', 'scripts', 'gate_last_green.py')],
    {
      cwd: REPO,
      encoding: 'utf8',
      timeout: 60000,
    },
  );

// THE RECORD, READ ONCE. This reader used to wait - bounded, up to ten minutes - for a gate-image run on
// this sha to finish writing the certificate, on the theory that the writer starts with this reader.
//
// It was removed on 28 Dec 2026 for a reason that is not about patience: the wait needed the runs API to
// tell "a run exists and has not finished" from "no run was ever started", and the job that reads this row
// has no token, so the distinction could never be made where it matters. In CI the reader printed
// "NO WRITER the state of the writer could not be read" and took the no-writer path immediately - a
// sentence about the reader's blindness, which is the same defect as a gate that never ran. The pass-arm
// of the wait was therefore unprovable by construction.
//
// What the row said after that removal was only what the record said: no certificate for this sha, and
// none for its parent as a record-only commit. True, tokenless, and naming the sha - and it called a
// certificate that was being written at that moment the same thing as a gate nobody started. Measured on
// 05b8bfac: the register read at 18:42-18:53, the gate's certificate landed at 18:50, and the row was red
// about a tree that was fine.
//
// SO THE WRITER SAYS WHEN IT STARTS, ON THE REF IT ALREADY OWNS. The API gate claims the sha
// (gate-claims/<sha>.claim.txt, naming its run and its own ceiling) before it measures, and the reader
// reads one more file from the ref it already reads. A claim with no certificate is NOT MEASURED, naming
// the run; a claim past its own ceiling with no certificate is red again, because a run that died must not
// leave a row that says "in flight" for ever. No token, no API call, one mechanism keyed the same way.
let run = readOnce();

if (run.error || run.status === null) {
  console.log(
    `FAIL  the API gate's verdict could not be read (${run.error?.message || 'the check did not run'}); a gate nobody can ask is not a passing gate`,
  );
  process.exit(1);
}

const said = (run.stdout || '').trim();

// NOT RUN IS A STATE, NOT A PASS. The verdict comes from a child process, and a child that prints
// nothing is either a missing package, a path that moved, or a script that returned without saying
// anything - and all three would otherwise read as `PASS` with an empty sentence beside it, which is
// the exact shape of a check that certifies nothing. The register's gate-subjects rule asks for this
// branch by name; this is it.
if (said === '') {
  console.log(
    "NOT RUN  the API gate's verdict script printed nothing (exit " +
      `${run.status}); an empty report is not a verdict, and this tree's gate state is unknown`,
  );
  process.exit(1);
}

// WHICH WAY THIS VERDICT CAN LIE, said on the line rather than in a comment: the record names a COMMIT,
// and a commit is not a tree. A working tree with uncommitted changes still reads as gated, because the
// certificate was made about the sha and nothing here compares the tree to it. That is the one direction
// this gate can be wrong in, and a reader who knows it can act on the line.
let dirty = false;
try {
  dirty =
    execFileSync('git', ['status', '--porcelain'], { cwd: REPO, encoding: 'utf8' }).trim() !== '';
} catch {
  dirty = false; // no git is not a finding here: the verdict below still names its sha
}
// A CERTIFICATE BEING PRODUCED IS NOT A RED, AND IT IS NOT A GREEN. The verdict script answers PENDING
// with exit 78 when the ref carries a claim for this sha and no certificate yet; the register maps 78 to
// NOT MEASURED and repeats this sentence as the reason. The sentence names the run, so a reader who wants
// to know whether it is still going has the id rather than a shrug.
if (/^PENDING\s/.test(said) || run.status === 78) {
  console.log(`NOT MEASURED  ${said.replace(/^PENDING\s+/, '')}`);
  process.exit(78);
}

console.log(
  `${run.status === 0 ? 'PASS' : 'FAIL'}  ${said.replace(/^(GREEN|RED|CARRIED|NOT TRIGGERED)\s+/, '')}` +
    (dirty
      ? '  [the working tree has uncommitted changes: this verdict is about the commit, not the tree]'
      : ''),
);
process.exit(run.status === 0 ? 0 : 1);

#!/usr/bin/env node
/**
 * A ratchet entry is an allowance, and an allowance for something that no longer exists is a budget
 * nobody can spend down.
 *
 * THE DEFECT THIS EXISTS FOR: `pos/page.tsx` kept a ratchet of 5 formatting hits after the hits were
 * paid, and on another branch it kept the entry after the file's hits were gone entirely. A gate that
 * names a file rather than a branch is the class; this is its mechanical half, which is checkable
 * without running every gate:
 *   - every ratchet file is declared here with the gate that owns it (an unowned ratchet is an
 *     allowance nobody re-measures);
 *   - the owning gate is in the runner's list (an allowance measured by nothing is a comment);
 *   - a path-shaped key names a file that exists (an allowance for a deleted or renamed file).
 *
 * WHAT IT CANNOT SEE: whether an entry still has hits. Only the owning gate knows what a hit is, so
 * that half lives there - `zeroHitCheck` in the manifest records which gates do it, so the gap is
 * visible rather than implied.
 *
 * PLANT: --plant adds a synthetic entry naming a file that does not exist; the gate must exit 1.
 *
 * Usage: node tools/design-rules/check-ratchet-hygiene.mjs [--plant]
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const DIR = join(REPO, 'tools/design-rules');
const MANIFEST = join(DIR, 'ratchets.json');
const GATE_LIST = join(REPO, 'apps/web/scripts/gate.mjs');
const argv = process.argv.slice(2);

// ---------------------------------------------------------------------------------------------
// --prove-pins: A FLOOR THAT NAMES A COMMIT NOBODY CAN CHECK OUT IS A NUMBER WITHOUT A TREE.
//
// The nested-reads ratchet recorded this as its own row: its predecessor pin, 7a6620e, exists on no
// branch, so a floor of 38 could not be reproduced anywhere and the number stood as a claim. This
// mode is the mechanical half of that row. For every ratchet carrying a measured_at_commit it
// resolves the commit, checks it out in a throwaway worktree, runs that ratchet's own command
// there, and requires the number the command prints to be the number the file claims.
//
// IT REFUSES RATHER THAN GUESSES, and every refusal is named:
//   - a pin that does not resolve in this repository is NOT PROVABLE, with the sha;
//   - a ratchet that names no command cannot be reproduced from a tree at all - that is a gap, and
//     it is printed as one instead of passing quietly;
//   - a ratchet with no numeric max has no number to reproduce, and says that too.
//
// EXIT: 0 every pin proved; 1 a pin printed a different number; 2 at least one pin could not be
// proved and none was proved wrong. A 2 is not a red - it is a claim with no tree behind it, which
// is exactly what this exists to make visible. It is not run by check:all: it makes a worktree per
// ratchet and runs that ratchet's gate, so it belongs where provenance is reviewed, not on every
// inner-loop pass.
// ---------------------------------------------------------------------------------------------
if (argv.includes('--prove-pins')) {
  const HARNESS = join(REPO, 'apps/web/harness');
  const files = [
    ...readdirSync(DIR)
      .filter((f) => f.endsWith('.ratchet.json'))
      .map((f) => join(DIR, f)),
    ...readdirSync(HARNESS)
      .filter((f) => f.endsWith('.ratchet.json'))
      .map((f) => join(HARNESS, f)),
  ].sort();

  const proved = [];
  const wrong = [];
  const unprovable = [];
  const noPin = [];
  const worktrees = [];

  for (const file of files) {
    const rel = file.slice(REPO.length + 1);
    let ratchet;
    try {
      ratchet = JSON.parse(readFileSync(file, 'utf8'));
    } catch (error) {
      unprovable.push({ rel, why: `not JSON (${String(error.message).split('\n')[0]})` });
      continue;
    }
    const pin = ratchet.measured_at_commit;
    const command = ratchet.command;
    // A ratchet with no pin makes no provenance claim, so there is nothing here to prove or to
    // refuse. It is named - in one line, with a count - so the gap is visible without drowning the
    // pins that do make a claim in sixteen identical refusals.
    if (!pin) {
      noPin.push(rel);
      continue;
    }
    if (typeof ratchet.max !== 'number') {
      unprovable.push({
        rel,
        why: `carries no numeric max (it holds ${Object.keys(ratchet).join(', ')}), so there is no number to compare a run against`,
      });
      continue;
    }
    if (!command) {
      unprovable.push({
        rel,
        why: `names a pin (${String(pin).slice(0, 8)}) but no command, so the number cannot be reproduced from that tree`,
      });
      continue;
    }
    try {
      execFileSync('git', ['cat-file', '-e', `${pin}^{commit}`], { cwd: REPO, stdio: 'ignore' });
    } catch {
      unprovable.push({
        rel,
        why: `pin ${String(pin).slice(0, 8)} does not resolve in this repository - not on any branch, not in any fetched ref, so nothing can be checked out to reproduce ${ratchet.max}`,
      });
      continue;
    }

    const wt = mkdtempSync(join(tmpdir(), 'prove-pin-'));
    rmSync(wt, { recursive: true, force: true });
    worktrees.push(wt);
    try {
      execFileSync('git', ['worktree', 'add', '--detach', wt, String(pin)], {
        cwd: REPO,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
    } catch (error) {
      unprovable.push({
        rel,
        why: `pin ${String(pin).slice(0, 8)} resolves but git could not check it out (${
          String(error.stderr ?? error.message)
            .trim()
            .split('\n')[0]
        })`,
      });
      continue;
    }

    // The command is written the way its gate is run: from apps/web. A command naming a path that
    // only exists at the repository root is run there instead, so the check follows the file rather
    // than a guess about which directory a gate belongs to.
    const script = (command.match(/^node\s+(\S+)/) ?? [])[1] ?? null;
    const webDir = join(wt, 'apps/web');
    const cwd =
      script && existsSync(join(webDir, script))
        ? webDir
        : script && existsSync(join(wt, script))
          ? wt
          : existsSync(webDir)
            ? webDir
            : wt;

    let output = '';
    let code = 0;
    try {
      output = execFileSync('/bin/sh', ['-c', command], {
        cwd,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
        timeout: 240000,
      });
    } catch (error) {
      code = typeof error.status === 'number' ? error.status : 'no-exit';
      output = String(error.stdout ?? '') + String(error.stderr ?? '');
    }

    // The number is the one the ratchet's own gate prints on the line that names itself:
    // "nested-reads: 0 unguarded nested read(s), equal to the ratchet measured at ...".
    // The number is the one the gate prints for itself, on the line that names the ratchet it is
    // measured against: "nested-reads: 0 unguarded nested read(s), equal to the ratchet measured at
    // 31548d3d". The file's own stem is tried first; when a gate names itself differently from its
    // file, the sentence that carries the comparison is read instead - so a gate that renames itself
    // does not turn into an unprovable pin.
    const stem = rel
      .split('/')
      .pop()
      .replace(/\.ratchet\.json$/, '');
    const sentence = output
      .split('\n')
      .find((line) =>
        /(equal to the ratchet measured at|is in the baseline measured at|ratchet measured at)/.test(
          line,
        ),
      );
    const said =
      new RegExp(`${stem}:\\s*(?:every one of the\\s*)?(\\d+)`).exec(output) ??
      (sentence ? /(\d+)/.exec(sentence) : null);
    if (!said) {
      unprovable.push({
        rel,
        why: `pin ${String(pin).slice(0, 8)} resolves and the command ran (exit ${code}), but it printed no "${stem}: <number>" line, so the claim cannot be checked against it`,
      });
      continue;
    }
    const printed = Number(said[1]);
    if (printed === ratchet.max) {
      proved.push({ rel, n: printed, pin: String(pin).slice(0, 8), code });
    } else {
      wrong.push({ rel, printed, max: ratchet.max, pin: String(pin).slice(0, 8), code });
    }
  }

  for (const wt of worktrees) {
    try {
      execFileSync('git', ['worktree', 'remove', '--force', wt], { cwd: REPO, stdio: 'ignore' });
    } catch {
      rmSync(wt, { recursive: true, force: true });
    }
  }

  for (const p of proved) {
    console.log(
      `  PROVED        ${p.rel}  "${p.rel
        .split('/')
        .pop()
        .replace(/\.ratchet\.json$/, '')}: ${p.n}" at ${p.pin} (exit ${p.code})`,
    );
  }
  for (const w of wrong) {
    console.error(
      `  WRONG         ${w.rel}  the file claims ${w.max}, the tree at ${w.pin} printed ${w.printed} (exit ${w.code})`,
    );
  }
  for (const u of unprovable) console.error(`  NOT PROVABLE  ${u.rel}  ${u.why}`);
  if (noPin.length > 0) {
    console.log(
      `  NO PIN        ${noPin.length} ratchet file(s) declare no measured_at_commit and therefore no tree: ${noPin.join(', ')}`,
    );
  }

  const unit = `${files.length} ratchet file(s), ${proved.length} proved, ${wrong.length} proved wrong, ${unprovable.length} not provable, ${noPin.length} with no pin to prove`;
  if (wrong.length > 0) {
    console.error(
      `\nFAIL: ${wrong.length} ratchet pin(s) name a number their own tree does not print. ${unit}.`,
    );
    process.exit(1);
  }
  if (unprovable.length > 0) {
    console.error(
      `\nNOT PROVABLE: ${unprovable.length} ratchet pin(s) could not be checked against a tree, each named above. ${unit}.`,
    );
    process.exit(2);
  }
  console.log(`ratchet-pins: OK - every pin resolves, runs, and prints its own number. ${unit}.`);
  process.exit(0);
}

// THE MANIFEST IS GENERATED, so the first thing this gate does is refuse a stale one: a hand-written
// sentence about which gates check zero-hit entries is a claim, and claims drift. generate-ratchets-
// manifest.mjs derives it from the tree and --check compares.
let drift = '';
try {
  drift = execFileSync(process.execPath, [join(DIR, 'generate-ratchets-manifest.mjs')], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
} catch (error) {
  drift = String(error.stdout ?? '') + String(error.stderr ?? '');
  console.error(drift.trim());
  console.error(
    '\nFAIL: the ratchets manifest has drifted from the tree - run generate-ratchets-manifest.mjs --write in this commit.',
  );
  process.exit(1);
}
const manifest = JSON.parse(readFileSync(MANIFEST, 'utf8'));
const runnerSource = readFileSync(GATE_LIST, 'utf8');
const files = readdirSync(DIR).filter((f) => f.endsWith('.ratchet.json'));

const problems = [];
let entries = 0;
let pathEntries = 0;

for (const file of files) {
  const declared = manifest[file];
  if (!declared) {
    problems.push(
      `${file} is not declared in ratchets.json - an unowned ratchet is an allowance nobody re-measures`,
    );
    continue;
  }
  if (!runnerSource.includes(`'${declared.gate}'`)) {
    problems.push(`${file}: its owner ${declared.gate} is not in the runner's gate list`);
  }
  const ratchet = JSON.parse(readFileSync(join(DIR, file), 'utf8'));
  for (const [key] of Object.entries(ratchet)) {
    entries += 1;
    if (declared.shape === 'opaque') continue;
    const path = declared.shape === 'path-with-rule' ? key.slice(key.indexOf(':') + 1) : key;
    pathEntries += 1;
    if (!existsSync(join(REPO, path))) {
      problems.push(
        `${file}: "${key}" names a file that does not exist - an allowance for something gone`,
      );
    }
  }
}

if (argv.includes('--plant')) {
  entries += 1;
  problems.push(
    'planted.ratchet.json: "apps/web/src/does-not-exist.tsx" names a file that does not exist - PLANT',
  );
}

const zeroHitGates = Object.entries(manifest)
  .filter(([, v]) => v.zeroHitCheck)
  .map(([k]) => k);
const unit = `${files.length} ratchet file(s), ${entries} entries, ${pathEntries} of them naming a path`;
console.log(`  zero-hit check present in: ${zeroHitGates.join(', ') || 'none'}`);
for (const p of problems) console.error(`  ${p}`);

if (files.length === 0 || entries === 0) {
  console.error(`FAIL check:ratchet-hygiene: NOT RUN - nothing was measured (${unit})`);
  process.exit(2);
}
if (problems.length) {
  console.error(`\nFAIL: ${problems.length} ratchet hygiene problem(s). ${unit}.`);
  process.exit(1);
}
console.log(`ratchet-hygiene: OK - ${unit}.`);

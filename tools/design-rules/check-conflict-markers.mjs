// A tracked file containing a merge-conflict marker does not parse, and everything measured on that tree is a
// measurement of something else.
//
// THE FOURTEENTH INSTRUMENT, and the one that would have shipped a broken bundle. A merge left markers in
// .gitignore and three harness scripts. Every gate stayed green and every one of them was telling the truth:
// tsc does not read harness scripts, check:i18n reads i18n.ts, containment asks whether a commit is an
// ancestor, and `next build` never imports those four files - so the app compiled and the tree was broken in
// exactly the places nothing loaded. The certifier found it in 0.04 seconds: render.mjs exits 1 on
// "Unexpected token '<<'", and render.mjs is the bundler every capture goes through.
//
// WHY IT RUNS FIRST: a defect that makes every other measurement meaningless must be measured before them.
// Four seconds against a hundred-second render and a wrong verdict.
//
// Usage: node tools/design-rules/check-conflict-markers.mjs [--plant]
import { execFileSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const plant = process.argv.includes('--plant');

const git = (args) => {
  try {
    return {
      ok: true,
      out: execFileSync('git', args, {
        cwd: REPO_ROOT,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
      }),
    };
  } catch (error) {
    return { ok: false, out: `${String(error.stdout ?? '')}${String(error.stderr ?? '')}` };
  }
};

// Tracked files only: an untracked scratch file is not shipped, and a marker in the working tree that is not
// staged is caught by the same command once it is added.
const listed = git(['grep', '-lE', '^(<<<<<<< |>>>>>>> |=======$)', '--', '.']);
const files = listed.ok ? listed.out.split('\n').filter(Boolean) : [];

// THE PLANT: a fabricated file list must be reported, or this gate cannot fail and its green means nothing.
const reported = plant ? [...files, 'PLANTED/file.mjs'] : files;

if (reported.length > 0) {
  for (const file of reported) {
    console.error(
      `FAIL check-conflict-markers: ${file} contains a merge-conflict marker - the file does not parse, and every measurement on this tree is suspect`,
    );
  }
  process.exit(1);
}
// THE POPULATION: git grep -lE lists what matched and never says what it looked at, so the count of tracked
// files comes from git ls-files. A green that cannot say how many files it searched covers a set nobody can
// name - the population rule in scripts/gate.mjs now refuses that, and this gate answers it rather than
// being exempted from it.
const tracked = git(['ls-files']);
const scanned = tracked.ok ? tracked.out.split('\n').filter(Boolean).length : 0;
if (scanned === 0) {
  console.error(
    'FAIL check-conflict-markers: git ls-files returned 0 tracked files, so this gate searched nothing and its green would cover nothing',
  );
  process.exit(1);
}
console.log(
  `check-conflict-markers: ${scanned} tracked file(s) searched for a merge-conflict marker, none found`,
);

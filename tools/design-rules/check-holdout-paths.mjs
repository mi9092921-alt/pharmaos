#!/usr/bin/env node
/**
 * THE HOLDOUT IS NOT HELD OUT IF THE BUILDER CAN READ IT.
 *
 * The design-hillclimb cases that judge every PharmaOS screen lived in this tree, at
 * `skills/design-hillclimb/evals`, until 30 December 2026. An agent that changes a screen could open
 * the test it was about to be judged by, so a 9/10 measured against them was evidence that it read
 * the answer. They moved to a private repository of their own; the judging agent reads that, the
 * building agent gets a score and findings, and this gate is the third leg: if any holdout path
 * appears in this tree again, the separation is gone and this must say so on the same commit.
 *
 * IT FAILS ON THE PATH, NOT ON THE CONTENT. A content check would need a hash or a phrase from the
 * case to live in this public tree, which is the leak it is supposed to catch, and it would pass a
 * case that had been reworded. So the rules are path rules, read from
 * tools/design-rules/holdout-paths.json: a directory that must never exist, and the burned case
 * names, which may not appear as a path segment anywhere. A file copied into the namespace under a
 * new name is caught by the prefix rule, and a burned case filed under another directory is caught
 * by the segment rule - which is what "a renamed copy still trips it" means here.
 *
 * WHAT IT CANNOT SEE, stated because a gate that overstates itself is the defect this programme
 * keeps finding: a case copied to a path that is neither in the namespace nor named after a burned
 * case - `docs/notes/pricing-review.md` holding a fixture verbatim - is invisible to it. That is
 * what the separate repository and the different judging agent are for; this gate covers the path,
 * and says so.
 *
 * Usage: node tools/design-rules/check-holdout-paths.mjs [--root <dir>] [--manifest <path>]
 *        node tools/design-rules/check-holdout-paths.mjs --self-test
 *        node tools/design-rules/check-holdout-paths.mjs --plant
 * Exit:  0 clean, 1 a holdout path is in the tree, 2 nothing measured, 78 cannot read the tree.
 */
import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const argOf = (flag, fallback) => {
  const i = process.argv.indexOf(flag);
  return i === -1 ? fallback : resolve(process.argv[i + 1]);
};
const ROOT = argOf('--root', resolve(HERE, '..', '..'));
const MANIFEST = argOf('--manifest', join(HERE, 'holdout-paths.json'));

const bare = (s) => s.replace(/\.(md|txt|json|ya?ml|sh|mjs|js|ts|tsx|html|css|png|jpg|svg)$/i, '');

/** Every path the tree carries, as the tree carries it. */
function treePaths(root) {
  const r = spawnSync('git', ['-C', root, 'ls-files', '-z'], {
    encoding: 'utf8',
    maxBuffer: 64 << 20,
  });
  if (r.status !== 0) return { error: (r.stderr || 'git ls-files failed').trim() };
  return { paths: r.stdout.split('\0').filter(Boolean) };
}

function loadRules() {
  if (!existsSync(MANIFEST)) return { error: `no manifest at ${MANIFEST}` };
  let m;
  try {
    m = JSON.parse(readFileSync(MANIFEST, 'utf8'));
  } catch (e) {
    return { error: `${MANIFEST} does not parse: ${e.message}` };
  }
  const prefixes = (m.forbidden_prefixes ?? []).map((p) => p.toLowerCase());
  const segments = (m.forbidden_segments ?? []).map((s) => s.toLowerCase());
  if (prefixes.length + segments.length === 0) return { error: `${MANIFEST} carries no rule` };
  return { prefixes, segments };
}

function violations(paths, rules) {
  const out = [];
  for (const p of paths) {
    const lower = p.toLowerCase();
    const hit = rules.prefixes.find((pre) => lower.startsWith(pre));
    if (hit) {
      out.push({ path: p, why: `under the holdout namespace ${hit}` });
      continue;
    }
    const parts = lower.split('/').map(bare);
    const seg = parts.find((s) => rules.segments.includes(s));
    if (seg) out.push({ path: p, why: `names the burned case ${seg}` });
  }
  return out;
}

function check(root) {
  const rules = loadRules();
  if (rules.error) return { code: 78, say: `holdout paths: NOT RUN - ${rules.error}` };
  const tree = treePaths(root);
  if (tree.error)
    return { code: 78, say: `holdout paths: NOT RUN - cannot read the tree: ${tree.error}` };
  const paths = tree.paths;
  if (paths.length === 0)
    return { code: 2, say: 'holdout paths: NOTHING MEASURED - the tree lists no path' };
  const bad = violations(paths, rules);
  const ruleCount = rules.prefixes.length + rules.segments.length;
  if (bad.length) {
    // A list of 168 paths buries the first one. The count is the finding; twenty names are the map.
    const shown = bad.slice(0, 20).map((b) => `  - ${b.path}  (${b.why})`);
    if (bad.length > shown.length) shown.push(`  ... and ${bad.length - shown.length} more`);
    return {
      code: 1,
      say:
        `FAIL holdout paths: ${bad.length} holdout path(s) in a tree of ${paths.length}, against ${ruleCount} rule(s)\n` +
        shown.join('\n'),
    };
  }
  return {
    code: 0,
    say: `holdout paths: OK - ${paths.length} path(s) read, ${ruleCount} forbidden rule(s), 0 violations`,
  };
}

// ---------------------------------------------------------------------------------------------
// --self-test: five trees, and the fifth is the one that proves it reads paths rather than words.
// ---------------------------------------------------------------------------------------------
function selfTest() {
  const base = join(process.env.TMPDIR ?? '/tmp', `holdout-selftest-${process.pid}`);
  const arms = [
    ['a clean tree', ['apps/web/src/app/page.tsx', 'docs/design-contract.md'], 0],
    ['a case at its old path', ['skills/design-hillclimb/evals/some-case/prompt.md'], 1],
    [
      'a renamed copy inside the namespace',
      ['skills/design-hillclimb/evals/some-case/prompt-copy.md'],
      1,
    ],
    ['a burned case filed elsewhere', ['docs/reverts-losing-round/notes.md'], 1],
    ['a clean path whose content mentions a case', ['docs/design-contract.md'], 0],
  ];
  let failed = 0;
  try {
    for (const [label, files, want] of arms) {
      const dir = join(base, label.replace(/\W+/g, '-'));
      mkdirSync(join(dir, 'tools/design-rules'), { recursive: true });
      writeFileSync(join(dir, 'tools/design-rules/holdout-paths.json'), readFileSync(MANIFEST));
      for (const f of files) {
        const p = join(dir, f);
        mkdirSync(dirname(p), { recursive: true });
        writeFileSync(
          p,
          label.includes('mentions')
            ? 'this note mentions reverts-losing-round and asks-before-judging\n'
            : 'x\n',
        );
      }
      spawnSync('git', ['init', '-q', dir]);
      spawnSync('git', ['-C', dir, 'add', '-A']);
      const got = check(dir);
      const ok = got.code === want;
      if (!ok) failed += 1;
      console.log(`  ${ok ? 'ok  ' : 'FAIL'} ${label}: exit ${got.code}, wanted ${want}`);
    }
  } finally {
    rmSync(base, { recursive: true, force: true });
  }
  console.log(`holdout paths self-test: ${arms.length} tree(s), ${failed} failed`);
  return failed === 0 ? 0 : 1;
}

// ---------------------------------------------------------------------------------------------
// --plant: both directions, in this tree, and the tree is put back.
// ---------------------------------------------------------------------------------------------
function plant() {
  // The index is copied, not touched: a proof that leaves the real index dirty is a proof the next
  // gate inherits. GIT_INDEX_FILE points the check at a throwaway copy for the length of the run.
  const gitDir = spawnSync('git', ['-C', ROOT, 'rev-parse', '--absolute-git-dir'], {
    encoding: 'utf8',
  });
  if (gitDir.status !== 0) {
    console.error('holdout paths plant: no git index to copy - NOT RUN');
    return 78;
  }
  const realIndex = join(gitDir.stdout.trim(), 'index');
  const tmpIndex = join(tmpdir(), `holdout-plant-${process.pid}.index`);
  copyFileSync(realIndex, tmpIndex);
  const planted = join(ROOT, 'skills/design-hillclimb/evals/__plant__/prompt.md');
  const namespace = join(ROOT, 'skills/design-hillclimb/evals');
  try {
    process.env.GIT_INDEX_FILE = tmpIndex;
    mkdirSync(dirname(planted), { recursive: true });
    writeFileSync(planted, 'a planted holdout path\n');
    spawnSync('git', [
      '-C',
      ROOT,
      'add',
      '--intent-to-add',
      'skills/design-hillclimb/evals/__plant__/prompt.md',
    ]);
    const red = check(ROOT);
    // Both halves of the undo: the file from the disk and the entry from the copied index. Removing
    // only the file leaves an intent-to-add entry that still lists the path, which is the first
    // version of this plant and it failed its own second arm.
    spawnSync('git', [
      '-C',
      ROOT,
      'reset',
      '-q',
      '--',
      'skills/design-hillclimb/evals/__plant__/prompt.md',
    ]);
    rmSync(namespace, { recursive: true, force: true });
    const green = check(ROOT);
    const ok = red.code === 1 && green.code === 0;
    console.log(`  planted ${red.code === 1 ? 'RED  ' : 'GREEN'} (exit ${red.code}, wanted 1)`);
    console.log(`  removed ${green.code === 0 ? 'GREEN' : 'RED  '} (exit ${green.code}, wanted 0)`);
    if (!ok) {
      console.error('holdout paths plant: one direction did not behave');
      console.error(red.say);
      console.error(green.say);
    }
    console.log(`holdout paths plant: 2 arm(s), ${ok ? 0 : 1} failed`);
    return ok ? 0 : 1;
  } finally {
    delete process.env.GIT_INDEX_FILE;
    rmSync(namespace, { recursive: true, force: true });
    rmSync(tmpIndex, { force: true });
  }
}

const code = process.argv.includes('--self-test')
  ? selfTest()
  : process.argv.includes('--plant')
    ? plant()
    : null;
if (code === null) {
  const got = check(ROOT);
  (got.code === 0 ? console.log : console.error)(got.say);
  process.exit(got.code);
}
process.exit(code);

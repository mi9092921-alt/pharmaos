#!/usr/bin/env node
/**
 * DOES THIS TREE BUILD.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: lane/roles at e4d23fc7 does not build. `next build` fails on
 * harness/entry.tsx(1377,29) and (1379,30), TS2345 - `string | undefined` not assignable to `string`, the
 * NAMES[i - 1] index under noUncheckedIndexedAccess. That branch shot 26 frames, was scored by four
 * independent seats at 6/8/7/7, and sat in the release queue as the next merge.
 *
 * Nothing stopped it because every check in this programme is either a test or a harness, and neither of them
 * compiles the app. A suite passing on a tree that `next build` refuses is a green about code that cannot ship.
 *
 * WHY IT RUNS ON THE TREE AS IT IS, NOT ON A CLEANED COPY: the one agent who needed a build moved a file aside
 * to get one. That produced an honest `-dirty` build id and left the branch unverified, and a gate that built a
 * cleaned tree would have passed this branch. So this compiles the working tree, dirty or not, and says which.
 *
 * THREE OUTCOMES, kept apart because they are different facts:
 *   NOT RUN   next is not installed here, so the tree is unverified - not broken, and not built.
 *   FAIL      the build ran and refused the tree. The file, the line, the column and the TS code are printed.
 *   PASS      the build produced a BUILD_ID. The route count and the seconds are printed with it.
 * PROVED TO FIRE, in two parts. `--self-test` feeds the parser a passing build and a failing one and requires both
 * outcomes to be distinguished (prints "self-test PASS  both outcomes distinguished"). The FAIL arm is not synthetic:
 * lane/roles at e4d23fc7 was refused by `next build` with TS2345 at harness/entry.tsx(1377,29) and (1379,30) after
 * 26 frames were shot and four seats scored it. What has NOT been done is a planted type error on this tree to watch
 * the FAIL arm print - the self-test covers the parsing, the historical run covers the outcome, and neither is the
 * same as a live plant. Recorded here rather than claimed.
 *
 *
 * THE OTHER ARM: the PASS arm has been observed (a BUILD_ID and a route count printed), the NOT RUN arm by the
 * absence of next, and the FAIL arm only on another tree. Two of three are measured here; the third is recorded
 * from e4d23fc7 and not claimed as measured on this one.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const report = (s) => {
  console.log(s);
  console.error(s);
};

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = resolve(HERE, '../../apps/web');
const next = resolve(WEB, 'node_modules/.bin/next');
if (!existsSync(next)) {
  report(
    `NOT RUN check:build: no next at ${next}, so this tree was not compiled. That is not a pass and it is not a failing build.`,
  );
  process.exit(1);
}

const started = Date.now();
const run = spawnSync(next, ['build'], {
  cwd: WEB,
  encoding: 'utf8',
  stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, CI: '1', NEXT_TELEMETRY_DISABLED: '1' },
  timeout: 600000,
});
const seconds = Math.round((Date.now() - started) / 100) / 10;
// The control character is the point: this strips the ANSI colour escapes a child process
// writes, so the tail the message prints is the sentence and not its formatting.
// eslint-disable-next-line no-control-regex
const plain = `${run.stdout ?? ''}${run.stderr ?? ''}`.replace(/\u001b\[[0-9;]*m/g, '');
const tail = plain.trim().split('\n').slice(-3).join(' | ');

/** Classify a failed build: did the compiler run, or did the build never start? */
export function classify(plain) {
  const errors = [
    ...plain.matchAll(/(\S+\.(?:tsx?|mjs|css))\((\d+),(\d+)\):\s*(?:error\s+)?(TS\d+)?:?\s*(.+)/g),
  ].map((m) => `${m[1]}:${m[2]}:${m[3]}  ${m[4] ?? ''} ${m[5].trim()}`.replace(/\s+/g, ' '));
  const unique = [...new Set(errors)].slice(0, 25);
  return { errors: unique, compiled: unique.length > 0 };
}

if (process.argv.includes('--self-test')) {
  // Both directions, against REAL output rather than invented strings.
  const queueCase = `   ▲ Next.js 15.5.7\n Could not find the Next.js package (next/package.json)\n Resolved from: /tmp/gd/apps/web/src/app\n Filesystem root used for resolution: /tmp/gd`;
  const typeCase = `   Running TypeScript ...\n src/lib/__plant-type-error.ts(1,14): error TS2322: Type 'undefined' is not assignable to type 'string'.\n Failed to type check.`;
  const a = classify(queueCase);
  const b = classify(typeCase);
  const ok = a.compiled === false && b.compiled === true && b.errors.length === 1;
  console.log(
    `  ${a.compiled === false ? 'ok  ' : 'FAIL'} a build that never started names no position -> NOT RUN`,
  );
  console.log(
    `  ${b.compiled === true ? 'ok  ' : 'FAIL'} a type error names file:line:col -> FAIL (${b.errors[0]})`,
  );
  console.log(ok ? 'self-test PASS  both outcomes distinguished' : 'self-test FAIL');
  process.exit(ok ? 0 : 1);
}

if (run.status !== 0) {
  const { errors: unique, compiled } = classify(plain);
  const first =
    plain
      .trim()
      .split('\n')
      .find((l) => l.trim()) ?? '(the build printed nothing)';
  // A BUILD THAT COULD NOT START IS NOT A BUILD THAT FAILED. The release queue's box has node_modules as a
  // symlink into another tree; turbopack resolves the real path, cannot find next from the workspace root, and
  // exits in 0.6 seconds without compiling a line - which was reported as FAIL, and a queue reading FAIL rejects
  // a branch for a symlink. The discriminator is the one this file already printed: a real failure names a file,
  // a line and a TS code, and a build that never started names none. A TypeScript error always has a position, so
  // "no position" is strong evidence the compiler did not run - and if a real failure ever names none, that is
  // the finding that reshapes this rule rather than a reason to soften it.
  if (!compiled) {
    report(
      `NOT RUN check:build: the build could not start, so this tree was not compiled. It exited ${run.status ?? 'with no code'} after ${seconds}s and named no file position. The build's own first line: ${first}`,
    );
    report(
      '  This is not a pass and it is not a compilation failure - it is a machine that could not compile this tree.',
    );
    process.exit(1);
  }
  report(
    `FAIL check:build: the build failed at ${unique.length} named position(s) after ${seconds}s. Last lines: ${tail}`,
  );
  report(
    `  the failing line(s), from the build's own output (${unique.length} shown, at most 25):`,
  );
  for (const e of unique) report(`    ${e}`);
  process.exit(1);
}

const buildIdPath = resolve(WEB, '.next/BUILD_ID');
if (!existsSync(buildIdPath)) {
  report(
    `FAIL check:build: next build exited 0 but wrote no .next/BUILD_ID, so this gate cannot say a build exists.`,
  );
  process.exit(1);
}
const buildId = readFileSync(buildIdPath, 'utf8').trim();
const routes = (plain.match(/^\s*[├└┌│]?\s*[○●ƒλ]?\s*\//gm) ?? []).length;
report(
  `check:build: built in ${seconds}s, BUILD_ID ${buildId.slice(0, 12)}, ${routes} route line(s) in the output`,
);

#!/usr/bin/env node
/**
 * EVERY HARNESS MODULE MUST PARSE.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: `apps/web/harness/states.mjs` did not parse, and had
 * not parsed since the merge that resolved it by hand. `render.mjs` imports it, so from that merge
 * onward no frame could be produced from the certified tip - and four gates ran green over the same
 * tree, because not one of them loads the file that makes every frame possible. The verification
 * asked whether the product compiled and never whether the instrument could start.
 *
 * TWO ASSERTIONS, because the second is why the first is not enough on its own:
 *   parse      `node --check` on every module in the three directories a harness module lives in
 *   non-empty  a zero-byte file parses. A check that reads a file it failed to read reports a clean
 *              tree, which is how an empty file has now certified nothing five times in one evening.
 *              Every file's byte count is printed, and a zero-byte one is a FAIL.
 *
 * THREE OUTCOMES, as everywhere else: NOT RUN (no modules found), FAIL (a module does not parse or is
 * empty), PASS (every module parses and has bytes). The exit code comes from the printed verdict.
 */
import { readdirSync, statSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = resolve(HERE, '..');
const ROOT = resolve(APP, '../..');
const DIRS = ['apps/web/harness', 'apps/web/scripts', 'tools/design-rules'];

const files = [];
for (const dir of DIRS) {
  let names = [];
  try {
    names = readdirSync(join(ROOT, dir)).filter((n) => n.endsWith('.mjs'));
  } catch {
    console.log(`  ${dir}: not present`);
    continue;
  }
  for (const n of names.sort()) files.push(join(ROOT, dir, n));
}

let failures = 0;
let bytes = 0;
for (const file of files) {
  const rel = relative(ROOT, file);
  const size = statSync(file).size;
  bytes += size;
  if (size === 0) {
    failures++;
    console.log(`  FAIL  ${rel} (0 bytes) - an empty file parses, so it certifies nothing`);
    continue;
  }
  const r = spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' });
  if (r.status !== 0) {
    failures++;
    const line = (r.stderr || '').split('\n').find((l) => l.includes('Error')) || 'did not parse';
    console.log(`  FAIL  ${rel} (${size} bytes) - ${line.trim()}`);
    const where = (r.stderr || '').split('\n')[0];
    if (where) console.log(`        ${where}`);
    continue;
  }
  console.log(`  PASS  ${rel} (${size} bytes)`);
}

const verdict = files.length === 0 ? 'NOT RUN' : failures === 0 ? 'PASS' : 'FAIL';
console.log(
  verdict === 'PASS'
    ? `PASS  ${files.length} harness module(s) parse and every one has bytes (${bytes} bytes total)`
    : verdict === 'NOT RUN'
      ? `NOT RUN  no .mjs module found in ${DIRS.join(', ')}`
      : `FAIL  ${failures} of ${files.length} harness module(s) do not parse (${bytes} bytes total)`,
);
process.exit(verdict === 'PASS' ? 0 : 1);

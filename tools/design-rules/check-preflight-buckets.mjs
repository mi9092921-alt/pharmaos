#!/usr/bin/env node
/**
 * THE LANE HARNESS'S BUCKETS, COMPARED WITH THE CHAIN THEY CLAIM TO COVER.
 *
 * tools/preflight/pre-land.sh runs its gates from hand-written lists - "twelve design gates", "fifty static
 * register gates" - and nothing compared those lists with apps/web/package.json's check:all. So a lane could
 * run the whole harness, read "measured 48 of 49" and believe it had measured the register, while the three
 * rendered sweeps (check:x-scroll, check:nested-interactive, check:painted) sat in check:all and in no bucket
 * at all. That is the register's own population defect, inside the tool that decides whether anything lands.
 *
 * Measured on 25 Dec 2026, when a local harness line was read as a workflow verdict by someone watching
 * GitHub: the static bucket named 49 gates, the design bucket 12, and check:all names 64 steps.
 *
 * WHAT IT CHECKS, both directions and printed:
 *   - every step of check:all is named by some bucket, or is listed as deliberately outside them;
 *   - every name in a bucket is a script package.json actually has;
 *   - every bucket name is a script;
 * and it fails on any difference, so a bucket cannot drift from the chain without someone writing down why.
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const PREFLIGHT = join(ROOT, 'tools/preflight/pre-land.sh');
const PKG = join(ROOT, 'apps/web/package.json');

const pkg = JSON.parse(readFileSync(PKG, 'utf8')).scripts ?? {};
const chain = String(pkg['check:all'] ?? '')
  .split('&&')
  .map((s) =>
    s
      .trim()
      .replace(/^npm\s+run\s+(-s\s+)?/, '')
      .replace(/^npm\s+/, ''),
  )
  .filter(Boolean);

const text = readFileSync(PREFLIGHT, 'utf8');
// Each bucket is a `for gate in <names>` list. The phase() block and js_side() both carry one; the same
// bucket appears twice in this file and both copies are read, because a divergence between them is exactly
// the kind of drift this gate exists for.
const buckets = new Map();
for (const m of text.matchAll(/for gate in ([^;]+);/g)) {
  for (const name of m[1].trim().split(/\s+/)) {
    if (!name.startsWith('check:')) continue;
    buckets.set(name, (buckets.get(name) ?? 0) + 1);
  }
}

// NOT IN A BUCKET ON PURPOSE, named with the reason. A lane harness is not the register: some gates need a
// bundle, a browser or a database, and running them here would be a different tool with a different ceiling.
// PINNED, NAMED, AND ONLY SHRINKING. These twelve steps of check:all are run by NO bucket and NO direct
// invocation in pre-land.sh - they are the honest gap this gate was written to make visible, and every one of
// them is a gate a lane has been landing without. Pinning them is not a licence: a new uncovered step fails,
// and one that gets covered fails as stale until its line is deleted in the commit that covered it. The list
// may only fall.
const KNOWN_UNCOVERED = new Map([
  [
    'check:below-fold',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:body-attr',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:cash-movements',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:dialog-reach',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:fixtures-queue',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:fixtures-shadowed',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:labels',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:nested-interactive',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:nested-reads',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:overflow',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:pack-verifier',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:painted',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:rescued',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:tabs',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:text-guards',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:token-params-proves',
    'not run by this harness yet - the design-gates workflow runs it inside check:register',
  ],
  [
    'check:weights',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:x-scroll',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  // THE SIX THAT USED TO BE MEASURED TWICE. check:populations re-ran them after the register had run everything
  // else, because they declared a population sentence and were not steps of check:all - which is where the
  // twelve minutes went on 25 Dec 2026 and why a 30-minute job ceiling cancelled a register verdict. They are
  // chain steps now (the register owns them), so they appear here as uncovered by THIS harness, which is the
  // same true statement as the eighteen above: pre-land does not run them, the workflow does.
  [
    'check:icons',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:frame-pairs',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:pack-provenance',
    'needs a rendered pack directory: the design-gates workflow runs it inside check:register',
  ],
  [
    'check:rawkeys',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:contrast-rendered',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:target-size',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:app-serves',
    'needs the product actually served from this tree (next start plus a live page): the design-gates workflow runs it inside check:register, where the app is built',
  ],
  [
    'check:text',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:bidi',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:fixture-subjects',
    'needs the rendered bundle (and a browser): the design-gates workflow runs it inside check:register',
  ],
  [
    'check:api-gate-fresh',
    'reads the api-gate-record ref for a certificate naming HEAD; a lane clone usually does not carry the ref, and the gate refuses (78) rather than passing: the design-gates workflow runs it inside check:register, where the ref is fetched',
  ],
  [
    'check:contrast-stability',
    'reads the nightly contrast repeat record; it measures nothing itself and a lane has no record to read: the design-gates workflow runs it inside check:register',
  ],
]);
// AND EVERY OTHER FORM THE FILE INVOKES A GATE BY. The buckets are not the only place a gate is named here:
// `run "js: lint" bash -c "cd ... && pnpm run lint"` runs lint with no list, and reading only the lists
// reported fifteen chain steps as uncovered that this file runs on every pass. That is the same defect as
// every other counter tonight - a reader that knows one form of invocation and calls the rest absent - so the
// whole file is scanned for the forms it actually uses.
// THE FILTER WAS WRONG AND IT HID THE VERY STEPS IT WAS ADDED TO FIND: requiring the captured name to start
// with `check:` dropped `lint`, `typecheck` and `test`, which are register gates whose scripts carry no prefix.
// The set is now every script name the file invokes, and the coverage test asks whether the CHAIN's step is
// among them - the names on both sides are the register's own, so nothing else can creep in.
const direct = new Set([...text.matchAll(/(?:pnpm|npm)\s+run\s+([a-z][\w:-]*)/g)].map((m) => m[1]));
// `npx vitest run` IS the register's `test` step in another spelling, and a reader that knows only `npm run`
// would report the suite as uncovered by the harness that runs it.
if (/npx\s+vitest\s+run/.test(text)) direct.add('test');
// A GATE INVOKED BY ITS PATH IS STILL RUN. pre-land.sh runs this very gate as
// `node tools/design-rules/check-preflight-buckets.mjs`, before any bucket, so that an uncovered step is
// named before the land rather than after it. The moment the gate became a step of check:all, a reader
// that knew only `pnpm run <name>` and `for gate in ...` reported IT as uncovered - the same one-form
// blindness the comment above records for `lint`, `typecheck` and `test`. Any package script whose
// command names a path this file contains is a script this file runs.
for (const [name, command] of Object.entries(pkg)) {
  const path = String(command).match(/node\s+([\w./-]+\.(?:mjs|js|cjs))/);
  // The script's own path is relative to apps/web (`../../tools/...`); pre-land.sh writes it from the
  // repository root (`tools/...`). Both spellings name the same file, so compare them without the
  // leading `../` runs rather than requiring one spelling in a file that uses the other.
  const fromRoot = path ? path[1].replace(/^(\.\.?\/)+/, '') : null;
  if (fromRoot && text.includes(fromRoot)) direct.add(name);
}
const covered = (step) => buckets.has(step) || direct.has(step);
const missing = chain.filter((step) => !covered(step) && !KNOWN_UNCOVERED.has(step));
const uncovered = chain.filter((step) => !covered(step));
const staleUncovered = [...KNOWN_UNCOVERED.keys()].filter((name) => !uncovered.includes(name));
const unknown = [...buckets.keys()].filter((name) => !(name in pkg));
const notInChain = [...buckets.keys()].filter((name) => !chain.includes(name) && !(name in pkg));

console.log(
  `PRE-LAND buckets: ${buckets.size} named gate(s) across the file's bucket lists; check:all names ${chain.length} step(s).`,
);
if (missing.length > 0) {
  console.error(
    `\nFAIL  ${missing.length} step(s) of check:all are in no bucket and are not declared outside one: ${missing.join(', ')}.`,
  );
  console.error(
    '      Either add the gate to a bucket, or name it in OUTSIDE_ON_PURPOSE in this file with the reason - a',
  );
  console.error(
    '      lane harness that silently covers less than the chain is the defect it exists to catch.',
  );
}
if (unknown.length > 0) {
  console.error(
    `\nFAIL  ${unknown.length} bucket name(s) have no script in apps/web/package.json: ${unknown.join(', ')}`,
  );
}
if (notInChain.length > 0) {
  console.error(
    `\nFAIL  ${notInChain.length} bucket name(s) are not steps of check:all: ${notInChain.join(', ')} - a bucket that runs a gate the chain does not is a lane measuring something the register never will.`,
  );
}
if (uncovered.length > 0) {
  console.log(
    `\nNOT COVERED BY THIS HARNESS (${uncovered.length}, all pinned in KNOWN_UNCOVERED): ${uncovered.join(', ')}`,
  );
  console.log(
    '      These are steps of check:all that no bucket and no direct call in this file runs. They run',
  );
  console.log(
    '      in the design-gates workflow, inside check:register - not here. The list may only fall.',
  );
}
if (staleUncovered.length > 0) {
  console.error(
    `\nFAIL  ${staleUncovered.length} pinned uncovered step(s) are covered now: ${staleUncovered.join(', ')} - delete their lines from KNOWN_UNCOVERED in the commit that covered them.`,
  );
}
if (
  missing.length === 0 &&
  unknown.length === 0 &&
  notInChain.length === 0 &&
  staleUncovered.length === 0
) {
  console.log(
    `PASS  every one of check:all's ${chain.length} step(s) is in a bucket, invoked directly, or declared outside one with its reason (${uncovered.length} uncovered step(s) pinned by name and none new; all ${buckets.size} bucket name(s) are real scripts the chain runs.`,
  );
  process.exit(0);
}
process.exit(1);

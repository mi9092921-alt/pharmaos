#!/usr/bin/env node
/**
 * A STATIC FIXTURE FOR A PATH THE HARNESS ALREADY COMPUTES IS SHADOWED, AND SHADOWING IS SILENT.
 *
 * `harness/entry.tsx` answers a route itself when it knows how to compute it - `/api/v1/reports/*` is
 * built from the request's own date_from, date_to and granularity, so a one-day query comes back as one
 * bucket. Those branches return BEFORE the generic `fixtures[path]` lookup, which means a static entry
 * for the same path in `harness/fixtures/*.ts` is dead code that still looks alive.
 *
 * That is not a tidiness complaint. The static report payloads answer a fixed 2026-12-01..16 whatever
 * the query says, and one of them already manufactured a product defect that had to be withdrawn. If a
 * branch is removed, reordered or narrowed, the static entry comes back and answers the old fixed range
 * with nothing to say so - a fixture that ignores its query is a fixture that measures something other
 * than the thing under test.
 *
 * So: every static route key is checked against the paths the harness computes. A NEW shadowed key is a
 * red. The ones that exist today are pinned with their reason, and a pinned key that stops being shadowed
 * is STALE, so the record is lowered in the same commit rather than drifting.
 *
 * THREE OUTCOMES: PASS, FAIL, STALE. `--self-test` proves both arms on synthetic sources, so a gate that
 * cannot find a shadowed pair does not report a clean tree.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = join(HERE, '..');
const ENTRY = join(WEB, 'harness', 'entry.tsx');
const FIXTURES = join(WEB, 'harness', 'fixtures');
const BASELINE = join(HERE, 'fixtures-shadowed.baseline.json');

/**
 * The paths the harness computes itself, read from the code that computes them.
 *
 * ONLY THE FAMILY FORM COUNTS: `path.startsWith('/api/v1/reports/')` is a branch that owns every path
 * under it and answers before the fixtures lookup. A bare `path === '/api/v1/roles'` is usually a
 * CONDITIONAL override - `path === '/api/v1/roles' && params.get('query') === 'two-holders'` - that
 * falls through to the static fixture for every other query, so flagging it would call 23 entries dead
 * when 3 are. The first version of this function did flag them, and the measurement is why it does not:
 * a gate whose population is three times its subject is the defect this file exists to catch.
 *
 * WHAT IT DOES NOT COVER, said plainly: an exact-match branch that returns unconditionally. That form
 * is not in the tree for a route with a static fixture today; when one appears, this gate will not see
 * it, and the note belongs here rather than in a claim that it is covered.
 */
export function computedPaths(entryText) {
  const out = [];
  for (const m of entryText.matchAll(/path\.startsWith\('([^']+)'\)/g))
    out.push({ kind: 'prefix', path: m[1] });
  return out;
}

/** Every static route key in a fixtures family file. */
export function staticKeys(source) {
  const out = [];
  for (const m of source.matchAll(/^\s*'(\/api\/[^']*)':/gm)) out.push(m[1]);
  return out;
}

/** The static keys the harness can never reach, because a computed branch answers first. */
export function shadowed(computed, keys) {
  return keys.filter((key) =>
    computed.some((c) => (c.kind === 'exact' ? key === c.path : key.startsWith(c.path))),
  );
}

function load() {
  const entry = readFileSync(ENTRY, 'utf8');
  const files = readdirSync(FIXTURES).filter((f) => f.endsWith('.ts'));
  // A WALK THAT FINDS NOTHING MUST NOT REPORT A CLEAN TREE. An empty fixtures directory means the scan
  // did not reach the code - a moved path, a checkout without the app - and zero static keys with three
  // pinned would read as STALE, which is a verdict about the record rather than about the walk.
  if (files.length === 0) {
    console.error(
      `REFUSING  no fixture family file under ${FIXTURES} - an empty subject set is not a clean tree`,
    );
    process.exit(2);
  }
  const byFile = new Map();
  for (const file of files)
    byFile.set(file, staticKeys(readFileSync(join(FIXTURES, file), 'utf8')));
  return { computed: computedPaths(entry), byFile };
}

function selfTest() {
  const computed = computedPaths(
    "if (path === '/api/v1/reports/sales') {} else if (path.startsWith('/api/v1/reports/')) {}",
  );
  const caught = shadowed(computed, [
    '/api/v1/reports/sales',
    '/api/v1/reports/inventory/valuation',
  ]);
  const cleared = shadowed(computed, ['/api/v1/pos/search']);
  const ok = caught.length === 2 && cleared.length === 0;
  console.log(
    `${ok ? 'SELF-TEST PASS' : 'SELF-TEST FAIL'}  a static key on a computed path is ` +
      `${caught.length === 2 ? 'caught' : `NOT caught (${caught.length} of 2)`}, and a static key on a path ` +
      `the harness does not compute is ${cleared.length === 0 ? 'cleared' : 'WRONGLY flagged'}`,
  );
  return ok ? 0 : 1;
}

function main() {
  if (process.argv.includes('--self-test')) return selfTest();
  const { computed, byFile } = load();
  if (computed.length === 0) {
    console.error(
      'REFUSING  no computed path found in harness/entry.tsx - a scan that finds nothing has not measured the tree',
    );
    return 2;
  }
  const found = [];
  for (const [file, keys] of byFile)
    for (const key of shadowed(computed, keys)) found.push({ file, key });

  let baseline = {};
  try {
    baseline = JSON.parse(readFileSync(BASELINE, 'utf8'));
  } catch {
    console.error(`COULD NOT RUN  ${BASELINE} is missing, so there is no recorded population`);
    return 2;
  }

  const added = found.filter((f) => !(f.key in baseline));
  const gone = Object.keys(baseline).filter((k) => !found.some((f) => f.key === k));

  console.log(
    `fixtures shadowed: ${computed.length} computed path(s) in entry.tsx, ` +
      `${[...byFile.values()].reduce((n, k) => n + k.length, 0)} static route key(s) in ${byFile.size} file(s), ` +
      `${found.length} shadowed (${Object.keys(baseline).length} recorded)`,
  );
  if (added.length) {
    for (const f of added)
      console.error(
        `FAIL  ${f.file} carries a static fixture for ${f.key}, which the harness computes itself`,
      );
    console.error(
      '      A computed branch answers first, so this entry is dead - and if the branch is removed or',
    );
    console.error(
      '      reordered it comes back and answers the old fixed payload with nothing to say so.',
    );
    return 1;
  }
  if (gone.length) {
    for (const k of gone) console.error(`  gone  ${k}`);
    console.error(
      `STALE  ${gone.length} recorded shadowed fixture(s) are no longer shadowed - lower the record in this commit`,
    );
    return 3;
  }
  console.log(
    `PASS  no new static fixture is shadowed by a path the harness computes (${found.length} pinned, none added)`,
  );
  return 0;
}

process.exit(main());

#!/usr/bin/env node
/**
 * A SELECTOR A STATE DECLARES MUST REACH THE URL.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, TWICE IN ONE EVENING, IN TWO LANES. A state declares its selectors in
 * `harness/states/<page>.mjs`; `render.mjs` copies each declared key to `HARNESS_<KEY>`; and the URL it
 * builds for the page has one `&<key>=` arm per parameter it knows how to send. Nothing connected the
 * three lists. So:
 *
 *   ddi    a state declared `ddi: 'alert'`, the loop set HARNESS_DDI, and the URL builder had no `&ddi=`
 *          arm - the fixture always answered the clean result and the assertion was red for a reason no
 *          frame could show. The lane found it by printing its own diag: `fixture: "empty"` while the
 *          state declared `ddi: 'alert'`.
 *   plant  a state declared `plant: 'postclose'` and the arm emitted `&plant=empty` - the value never
 *          travelled, so the branch it named was never reached.
 *
 * Both are the same defect: THE ASSERTION WAS RIGHT AND THE SELECTOR COULD NOT TRAVEL. A state that tests a
 * branch it never reaches passes for the wrong reason the moment its assertion is loosened, and it does so
 * silently - the frame looks like the state's name.
 *
 * TWO ARMS, both static, both reading the two lists the file already holds:
 *   travelled  every key in the selector list has an `&<key>=` arm in the URL template. A selector with no
 *              arm is a declaration that reaches nothing.
 *   set        every `HARNESS_<NAME>` the URL template reads has a selector that sets it. An arm nothing
 *              can set is an instrument answering a question nobody asks - the same shape in reverse.
 *
 * `plant` is the one declared exception and it is declared with its reason rather than quietly skipped:
 * `plant` currently carries two meanings in one parameter (the empty-answer path, and the postclose
 * variants), and until its owner says which one it is, this gate will not pretend the other is fixed.
 *
 * THREE OUTCOMES: NOT RUN (the file or the two lists cannot be found), FAIL, PASS. Exit code from the verdict.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = resolve(HERE, '..');
const ROOT = resolve(APP, '../..');
const RENDER = resolve(APP, 'harness/render.mjs');

const ALIASES = {
  // A selector whose URL parameter is spelled differently. Not a defect: the state's word and the page's
  // word are two vocabularies, and the arm is the translation. Listed so the translation is a decision
  // rather than a gap the gate cannot see.
  error: {
    param: 'fail',
    env: 'HARNESS_ERROR',
    reason:
      'the state names the failure, the URL carries it as `&fail=` and entry.tsx reads FAIL_PATH',
  },
  clicks: {
    param: 'click',
    env: 'HARNESS_CLICK',
    reason:
      'the state declares a click chain, the URL carries one `&click=` of `;`-separated selectors',
  },
  // The lane that owns these two named them: `plantPath` is the path to answer empty and it travels as
  // `&fail=`, while `plant` carries the plant's own value and now travels as `&plant=` - the arm used to
  // hard-code `plant=empty`, which is why a state declaring `plant: "postclose"` never reached the branch it
  // named. The debt this gate printed for three runs is paid, so the exception is deleted rather than kept:
  // a declaration that outlives its reason is the manifest lying in the other direction.
  plantPath: {
    param: 'fail',
    env: 'HARNESS_PLANTPATH',
    reason:
      'the state names the path to answer empty; the URL carries it as `&fail=` and entry.tsx reads FAIL_PATH',
  },
};

let source;
try {
  source = readFileSync(RENDER, 'utf8');
} catch {
  console.log(`NOT RUN  ${relative(ROOT, RENDER)} does not exist`);
  process.exit(1);
}

// --- the selector list: `for (const key of [ 'a', 'b', ... ]) {` -----------------------------------
const listMatch = source.match(/for \(const key of \[([\s\S]*?)\]\) \{/);
if (!listMatch) {
  console.log(
    'NOT RUN  the selector list (`for (const key of [ ... ])`) was not found in render.mjs',
  );
  process.exit(1);
}
const selectors = [...listMatch[1].matchAll(/'([A-Za-z][A-Za-z0-9]*)'/g)].map((m) => m[1]);

// --- the URL template ------------------------------------------------------------------------------
// The whole line, not a regex to the next backtick: the template contains NESTED template literals
// (`&open=${process.env.HARNESS_OPEN}`), so `[^`]+` stops at the first inner backtick and reads two
// parameters out of sixteen - a parser that quietly sees a tenth of its subject.
const urlLine = source.split('\n').find((l) => l.includes('const url = `file://${OUT}/page.html?'));
if (!urlLine) {
  console.log(
    'NOT RUN  the URL template (`const url = `file://${OUT}/page.html?...`) was not found',
  );
  process.exit(1);
}
const template = urlLine;
const params = new Set([...template.matchAll(/[?&]([A-Za-z][A-Za-z0-9]*)=/g)].map((m) => m[1]));
// The env vars the template reads, so an arm nothing can set is visible too.
// AN ENV READ WITH A FALLBACK IS OPTIONAL. `process.env.HARNESS_BUSY_AFTER ?? '2'` has a value when
// nothing sets it, so "no selector sets this" is not a gap there - the arm is reachable and its
// default is part of the arm. Only an env the template reads WITHOUT a fallback is an arm nothing
// can set. Measured 22 Dec 2026: HARNESS_BUSY was the real finding and HARNESS_BUSY_AFTER was not.
const envNames = new Set(
  [...template.matchAll(/process\.env\.(HARNESS_[A-Z0-9_]+)(\s*\?\?)?/g)]
    .filter((m) => !m[2])
    .map((m) => m[1]),
);

const failures = [];
const noted = [];
for (const key of selectors) {
  const alias = ALIASES[key];
  if (alias) {
    if (alias.param && !params.has(alias.param)) {
      failures.push(
        `travelled: "${key}" is aliased to "&${alias.param}=" and the template has no such arm`,
      );
    } else {
      noted.push(
        `  NOTE  selector "${key}"${alias.param ? ` travels as "&${alias.param}="` : ' reaches no URL parameter'} - ${alias.reason}`,
      );
    }
    continue;
  }
  if (!params.has(key)) {
    failures.push(
      `travelled: a state can declare "${key}" and the URL template has no "&${key}=" arm - the declaration reaches nothing`,
    );
  }
}

// --- the reverse direction: an arm nothing sets -----------------------------------------------------
const setters = new Set(selectors.map((k) => `HARNESS_${k.toUpperCase()}`));
for (const [, alias] of Object.entries(ALIASES)) if (alias.env) setters.add(alias.env);
// These are read from the process environment by design (probe runs, not states), and each is declared.
const ENV_ONLY = {
  HARNESS_QUERY: 'set by --query on the command line for probe runs, and by a state as `query`',
  HARNESS_FULLPAGE: 'a probe flag',
  HARNESS_PACK: 'the pack directory, a run flag',
  HARNESS_DUPLICATE_SELFTEST: 'a run flag for the duplicate scan',
  HARNESS_PROBE: 'a probe expression, a run flag',
  HARNESS_PROBE_NAME: 'a named probe, a run flag',
  HARNESS_STATE: 'the state being shot, a run flag',
  HARNESS_OUT: 'the output directory, a run flag',
  HARNESS_DIST: 'the bundle directory, a run flag',
  // Arms a probe run sets directly, with no state selector behind them. Each is named rather than
  // excused: a state that needs one of these has to add its selector to the list in render.mjs first,
  // which is the one edit that makes the declaration travel.
  HARNESS_ARITH: 'probe runs only: ?arith= swaps the arithmetic fixture',
  HARNESS_DIR: 'probe runs only: ?dir= forces the text direction',
  HARNESS_FIXTURE: 'probe runs only: ?fixture= picks the fixture variant',
  HARNESS_NOTIFICATIONS: 'probe runs only: ?notifications= picks the centre fixture',
  HARNESS_POPOVER: 'probe runs only: ?popover= opens a named popover',
};
for (const env of [...envNames].sort()) {
  if (setters.has(env)) continue;
  if (ENV_ONLY[env]) continue;
  failures.push(
    `set: the URL template reads ${env} and no selector in the list sets it - an arm nothing can reach`,
  );
}

console.log(
  `  ${selectors.length} selector(s), ${params.size} URL parameter(s), ${envNames.size} env var(s) read by the template`,
);
for (const n of noted) console.log(n);
if (failures.length) {
  for (const f of failures) console.log(`  FAIL  ${f}`);
  console.log(
    `FAIL  ${failures.length} finding(s): a selector that cannot travel, or an arm nothing can set`,
  );
  process.exit(1);
}
console.log(
  `PASS  every one of ${selectors.length} selector(s) has a URL parameter, and every env var the template reads is set by one${noted.length ? ` (${noted.length} declared exception(s), printed above)` : ''}`,
);
process.exit(0);

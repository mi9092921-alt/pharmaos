#!/usr/bin/env node
/**
 * EVERY DECLARED STATE'S PAGE MUST BE A PAGE THE HARNESS HAS.
 *
 * The registry and the page list are two files, and on 2026-12-20 nobody had joined them. 22 of the 169
 * declared states carried no `page` at all - they live in harness/states/misc.mjs, where the page was
 * implied by the file they came from - so `--state S1` asked the harness for `page=undefined`. Three more
 * named `rxprint`, a real page in harness/entry.tsx that the sweep page list never mentioned, so no page
 * sweep could reach it. A declared state nobody can render inflates the population and measures nothing,
 * which is worse than an undeclared one: it reads as coverage.
 *
 * So this is one join, in three assertions:
 *   1. every declared state names a page                     (a state with no page cannot be rendered)
 *   2. that page is a key of PAGES in harness/entry.tsx       (the harness's own registry, not a copy)
 *   3. that page is reachable by a sweep: mapped from a route, listed in harness_only, or named in
 *      print_only - a print-only page is measured by render.mjs under print emulation, not by a sweep,
 *      and the run says how many of those it has instead of counting them as swept
 *
 * The pages are read out of entry.tsx rather than from a second list, because a second list is how this
 * happened: the harness had `rxprint` and the page list did not.
 *
 * Usage: node ../../tools/design-rules/check-state-pages.mjs [--plant]
 */
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const WEB = join(ROOT, 'apps/web');
const ENTRY = join(WEB, 'harness/entry.tsx');
const BOOK = join(WEB, 'harness/target-size-pages.json');
const STATES_DIR = join(WEB, 'harness/states');

if (!existsSync(ENTRY)) {
  console.error(`state pages: no harness registry at ${ENTRY} - nothing to join against`);
  process.exit(2);
}

/** The harness's own page registry: the keys of `const PAGES = { ... }` in entry.tsx. */
const entrySource = readFileSync(ENTRY, 'utf8');
const pagesBlock = entrySource.match(/const PAGES[\s\S]{0,160}?= \{([\s\S]*?)\n ?\};/);
if (!pagesBlock) {
  console.error('state pages: cannot find the PAGES map in harness/entry.tsx');
  process.exit(2);
}
// A KEY MAY BE WRITTEN AS AN IDENTIFIER OR QUOTED. The registry's page names are identifiers
// (`designStage`) and one route-derived name is not (`customers-detail`, which the state files and
// target-size-pages.json both use for the route /customers/[id]). The parser used to accept only the
// identifier form, so a page registered under its route-derived name was read as a page the harness
// does not have - the gate reporting its own syntax as a missing page. Both forms are keys of the
// same object; the parse accepts both, and an empty registry is still a refusal below.
const harnessPages = new Set(
  [
    ...pagesBlock[1].matchAll(
      /^\s{2}(?:'([A-Za-z][A-Za-z0-9-]*)'|"([A-Za-z][A-Za-z0-9-]*)"|([A-Za-z][A-Za-z0-9]*)):/gm,
    ),
  ].map((m) => m[1] ?? m[2] ?? m[3]),
);
if (harnessPages.size === 0) {
  console.error(
    'state pages: parsed no page from the registry - an empty registry would pass every state',
  );
  process.exit(2);
}

const book = JSON.parse(readFileSync(BOOK, 'utf8'));
const mapped = new Set(Object.values(book.mapping ?? {}).filter((v) => typeof v === 'string'));
const harnessOnly = new Set(book.harness_only ?? []);
const printOnly = new Set(book.print_only ?? []);

// AN EMPTY ANSWER FROM A MISSING TOOL MUST NOT BECOME A PASS. `git` absent, a directory that is not a
// repository, a sandbox without git - each would have written `measured_at` from an exception or a blank, and
// a ratchet with no sha is a ratchet nobody can check. So the shell-out has one NOT RUN branch and it says
// which tool it could not run.
const gitSha = () => {
  try {
    return execSync('git rev-parse --short HEAD', { encoding: 'utf8' }).trim();
  } catch (error) {
    console.error(
      `state pages: NOT RUN - cannot read the commit (git: ${String(error.message).split('\n')[0]}), and a ratchet with no sha is a number without provenance`,
    );
    process.exit(78);
  }
};

const { STATES } = await import(join(STATES_DIR, '../states.mjs'));

if (process.argv.includes('--plant')) {
  // BOTH DIRECTIONS ON THE JOIN ITSELF, ON SYNTHETIC SUBJECTS. The first version of this plant read the
  // real registry's `S1` and asserted it had no page - which was true on the night it was written, because
  // 22 states carried no page then. `3b4fd561` gave all 22 a page, and from that commit the plant reported
  // NOT CAUGHT while the gate it plants for was working: a plant that names a real row goes quiet the moment
  // the row is fixed, and a quiet plant is indistinguishable from a broken gate. So the subjects are
  // synthetic: the same predicate, three inputs, and the two that must be findings and the one that must not.
  const joins = (page) => Boolean(page) && harnessPages.has(page);
  const firstReal = [...harnessPages][0];
  const caughtNoPage = joins(undefined) === false;
  const caughtUnknown = joins('no-such-page') === false;
  const acceptsReal = joins(firstReal) === true;
  const ok = caughtNoPage && caughtUnknown && acceptsReal;
  console.log(
    `state pages: plant ${ok ? 'caught' : 'NOT CAUGHT'} - a state with no page or with a page the harness does not have is a finding, and one naming a page it has is not`,
  );
  process.exit(ok ? 0 : 1);
}

const names = Object.keys(STATES);
const noPage = [];
const unknownPage = [];
const unreachable = [];
const onPrintOnly = [];
for (const name of names) {
  const page = STATES[name]?.page;
  if (!page) {
    noPage.push(name);
    continue;
  }
  if (!harnessPages.has(page)) {
    unknownPage.push(`${name}->${page}`);
    continue;
  }
  if (printOnly.has(page)) {
    onPrintOnly.push(`${name}->${page}`);
    continue;
  }
  if (!mapped.has(page) && !harnessOnly.has(page)) unreachable.push(`${name}->${page}`);
}

// THE OTHER DIRECTION, AND IT IS THE ONE THAT READS BETTER THAN IT IS. This gate has only ever joined a
// declared state to a page. A page that declares NO state cannot be shot, cannot be scored and cannot be
// proven - and it is invisible to every count of coverage, because a screen with no addressable state is a
// screen the sweep never had a row for. Measured on 2026-12-20: 15 of the harness's 35 pages declared no
// state, 12 of them product screens (license, users, devices, alerts, catalog, opening, zreport, exchange,
// receivables, customers, receipt, card). So the count is recorded and may only fall, exactly like every
// other ratchet here: a new screen with no state exits 1, and a screen that gained one must lower the
// record in the same commit or the run exits 3 STALE.
const addressedPages = new Set(
  names.map((name) => STATES[name]?.page).filter((page) => page && harnessPages.has(page)),
);
const unaddressed = [...harnessPages].filter((page) => !addressedPages.has(page)).sort();
const RATCHET_FILE = join(HERE, 'state-pages.ratchet.json');
const ratchet = existsSync(RATCHET_FILE) ? JSON.parse(readFileSync(RATCHET_FILE, 'utf8')) : null;
if (process.argv.includes('--write-ratchet')) {
  writeFileSync(
    RATCHET_FILE,
    JSON.stringify(
      {
        unaddressed: unaddressed.length,
        pages: unaddressed,
        measured_at: gitSha(),
        why: 'Harness pages that declare no state anywhere: a screen with no addressable state cannot be shot, scored or proven, so a sweep that counts screens without counting addressable screens reads better than it is. The number may only fall.',
      },
      null,
      2,
    ) + '\n',
  );
  console.log(`state pages: ratchet written at ${unaddressed.length} page(s) with no state`);
  process.exit(0);
}
// A RATCHET THAT CANNOT BE DATED IS NOT A BASELINE. The write side already refuses when git cannot name the
// commit (gitSha, line 77), but the read side accepted a file whose measured_at was missing or blank and
// compared against it anyway - a green row off a number nobody can attribute to a tree. The four gates that
// already refuse this are check-target-size.mjs:1460, sweep-nested-reads.mjs:142, check-title-facts.mjs:140
// and check-three-states.mjs:325.
if (ratchet && !ratchet.measured_at) {
  console.error(
    `\nstate pages: the ratchet at ${relative(HERE, RATCHET_FILE)} carries no measured_at, so this run would be green off a baseline nobody can date. Re-record it with --write-ratchet on a commit.`,
  );
  process.exit(2);
}
console.log(
  `state pages: ${names.length} declared state(s) over ${harnessPages.size} harness page(s); ${names.length - noPage.length - unknownPage.length} name a page the harness has, ${onPrintOnly.length} on a print-only page, ${noPage.length} with no page, ${unknownPage.length} naming a page the harness does not have, ${unreachable.length} naming a page no sweep reaches`,
);
console.log(
  `state pages: ${addressedPages.size} of ${harnessPages.size} harness page(s) declare a state; ${unaddressed.length} declare none` +
    (ratchet ? ` (recorded ${ratchet.unaddressed} at ${ratchet.measured_at})` : ' (no record)') +
    (unaddressed.length ? `: ${unaddressed.join(', ')}` : ''),
);
const findings = [];
if (noPage.length) {
  findings.push(
    `${noPage.length} state(s) declare no page and cannot be rendered: ${noPage.join(', ')}`,
  );
}
if (unknownPage.length) {
  findings.push(
    `${unknownPage.length} state(s) name a page the harness does not have: ${unknownPage.join(', ')}`,
  );
}
if (unreachable.length) {
  findings.push(
    `${unreachable.length} state(s) name a page no sweep reaches - map it, list it in harness_only, or name it in print_only with its reason: ${unreachable.join(', ')}`,
  );
}
if (findings.length) {
  for (const finding of findings) console.log(`  ✖ ${finding}`);
  console.log(
    '\nFAIL: a declared state that cannot be rendered inflates the population while measuring nothing. Give it a page, or remove it from the declaration.',
  );
  process.exit(1);
}
// THE PLANT FOR THE UNADDRESSED ARM, in both directions: one more page with no state must be a finding,
// and the tree as it stands must not be - a comparison that fires on both is a comparison that says nothing.
if (process.argv.includes('--plant-unaddressed')) {
  const planted = [...unaddressed, 'planted-page'];
  const caught =
    planted.length > (ratchet?.unaddressed ?? 0) &&
    !(ratchet?.pages ?? []).includes('planted-page');
  const quiet = unaddressed.length > (ratchet?.unaddressed ?? 0);
  console.log(
    `state pages: plant ${caught && !quiet ? 'caught' : 'NOT CAUGHT'} - a page that declares no state is a finding, and the recorded tree is not`,
  );
  process.exit(caught && !quiet ? 0 : 1);
}
if (ratchet) {
  if (unaddressed.length > ratchet.unaddressed) {
    const added = unaddressed.filter((page) => !(ratchet.pages ?? []).includes(page));
    console.log(
      `  ✖ ${unaddressed.length} page(s) declare no state, recorded ${ratchet.unaddressed} at ${ratchet.measured_at}` +
        (added.length ? `; new since then: ${added.join(', ')}` : ''),
    );
    console.log(
      '\nFAIL: a page with no declared state cannot be shot, scored or proven. Declare one, or raise the record in the same commit with a reason.',
    );
    process.exit(1);
  }
  if (unaddressed.length < ratchet.unaddressed) {
    console.log(
      `  ✖ STALE: ${unaddressed.length} page(s) declare no state, recorded ${ratchet.unaddressed} - lower the record in this commit (--write-ratchet)`,
    );
    process.exit(3);
  }
}
console.log('state pages: every declared state names a page the harness can render');

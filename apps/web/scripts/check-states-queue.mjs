#!/usr/bin/env node
/**
 * `harness/states.mjs` IS AN IMPORT LIST, AND NOTHING ELSE.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: the state registry was split into one file per page
 * (`harness/states/<page>.mjs`) precisely so that two lanes adding states to the same page could not
 * conflict on one 1,300-line object. The split holds only while the queue file stays a queue. A lane
 * based on a commit before the split still has its states inside `states.mjs`; if a merge of that
 * branch is resolved by taking "both sides", the states come back into the file the split just emptied,
 * the merge compiles, every frame still renders, and the next lane conflicts on the same file again.
 * Nobody notices, because the instrument that would notice is the one that counts lines, and no gate
 * counted them. That is the shape of every defect in this programme: a population that must not grow,
 * unmeasured.
 *
 * So the file has a shape, and the shape is checked:
 *
 *   import { <name>States } from './states/<page>.mjs';   one per state file
 *   export const STATES = {
 *     ...<name>States,                                    one per import
 *   };
 *
 * FOUR ASSERTIONS, each with its own failure line:
 *   shape       every non-blank line is one of the three above. A state object written into this file
 *               - or prose, or a conditional spread - fails here, and the line is printed.
 *   imported    every `harness/states/*.mjs` that exports a `*States` object is imported. A new page
 *               file that nothing imports contributes no states and no error anywhere else.
 *   spread      every import is spread, and every spread is imported. `import { prescriptionStates }`
 *               with no `...prescriptionStates,` is the exact half-merge this exists to catch: the file
 *               parses, typecheck passes, and the page's states are silently absent from STATES.
 *   counted     the total number of states, and the number each file contributes, printed on every run
 *               with the sum. Sum != total means two files declare the same state name and one silently
 *               wins in the spread - the states-split hazard, and invisible in the file itself.
 *
 * WHY THE LINE COUNT IS DERIVED AND NOT PINNED AT 25. The rule the owner asked for is "states.mjs stays
 * at its 25 lines; if a merge makes it longer, the merge put states back in the wrong file". A pinned 25
 * would refuse the legitimate case it must allow - a lane that correctly put its states in
 * `states/prescriptions.mjs` and needs its two lines added to the queue. So the budget is the shape
 * itself: 2 structural lines + 1 import + 1 spread per state file. On 42cd454c that is 2 + 22 = 24
 * non-blank lines, 25 by `wc -l`, and both numbers are printed. A merge that adds a state to this file
 * changes the count and the shape together, and the shape is what fails.
 *
 * THREE OUTCOMES: NOT RUN (no queue file, or it will not import), FAIL, PASS. Exit code from the verdict.
 * `--self-test` proves the three structural arms on synthetic sources in memory, touching no file.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const IMPORT = /^import \{ (\w+) \} from '\.\/states\/([\w.-]+)\.mjs';$/;
const SPREAD = /^ {2}\.\.\.(\w+),$/;
const OPEN = 'export const STATES = {';
const CLOSE = '};';

/**
 * @param {string} source the queue file's text
 * @param {string[]} pages the file names in harness/states/, `_`-prefixed helpers included
 * @returns {{failures: string[], imports: any[], spreads: any[], structural: number, wcLines: number, nonBlank: number, budget: number, lineNote: string}}
 */
export function analyze(source, pages) {
  const failures = [];
  const fail = (msg) => failures.push(msg);
  const imports = [];
  const spreads = [];
  let structural = 0;

  source.split('\n').forEach((raw, i) => {
    const line = i + 1;
    if (raw.trim() === '') return;
    const im = IMPORT.exec(raw);
    if (im) {
      imports.push({ line, name: im[1], page: im[2] });
      return;
    }
    const sp = SPREAD.exec(raw);
    if (sp) {
      spreads.push({ line, name: sp[1] });
      return;
    }
    if (raw === OPEN || raw === CLOSE) {
      structural++;
      return;
    }
    fail(
      `shape: line ${line} is neither an import, a spread, nor a brace - a state written here belongs in harness/states/<page>.mjs: ${JSON.stringify(raw)}`,
    );
  });

  const wcLines = source.split('\n').length - (source.endsWith('\n') ? 1 : 0);
  const nonBlank = source.split('\n').filter((l) => l.trim() !== '').length;
  const budget = structural + imports.length + spreads.length;
  if (structural !== 2)
    fail(`shape: expected 2 structural lines ("${OPEN}" and "${CLOSE}"), found ${structural}`);
  if (nonBlank !== budget) {
    fail(
      `shape: ${nonBlank} non-blank line(s) but the shape accounts for ${budget} (${structural} structural + ${imports.length} import(s) + ${spreads.length} spread(s))`,
    );
  }

  const statePages = pages.filter((n) => n.endsWith('.mjs') && !n.startsWith('_'));
  const importedPages = new Set(imports.map((i) => `${i.page}.mjs`));
  for (const page of statePages) {
    if (!importedPages.has(page)) {
      fail(
        `imported: harness/states/${page} exists and is not imported by the queue - its states reach no frame`,
      );
    }
  }
  for (const im of imports) {
    if (!pages.includes(`${im.page}.mjs`)) {
      fail(`imported: line ${im.line} imports ./states/${im.page}.mjs, which does not exist`);
    }
  }

  const imported = new Set(imports.map((i) => i.name));
  const spreadNames = new Set(spreads.map((s) => s.name));
  for (const im of imports) {
    if (!spreadNames.has(im.name)) {
      fail(
        `spread: line ${im.line} imports ${im.name} and no "  ...${im.name}," puts it in STATES - the half-merge this gate exists for`,
      );
    }
  }
  for (const sp of spreads) {
    if (!imported.has(sp.name))
      fail(`spread: line ${sp.line} spreads ${sp.name}, which nothing imports`);
  }
  if (spreads.length !== imports.length) {
    fail(`spread: ${imports.length} import(s) but ${spreads.length} spread(s)`);
  }

  const lineNote = `${wcLines} line(s) by wc -l, ${nonBlank} non-blank = ${structural} structural + ${imports.length} import(s) + ${spreads.length} spread(s)`;
  return {
    failures,
    imports,
    spreads,
    structural,
    wcLines,
    nonBlank,
    budget,
    lineNote,
    statePages,
  };
}

// --- self-test: the three structural arms, on sources, touching no file ----------------------------
if (process.argv.includes('--self-test')) {
  const GOOD = [
    "import { aStates } from './states/a.mjs';",
    "import { bStates } from './states/b.mjs';",
    '',
    'export const STATES = {',
    '  ...aStates,',
    '  ...bStates,',
    '};',
    '',
  ].join('\n');
  const INLINE = GOOD.replace('  ...bStates,\n};', "  ...bStates,\n  QUEUED: { path: '/q' },\n};");
  const HALF = GOOD.replace(
    "import { bStates } from './states/b.mjs';",
    "import { bStates } from './states/b.mjs';\nimport { cStates } from './states/c.mjs';",
  );
  const PAGES = ['a.mjs', 'b.mjs', '_shared.mjs'];

  const arms = [
    ['clean', GOOD, PAGES, null],
    ['a state written into the queue', INLINE, PAGES, /shape/],
    ['an import with no spread', HALF, [...PAGES, 'c.mjs'], /spread/],
    ['a page file nothing imports', GOOD, [...PAGES, 'd.mjs'], /imported/],
  ];
  let bad = 0;
  for (const [label, src, pages, expect] of arms) {
    const r = analyze(src, pages);
    const hit = expect === null ? r.failures.length === 0 : r.failures.some((f) => expect.test(f));
    if (!hit) bad++;
    console.log(
      `  ${hit ? 'PASS' : 'FAIL'}  ${label}${expect === null ? '' : ` -> ${expect.source}`}`,
    );
    if (!hit) for (const f of r.failures) console.log(`          ${f}`);
  }
  console.log(
    bad === 0
      ? `PASS  self-test: ${arms.length} arms`
      : `FAIL  self-test: ${bad} of ${arms.length} arms wrong`,
  );
  process.exit(bad === 0 ? 0 : 1);
}

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = resolve(HERE, '..');
const ROOT = resolve(APP, '../..');
const QUEUE = join(APP, 'harness/states.mjs');
const DIR = join(APP, 'harness/states');

let source;
try {
  source = readFileSync(QUEUE, 'utf8');
} catch {
  console.log(`NOT RUN  ${relative(ROOT, QUEUE)} does not exist - there is no queue file to check`);
  process.exit(1);
}

let pages = [];
try {
  pages = readdirSync(DIR).sort();
} catch {
  pages = [];
}

const r = analyze(source, pages);
const failures = r.failures;
if (pages.length === 0)
  failures.push(`imported: ${relative(ROOT, DIR)} does not exist - the split is gone`);

// --- counted: the total, and each file's contribution ----------------------------------------------
let total = 0;
const per = [];
try {
  const mod = await import(pathToFileURL(QUEUE).href);
  total = Object.keys(mod.STATES || {}).length;
  for (const im of r.imports) {
    const m = await import(pathToFileURL(join(DIR, `${im.page}.mjs`)).href);
    per.push([im.name, Object.keys(m[im.name] || {}).length]);
  }
} catch (e) {
  failures.push(`counted: the queue does not import - ${String(e && e.message).split('\n')[0]}`);
}
const sum = per.reduce((a, [, n]) => a + n, 0);
if (per.length && total !== sum) {
  failures.push(
    sum > total
      ? `counted: the files declare ${sum} state(s) and STATES has ${total} - ${sum - total} name(s) collide across files and one silently wins`
      : `counted: the files declare ${sum} state(s) and STATES has ${total} - ${total - sum} state(s) are declared in states.mjs itself`,
  );
}

for (const [name, n] of per) console.log(`  ${String(n).padStart(3)}  ${name}`);
console.log(
  `  ${String(total).padStart(3)}  STATES total, ${r.statePages.length} state file(s), ${r.lineNote}`,
);

if (failures.length) {
  for (const f of failures) console.log(`  FAIL  ${f}`);
  console.log(
    `FAIL  ${failures.length} finding(s) in the state queue (${total} state(s) across ${r.statePages.length} file(s))`,
  );
  process.exit(1);
}
console.log(
  `PASS  states.mjs is an import list: ${r.imports.length} import(s), ${r.spreads.length} spread(s), ${r.lineNote}; ${total} state(s) across ${r.statePages.length} file(s), none colliding`,
);
process.exit(0);

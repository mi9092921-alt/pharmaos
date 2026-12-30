#!/usr/bin/env node
/**
 * `harness/fixtures.ts` IS AN IMPORT LIST, AND NOTHING ELSE.
 *
 * The fixture registry was 2,488 lines of routes in one object, so two lanes adding a fixture conflicted
 * on the same file and the conflict was always mechanical. It is now one file per route family under
 * `harness/fixtures/`, and this gate holds that shape for the same reason `check:states-queue` holds the
 * states one: a merge that takes "both sides" puts routes back in the queue file, the merge compiles,
 * every frame still renders, and the next lane conflicts again.
 *
 * FIVE ASSERTIONS:
 *   shape      every non-blank line of the queue is an import, a spread, a brace, or a comment. A route
 *              written into this file fails here, with its line printed.
 *   imported   every `harness/fixtures/*.ts` is imported by the queue. A family file nothing imports
 *              contributes no fixtures and no error anywhere else.
 *   spread     every import is spread and every spread is imported - `import { posFixtures }` with no
 *              `...posFixtures,` typechecks and silently drops a page's fixtures.
 *   counted    the total route count, printed with each file's contribution and their sum. A sum larger
 *              than the total means two families declare the same route and one silently wins in the
 *              spread - a fixture that answers a screen from a file nobody expected.
 *   typed      every family file's routes are `satisfies`-typed or counted as untyped, printed, so the
 *              file's own remaining work is a number rather than a claim.
 *
 * THREE OUTCOMES: NOT RUN, FAIL, PASS. `--self-test` proves the structural arms on synthetic sources.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const IMPORT = /^import \{ (\w+) \} from '\.\/fixtures\/([\w.-]+)';$/;
const SPREAD = /^ {2}\.\.\.(\w+),$/;
const OPEN = 'export const fixtures: Record<string, unknown> = {';
const CLOSE = '};';

function analyze(source, pages) {
  const failures = [];
  const imports = [];
  const spreads = [];
  let structural = 0;

  source.split('\n').forEach((raw, i) => {
    const line = i + 1;
    const trimmed = raw.trim();
    if (trimmed === '') return;
    if (
      trimmed.startsWith('//') ||
      trimmed.startsWith('*') ||
      trimmed.startsWith('/*') ||
      trimmed.endsWith('*/')
    )
      return;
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
    failures.push(
      `shape: line ${line} is not an import, a spread, a brace or a comment - a fixture written here belongs in harness/fixtures/<family>.ts: ${JSON.stringify(raw)}`,
    );
  });

  const wcLines = source.split('\n').length - (source.endsWith('\n') ? 1 : 0);
  if (structural !== 2)
    failures.push(
      `shape: expected 2 structural lines ("${OPEN}" and "${CLOSE}"), found ${structural}`,
    );

  const familyPages = pages.filter((n) => n.endsWith('.ts'));
  const importedPages = new Set(imports.map((i) => `${i.page}.ts`));
  for (const page of familyPages) {
    if (!importedPages.has(page))
      failures.push(
        `imported: harness/fixtures/${page} exists and is not imported by the queue - its fixtures reach no screen`,
      );
  }
  for (const im of imports) {
    if (!pages.includes(`${im.page}.ts`))
      failures.push(
        `imported: line ${im.line} imports ./fixtures/${im.page}, which does not exist`,
      );
  }

  const imported = new Set(imports.map((i) => i.name));
  const spreadNames = new Set(spreads.map((s) => s.name));
  for (const im of imports) {
    if (!spreadNames.has(im.name))
      failures.push(
        `spread: line ${im.line} imports ${im.name} and no "  ...${im.name}," puts it in the registry - the half-merge this gate exists for`,
      );
  }
  for (const sp of spreads) {
    if (!imported.has(sp.name))
      failures.push(`spread: line ${sp.line} spreads ${sp.name}, which nothing imports`);
  }
  if (spreads.length !== imports.length)
    failures.push(`spread: ${imports.length} import(s) but ${spreads.length} spread(s)`);

  return { failures, imports, spreads, structural, wcLines, familyPages };
}

if (process.argv.includes('--self-test')) {
  const GOOD = [
    "import { aFixtures } from './fixtures/a';",
    "import { bFixtures } from './fixtures/b';",
    '',
    'export const fixtures: Record<string, unknown> = {',
    '  ...aFixtures,',
    '  ...bFixtures,',
    '};',
    '',
  ].join('\n');
  const INLINE = GOOD.replace(
    '  ...bFixtures,\n};',
    "  ...bFixtures,\n  '/api/v1/queued': { success: true },\n};",
  );
  const HALF = GOOD.replace(
    "import { bFixtures } from './fixtures/b';",
    "import { bFixtures } from './fixtures/b';\nimport { cFixtures } from './fixtures/c';",
  );
  const PAGES = ['a.ts', 'b.ts'];
  const arms = [
    ['clean', GOOD, PAGES, null],
    ['a route written into the queue', INLINE, PAGES, /shape/],
    ['an import with no spread', HALF, [...PAGES, 'c.ts'], /spread/],
    ['a family file nothing imports', GOOD, [...PAGES, 'd.ts'], /imported/],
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
const QUEUE = join(APP, 'harness/fixtures.ts');
const DIR = join(APP, 'harness/fixtures');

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
const failures = [...r.failures];
if (pages.length === 0)
  failures.push(`imported: ${relative(ROOT, DIR)} does not exist - the split is gone`);

// --- counted: routes per family, the total, and the sum ---------------------------------------------
const per = [];
let sum = 0;
let untyped = 0;
for (const page of r.familyPages) {
  const text = readFileSync(join(DIR, page), 'utf8');
  const routes = [...text.matchAll(/^ {2}'(\/api\/[^']+)':/gm)].map((m) => m[1]);
  const typed = [...text.matchAll(/satisfies [A-Za-z]+/g)].length;
  per.push([page, routes.length, typed, routes]);
  sum += routes.length;
  untyped += routes.length - typed;
}
const all = per.flatMap(([, , , routes]) => routes);
const seen = new Map();
const dupes = [];
for (const k of all) {
  if (seen.has(k)) dupes.push(k);
  seen.set(k, true);
}
for (const k of dupes)
  failures.push(
    `counted: route ${k} is declared in two family files - in the spread the later one silently wins`,
  );
if (sum !== seen.size)
  failures.push(`counted: ${sum} declaration(s) but ${seen.size} distinct route(s)`);

for (const [page, n, typed] of per)
  console.log(`  ${String(n).padStart(3)} routes  ${String(typed).padStart(3)} typed  ${page}`);
console.log(
  `  ${String(seen.size).padStart(3)} routes total across ${per.length} file(s), ${untyped} untyped, ${r.wcLines} line(s) in fixtures.ts`,
);

if (failures.length) {
  for (const f of failures) console.log(`  FAIL  ${f}`);
  console.log(
    `FAIL  ${failures.length} finding(s) in the fixtures queue (${seen.size} route(s) across ${per.length} file(s))`,
  );
  process.exit(1);
}
console.log(
  `PASS  fixtures.ts is an import list: ${r.imports.length} import(s), ${r.spreads.length} spread(s), ${seen.size} route(s) across ${per.length} file(s), none duplicated, ${untyped} untyped`,
);
process.exit(0);

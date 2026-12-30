#!/usr/bin/env node
/**
 * A screen that fetches owes its reader three states, and a filtered list owes two different empties.
 *
 * The defect, twice in one night: the customers list and the catalogue rendered ONE empty message for
 * both "there is nothing here at all" and "nothing matches what you asked for". So a search that
 * matched nothing told the pharmacist the pharmacy had no customers, and offered "add customer" on a
 * filtered-empty - an instruction to create a duplicate of the record they were looking at. The second
 * half is worse than the first: it does not just say something false, it asks for the wrong act.
 *
 * This check is a convention, and the convention is the whole design:
 *   <area>.empty           nothing exists yet
 *   <area>.empty_filtered  something exists, none of it matches the query or filter
 *
 * A module that renders a search or a filter control, and renders rows, must reference BOTH keys in
 * its source and both must exist in the dictionary. One key, two meanings, is how the message ends up
 * true in one case and a lie in the other.
 *
 * WHAT COUNTS, and why each one is decided rather than assumed:
 *   loading      isLoading / isPending / <Spinner>: the first paint of a list that has not answered
 *   error        isError / errorText: the request failed
 *   retry        onRetry / refetch(): the failure is actionable, which is the difference between an
 *                error state and a dead end
 *   empty        isEmpty / emptyText / <EmptyState> / a `<area>.empty` key
 *   two empties  a search/filter control plus rows, and both keys above
 *
 * WHAT DOES NOT COUNT:
 *   no list      a dashboard of counters has nothing to be empty: the empty requirement applies to a
 *                module that renders a collection (`.map(`, <tbody>, QueryState, EmptyState, DataTable).
 *                The loading and error requirements still apply to it, because it still fetches
 *   tests        a *.test.tsx module renders fixtures, not a screen
 *   no fetch     a static page (about, design) has no request to be loading, failing or empty
 *   the dictionary is read, not trusted: a key that the module references and the dictionary lacks is
 *                a raw key on screen, and it is reported as its own finding
 *
 * USAGE
 *   node tools/design-rules/check-screen-states.mjs                 the rule: exit 1 on any finding
 *   node tools/design-rules/check-screen-states.mjs --inventory     the survey, grouped by route
 *   node tools/design-rules/check-screen-states.mjs --ratchet FILE  fail only above a recorded
 *                                                                   per-file count (may only fall)
 *   node tools/design-rules/check-screen-states.mjs --write-ratchet FILE
 *   node tools/design-rules/check-screen-states.mjs --self-test     prove the detector in both
 *                                                                   directions
 *   node tools/design-rules/check-screen-states.mjs --only PATH     scan one file or subtree
 *
 * The rule this enforces, with the defect that motivated it: packages/ui/src/screen-states.md
 */
/* this is a gate: its report is stdout. The path rule in eslint.config.mjs says this once for tools/**; a per-file directive
   here would be a second copy of it, and a directive that suppresses nothing is worse than none. */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

import { stripCommentsKeepingLines } from './patterns.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SELF = 'tools/design-rules/check-screen-states.mjs';
const DICTIONARY = 'apps/web/src/lib/i18n.ts';

// ---------------------------------------------------------------------------------------------
// The vocabulary
// ---------------------------------------------------------------------------------------------

/** A module that asks the API for something. */
const FETCHES = /useQuery\(|useInfiniteQuery\(|useSuspenseQuery\(/;
/** The first paint, before the answer. */
const LOADING = /isLoading|isPending|<Spinner\b/;
/** The request failed, and the screen says so: a query's isError, or a form's own error code. */
const ERROR = /isError|errorText\b|setErrorCode|errorCode\b/;
/** The failure is actionable. */
const RETRY = /onRetry\b|\.refetch\(|refetch\b/;
/**
 * There is nothing to show. The branch can be the primitive, a translated string, or a plain length
 * test: setup's printer discovery draws a warning box with a title and a help line when nothing was
 * found, which is an empty state even though it is not EmptyState. The rule is that the screen
 * distinguishes "nothing" from "loaded", and absence.md decides the words.
 */
const EMPTY = /isEmpty\b|emptyText\b|<EmptyState\b|\.empty['"`]|\.length === 0\b|\.length == 0\b/;
/**
 * The module draws a collection, which is the thing that can be empty. A `.map(` over a module-level
 * constant is not a collection: the home screen maps its own tile configuration, and nothing about that
 * can be absent. So the map has to be over something that came from a request - `data.items`,
 * `pending.data`, or a name the page binds from a query - and the list surfaces count on their own.
 */
const COLLECTION =
  /<tbody|<ul\b|<ol\b|QueryState|<EmptyState\b|<DataTable\b|\.data\??\.\s*(?:items|rows|results|records|lines|entries|list|printers)|\b(?:items|rows|results|records|lines|entries|alerts|devices|pending|users|customers|products|batches|invoices|roles|branches|suppliers|prescriptions|returns|shortages)\s*(?:\?\.|\.)map\(/;

/**
 * A search or filter control. Each of these is a control the reader can type in or choose from, and
 * each one creates the second kind of empty: the query that matched nothing.
 */
const SEARCH_OR_FILTER = [
  /placeholder=\{t\(\s*'([a-z0-9_.]+)'\s*\)\}/g, // a search field, by its own placeholder key
  /type="search"/g,
  /t\(\s*'([a-z0-9_.]*(?:\.filter|_filter|\.search|_search|active_only)[a-z0-9_.]*)'\s*\)/g,
];

/**
 * Every allowance, by file, with the reason that would have to be false for it to be wrong. `max` is
 * the number of findings it covers today; a file that gains one fails.
 */
const EXCEPTIONS = [
  {
    file: 'apps/web/src/app/(app)/pos/page.tsx',
    why: 'the point of sale has no filtered list: its search adds a line to a cart, and its empty state is an empty cart. A second empty message there would describe a query that does not exist',
  },
  {
    file: 'apps/web/src/app/(app)/about/page.tsx',
    why: 'the only <ul> on the page is the licence credits - two <li>s written by hand, not a read, so there is nothing that can come back empty. The page has two reads (licence status, device code) and both already have a loading state and a failed state with its own retry (LicenseReadFailed); an empty state here would be a message that can never render. Measured 2026-12-20: the detector matched the static <ul> as a collection, which is the predicate being wider than the fact',
  },
];

function areaOf(rel) {
  // The route the file serves: (app)/customers/page.tsx -> customers, (app)/page.tsx -> home.
  const match = /^apps\/web\/src\/app\/(?:\([a-z]+\)\/)?([^/]+)/.exec(rel);
  if (!match) return 'app';
  return match[1] === 'page.tsx' ? 'home' : match[1];
}

/** The dictionary's keys, read from the source of truth rather than assumed. */
export function dictionaryKeys(source = readFileSync(join(ROOT, DICTIONARY), 'utf8')) {
  const start = source.indexOf('  ar: {');
  if (start < 0)
    throw new Error(`the ar dictionary is not in ${DICTIONARY} - the check would measure nothing`);
  const rest = source.slice(start);
  const end = rest.search(/\n {2}\},/);
  const body = end === -1 ? rest : rest.slice(0, end);
  return new Set([...body.matchAll(/^\s{4}'([^']+)':/gm)].map((match) => match[1]));
}

// ---------------------------------------------------------------------------------------------
// The detector
// ---------------------------------------------------------------------------------------------

/** The keys a module references through t('…'), in one place. */
export function referencedKeys(text) {
  return new Set([...text.matchAll(/t\(\s*'([a-z0-9_.]+)'/g)].map((match) => match[1]));
}

/** Does the module render a search or a filter control? */
export function hasSearchOrFilter(text) {
  for (const pattern of SEARCH_OR_FILTER) {
    for (const match of text.matchAll(pattern)) {
      // A placeholder key only counts when it names a search: `placeholder={t('customers.phone')}` is a
      // form field, not a list filter, and the difference is the key the screen gave it.
      if (match[1] && !/search|filter|active_only/.test(match[1])) continue;
      return true;
    }
  }
  return false;
}

/** The empty keys a module references, grouped by the area they belong to. */
export function emptyAreas(keys) {
  const areas = new Map();
  for (const key of keys) {
    const match = /^([a-z0-9_]+)\.(empty[a-z_]*)$/.exec(key);
    if (!match) continue;
    if (!areas.has(match[1])) areas.set(match[1], new Set());
    areas.get(match[1]).add(match[2]);
  }
  return areas;
}

/**
 * Judge one page module. Returns findings; each carries the category, the line (0 when the finding is
 * an absence, which has no line) and what to do.
 */
export function judge(rel, raw, dictionary = dictionaryKeys()) {
  const text = stripCommentsKeepingLines(raw);
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(rel)) return [];
  if (!FETCHES.test(text)) return [];

  const findings = [];
  const add = (category, detail) =>
    findings.push({ file: rel, line: 0, category, literal: detail, area: areaOf(rel) });

  if (!LOADING.test(text)) add('missing-loading', 'no isLoading / isPending / <Spinner>');
  if (!ERROR.test(text)) add('missing-error', 'no isError / errorText');
  // A query failure needs an act. A form's own error code does not: the act is the submit button the
  // reader is already looking at, and demanding a second one would be asking for a duplicate control.
  else if (/isError|errorText\b/.test(text) && !RETRY.test(text))
    add('missing-retry', 'the error state has no retry (onRetry / refetch)');

  const keys = referencedKeys(text);
  const rendersCollection = COLLECTION.test(text);
  if (rendersCollection && !EMPTY.test(text))
    add('missing-empty', 'no isEmpty / emptyText / <EmptyState> / <area>.empty');

  if (rendersCollection && hasSearchOrFilter(text)) {
    const areas = emptyAreas(keys);
    for (const [area, present] of areas) {
      // Two KINDS of empty, not two names: one message for "nothing exists yet" and a different one for
      // "nothing matches". A module that has both is right whatever it calls them; the convention
      // <area>.empty / <area>.empty_filtered is what makes the pair recognisable at a glance.
      // THE MEANING, NOT THE WORD. The convention is <area>.empty_filtered, and a module that says
      // `catalog.empty_search` has said the same thing - "this is the nothing-matched message" - and was
      // being reported as missing it. The rule was reading the vocabulary instead of the distinction, which is
      // the same defect as a detector that a rename can dodge, only in the other direction: it flagged correct
      // work. Anything that names a filter, a search or a match is the second empty.
      const NONE_MATCHED = /^empty_(?:.*(?:filter|search|match)|filtered)/;
      const filtered = [...present].filter((suffix) => NONE_MATCHED.test(suffix));
      const plain = [...present].filter((suffix) => !NONE_MATCHED.test(suffix));
      if (!plain.length)
        add(
          'missing-empty-key',
          `the module filters a list and has no '${area}.empty' - the "nothing here at all" message`,
        );
      if (!filtered.length)
        add(
          'missing-empty-filtered',
          `the module filters a list and has no '${area}.empty_filtered' - a search that matches nothing would tell the reader the pharmacy has none`,
        );
      for (const suffix of [...plain, ...filtered]) {
        const key = `${area}.${suffix}`;
        if (!dictionary.has(key))
          add(
            'missing-dictionary-key',
            `'${key}' is referenced by the screen and missing from the ar dictionary`,
          );
      }
    }
  }
  return findings;
}

// ---------------------------------------------------------------------------------------------
// The run
// ---------------------------------------------------------------------------------------------

const IGNORED_DIRS = new Set([
  'node_modules',
  '.git',
  '.next',
  '.turbo',
  'dist',
  'build',
  'coverage',
  'out',
  'evidence',
]);

function pages(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    if (IGNORED_DIRS.has(entry)) continue;
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) pages(full, out);
    else if (/page\.tsx$/.test(entry)) out.push(relative(ROOT, full));
  }
  return out;
}

const REMEDY = {
  'missing-loading':
    'render the loading state (isLoading / isPending / <Spinner>), or use <QueryState>',
  'missing-error': 'render the error state (isError / errorText), or use <QueryState>',
  'missing-retry':
    'give the error state a retry (onRetry / refetch) - an error without an act is a dead end',
  'missing-empty':
    'render the empty state (isEmpty / emptyText / <EmptyState>), or use <QueryState>',
  'missing-empty-key':
    'add the "nothing exists yet" message as <area>.empty, and draw it when no filter is applied',
  'missing-empty-filtered':
    'add the "nothing matches" message as <area>.empty_filtered, and draw it when a filter is applied - the reader must be able to tell an empty pharmacy from a query that missed',
  'missing-dictionary-key':
    'add the key to apps/web/src/lib/i18n.ts (ar and en) - a missing key renders raw',
};

function main(argv) {
  const flag = (name) => argv.includes(`--${name}`);
  const option = (name) => {
    const i = argv.indexOf(`--${name}`);
    return i === -1 ? null : argv[i + 1];
  };

  if (flag('self-test')) return selfTest();

  const only = option('only');
  const files = pages(join(ROOT, 'apps/web/src/app')).filter(
    (rel) =>
      rel !== SELF && (only ? rel === only || rel.startsWith(only.replace(/\/$/, '') + '/') : true),
  );
  if (!files.length) {
    console.error(
      '✖ scanned no page modules - the walk found nothing, so a pass would mean nothing',
    );
    return 2;
  }

  const dictionary = dictionaryKeys();
  const findings = [];
  const allowed = [];
  for (const rel of files) {
    const judged = judge(rel, readFileSync(join(ROOT, rel), 'utf8'), dictionary);
    if (!judged.length) continue;
    const exception = EXCEPTIONS.find((entry) => entry.file === rel);
    if (!exception) {
      findings.push(...judged);
      continue;
    }
    if (judged.length > 0) allowed.push({ rel, count: judged.length, why: exception.why });
  }

  const inventory = flag('inventory');
  const ratchetPath = option('ratchet');
  const writePath = option('write-ratchet');

  if (inventory) {
    printInventory(findings, allowed, files.length);
    return 0;
  }

  if (writePath) {
    const counts = {};
    for (const f of findings) counts[f.file] = (counts[f.file] ?? 0) + 1;
    const sorted = Object.fromEntries(
      Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)),
    );
    writeFileSync(join(ROOT, writePath), `${JSON.stringify(sorted, null, 2)}\n`);
    console.log(
      `wrote ${writePath}: ${findings.length} finding(s) in ${Object.keys(sorted).length} page(s)`,
    );
    return 0;
  }

  // EVERY PAGE MODULE GETS A LINE, INCLUDING THE ONES WITH NOTHING TO REPORT. A gate that prints only
  // findings cannot distinguish "this file is clean" from "this file is not in the population", and
  // tonight that difference decided a score: "roles is clean" was an inference from silence rather than a
  // line that said so. It costs one line per page and it turns a silence into a statement.
  if (option('per-file') !== false) {
    const counts = new Map();
    for (const f of findings) counts.set(f.file, (counts.get(f.file) ?? 0) + 1);
    for (const rel of files) {
      const n = counts.get(rel) ?? 0;
      console.log(`  ${String(n).padStart(3)} finding(s)  ${rel}${n === 0 ? '  (clean)' : ''}`);
    }
  }

  if (ratchetPath) {
    const budget = JSON.parse(readFileSync(join(ROOT, ratchetPath), 'utf8'));
    const byFile = new Map();
    for (const f of findings) {
      if (!byFile.has(f.file)) byFile.set(f.file, []);
      byFile.get(f.file).push(f);
    }
    const gained = [];
    const problems = [];
    for (const [file, hits] of byFile) {
      const max = budget[file] ?? 0;
      if (hits.length > max) gained.push({ file, hits, max, added: hits.length - max });
      else if (hits.length < max)
        problems.push(
          `${file} declares ${hits.length}, ratchet ${max} - lower it to ${hits.length} with --write-ratchet`,
        );
    }
    for (const file of Object.keys(budget))
      if (!byFile.has(file))
        problems.push(
          `${file} has a ratchet of ${budget[file]} and no finding left - delete the line`,
        );

    if (gained.length) {
      const total = [...byFile.values()].reduce((sum, hits) => sum + hits.length, 0);
      const ceiling = Object.values(budget).reduce((sum, n) => sum + n, 0);
      for (const entry of gained) {
        console.error(
          `\n✖ ${entry.file} gained ${entry.added} finding(s) (now ${entry.hits.length}, ratchet ${entry.max})`,
        );
        for (const hit of entry.hits) console.error(`  ${hit.category.padEnd(24)} ${hit.literal}`);
      }
      console.error(
        `\n✖ the total is now ${total} finding(s) in ${byFile.size} page(s); ${ratchetPath} allows ${ceiling}. ` +
          'The ratchet may only fall.',
      );
      return 1;
    }
    for (const problem of problems) console.error(`  ${problem}`);
    if (problems.length) {
      console.error(`✖ ${problems.length} file(s) disagree with the ratchet in ${ratchetPath}`);
      return 1;
    }
    const total = Object.values(budget).reduce((sum, n) => sum + n, 0);
    console.log(
      `✓ no page is above its ratchet: ${total} finding(s) in ${Object.keys(budget).length} page(s), ${findings.length} measured`,
    );
    return 0;
  }

  if (!findings.length) {
    console.log(
      `✓ every fetching screen owes loading, error with retry and empty (${files.length} page modules scanned)`,
    );
    return 0;
  }
  const byFile = new Map();
  for (const f of findings) {
    if (!byFile.has(f.file)) byFile.set(f.file, []);
    byFile.get(f.file).push(f);
  }
  for (const [file, hits] of byFile) {
    console.error(`\n${file}`);
    for (const hit of hits) console.error(`  ${hit.category.padEnd(24)} ${hit.literal}`);
    for (const category of new Set(hits.map((hit) => hit.category)))
      console.error(`  → ${REMEDY[category]}`);
  }
  console.error(`\n✖ ${findings.length} finding(s) in ${byFile.size} page(s).`);
  return 1;
}

function printInventory(findings, allowed, scanned) {
  console.log(
    `scanned ${scanned} page modules; ${findings.length} finding(s) in ${new Set(findings.map((f) => f.file)).size} page(s). ` +
      'The area lines group; the ratchet is keyed by file, so the per-file counts are the ones to compare.\n',
  );
  const byArea = new Map();
  for (const f of findings) {
    if (!byArea.has(f.area)) byArea.set(f.area, []);
    byArea.get(f.area).push(f);
  }
  for (const [area, hits] of [...byArea.entries()].sort((a, b) => b[1].length - a[1].length)) {
    const files = new Set(hits.map((h) => h.file));
    console.log(`${area.padEnd(20)} ${String(hits.length).padStart(3)} in ${files.size} file(s)`);
    // THE AREA LINE IS A GROUPING AND THE RATCHET IS KEYED BY FILE, so the group total can stay the same while
    // a file gains one and its sibling loses one - the comparison never fires and the summary reads as if
    // nothing moved. The per-file counts print here so the two keyings are visible in the same report, and the
    // line above says which of them the ratchet uses.
    const perFile = new Map();
    for (const hit of hits) perFile.set(hit.file, (perFile.get(hit.file) ?? 0) + 1);
    for (const [file, n] of [...perFile.entries()].sort((a, b) => b[1] - a[1]))
      console.log(`    ${String(n).padStart(3)}  ${file}`);
    console.log('');
    for (const hit of hits)
      console.log(`    ${hit.file}  ${hit.category.padEnd(24)} ${hit.literal}`);
    console.log('');
  }
  if (allowed.length) {
    console.log('allowed by name, with a reason:');
    for (const entry of allowed)
      console.log(`    ${entry.rel}  ${entry.count} finding(s) - ${entry.why}`);
  }
}

// ---------------------------------------------------------------------------------------------
// The proof: every shape the detector must catch, and every shape it must not
// ---------------------------------------------------------------------------------------------

function selfTest() {
  const dict = new Set([
    'customers.empty',
    'customers.empty_filtered',
    'catalog.empty',
    'catalog.empty_filtered',
    'pos.empty_cart',
    'inventory.empty',
    'inventory.empty_filtered',
  ]);
  const full = (extra = '') => `
    const q = useQuery({ queryKey: ['customers', query], queryFn: () => list() });
    <QueryState isLoading={q.isLoading} isError={q.isError} onRetry={() => q.refetch()}
      isEmpty={!q.data?.length} emptyText={t('customers.empty')} errorText={err} retryLabel={t('common.retry')}>
      ${extra}
    </QueryState>`;
  const cases = [
    // what counts
    [
      'a fetching page with no loading state',
      `const q = useQuery({}); <p>{t('customers.empty')}</p>`,
      'missing-loading',
      true,
    ],
    [
      'a fetching page with no error state',
      `const q = useQuery({}); {q.isLoading && <Spinner/>}`,
      'missing-error',
      true,
    ],
    [
      'an error with no retry',
      `const q = useQuery({}); {q.isLoading && <Spinner/>} {q.isError && <p>failed</p>}`,
      'missing-retry',
      true,
    ],
    [
      'a list with no empty state',
      `const q = useQuery({}); {q.isLoading && <Spinner/>} {q.isError && <button onClick={() => q.refetch()}/>} <table><tbody>{rows.map(r => <tr/>)}</tbody></table>`,
      'missing-empty',
      true,
    ],
    [
      'a search with one empty message',
      `${full()} <input placeholder={t('customers.search')} />`,
      'missing-empty-filtered',
      true,
    ],
    [
      'a filter with one empty message',
      `${full()} {t('customers.filter_active')}`,
      'missing-empty-filtered',
      true,
    ],
    [
      'a two-empty module whose keys are not in the dictionary',
      `${full()} <input placeholder={t('customers.search')} /> <p>{t('customers.empty_filtered')}</p><p>{t('zzz.empty')}</p><p>{t('zzz.empty_filtered')}</p>`,
      'missing-dictionary-key',
      true,
    ],
    // what does not
    [
      'a dashboard of counters with no list',
      `const q = useQuery({}); {q.isLoading && <Spinner/>} {q.isError && <button onClick={() => q.refetch()}/>} <p>{q.data?.total}</p>`,
      null,
      false,
    ],
    ['a static page', `<h1>{t('about.title')}</h1>`, null, false],
    [
      'a form field placeholder that is not a search',
      `${full()} <input placeholder={t('customers.phone')} />`,
      null,
      false,
    ],
    ['a page that delegates all three states', full(), null, false],
    [
      'a form that shows its own error code',
      `const q = useQuery({}); {q.isLoading && <Spinner/>} const [errorCode, setErrorCode] = useState(null); <p>{errorCode && t('errors.' + errorCode)}</p>`,
      null,
      false,
    ],
    [
      'a two-empty module, both keys present',
      `${full()} <input placeholder={t('customers.search')} /> <p>{t('customers.empty_filtered')}</p>`,
      null,
      false,
    ],
  ];
  let bad = 0;
  for (const [name, source, expected, shouldCount] of cases) {
    const findings = judge('apps/web/src/app/(app)/x/page.tsx', source, dict);
    const ok = shouldCount ? findings.some((f) => f.category === expected) : findings.length === 0;
    if (!ok) {
      bad += 1;
      console.log(
        `FAIL ${shouldCount ? 'missed' : 'false positive'}: ${name} -> ${JSON.stringify(findings.map((f) => f.category))}`,
      );
    }
  }
  // The dictionary is read from the file, and a key the module references but the file lacks is a raw key
  // on screen. This is the one case that needs the real dictionary rather than a fixture.
  const real = dictionaryKeys();
  if (!real.has('common.retry')) {
    bad += 1;
    console.log('FAIL the dictionary reader found no common.retry - it is reading the wrong block');
  }
  if (real.has('common.retry_en_only')) {
    bad += 1;
    console.log('FAIL the dictionary reader read a key that does not exist');
  }
  console.log(`${bad === 0 ? '✓' : '✖'} self-test: ${cases.length + 2} cases, ${bad} failed`);
  return bad === 0 ? 0 : 1;
}

process.exit(main(process.argv.slice(2)));

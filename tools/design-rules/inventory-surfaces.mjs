#!/usr/bin/env node
/**
 * FOUR POPULATIONS, ONE RUN, FOR A HUMAN TO REVIEW - not a gate.
 *
 * Each of these is a list nobody has printed: what hides at a breakpoint, which dialogs the harness can open, which
 * states exist, and which write routes the app calls. They are printed together because they are the same kind of
 * question - how many of X are there, and how many has anyone looked at - and because four separate runs produce
 * four separate readings that cannot be compared.
 *
 * IT DOES NOT FAIL. A population with no gate is still worth printing: the numbers decide whether a gate is worth
 * writing, and a count with a list under it can be argued with in a way a verdict cannot.
 *
 * Usage: node tools/design-rules/inventory-surfaces.mjs [--json]
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const WEB = join(ROOT, 'apps/web');

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry === 'node_modules' || entry === '.next') continue;
      walk(full, out);
    } else if (/\.(tsx?|mjs)$/.test(entry) && !/\.test\.(tsx?|ts)$/.test(entry)) out.push(full);
  }
  return out;
}

const appFiles = walk(join(WEB, 'src'));

/* 1. RESPONSIVE HIDES ------------------------------------------------------------------------------- */
// A class that removes an element at one breakpoint. The question a human reviews is not "how many" but "is each of
// these a control a person needs, and does the other width carry it somewhere else".
const HIDE = /\b(hidden|max-sm:hidden|sm:hidden|md:hidden|lg:hidden)\b/g;
const hides = [];
for (const file of appFiles) {
  const text = readFileSync(file, 'utf8');
  const lines = text.split('\n');
  lines.forEach((line, i) => {
    if (!/className=/.test(line)) return;
    const found = [...line.matchAll(HIDE)].filter(() => !/^\s*\*/.test(line));
    if (!found.length) return;
    hides.push({
      file: relative(ROOT, file),
      line: i + 1,
      classes: [...new Set(found.map((m) => m[1]))].join(' '),
      text: line.trim().slice(0, 120),
    });
  });
}
const byFile = {};
for (const h of hides) byFile[h.file] = (byFile[h.file] ?? 0) + 1;

/* 2. DIALOGS: CALL SITES VERSUS DECLARED ------------------------------------------------------------ */
const declaredDialogs = JSON.parse(readFileSync(join(WEB, 'harness/dialogs.json'), 'utf8')).dialogs;
let callSites = 0;
const dialogFiles = {};
for (const file of walk(join(WEB, 'src'))) {
  if (!file.endsWith('.tsx')) continue;
  const n = (readFileSync(file, 'utf8').match(/<Modal\b|<ConfirmDialog\b/g) ?? []).length;
  if (n) {
    callSites += n;
    dialogFiles[relative(ROOT, file)] = n;
  }
}

/* 3. STATES THE HARNESS DECLARES -------------------------------------------------------------------- */
const statesSource = readFileSync(join(WEB, 'harness/states.mjs'), 'utf8');
const states = [...statesSource.matchAll(/^\s{2}'([\w./-]+)':\s*\{/gm)].map((m) => m[1]);
const pages = [
  ...new Set([...statesSource.matchAll(/^\s{4}page:\s*'([^']+)'/gm)].map((m) => m[1])),
];
const openValues = [
  ...new Set(
    [
      ...readFileSync(join(WEB, 'harness/entry.tsx'), 'utf8').matchAll(
        /params\.get\('open'\) === '([^']+)'/g,
      ),
    ].map((m) => m[1]),
  ),
];

/* 4. WRITE ROUTES THE APP CALLS --------------------------------------------------------------------- */
// A WRITE IS A `method:` ON A REQUEST, NOT A TYPED apiFetch. The first version required the generic parameter and the
// method on the same line as the path, and reported 60 writes where the tree has 132 - a count that was true about a
// narrower population than the sentence around it implied. This counts the method where it is written.
const writes = [];
for (const file of appFiles) {
  const text = readFileSync(file, 'utf8');
  for (const m of text.matchAll(/method:\s*'(POST|PATCH|PUT|DELETE)'/g)) {
    const before = text.slice(Math.max(0, m.index - 400), m.index);
    const path =
      [...before.matchAll(/['`](\/[\w\-./{}$:]+)['`]/g)].pop()?.[1] ??
      '(path not on the same call)';
    writes.push({ path, method: m[1], file: relative(ROOT, file) });
  }
}
const byMethod = writes.reduce((acc, w) => ({ ...acc, [w.method]: (acc[w.method] ?? 0) + 1 }), {});

const report = {
  responsiveHides: {
    total: hides.length,
    files: Object.keys(byFile).length,
    byFile,
    sample: hides.slice(0, 40),
  },
  dialogs: {
    callSites,
    files: Object.keys(dialogFiles).length,
    declared: declaredDialogs.length,
    declaredNames: declaredDialogs.map((d) => d.name),
    byFile: dialogFiles,
  },
  states: {
    declared: states.length,
    names: states,
    pages,
    openValues: openValues.length,
    openValueNames: openValues,
  },
  writeRoutes: { total: writes.length, byMethod, paths: [...new Set(writes.map((w) => w.path))] },
};

if (process.argv.includes('--json')) {
  console.log(JSON.stringify(report, null, 2));
  process.exit(0);
}

console.log(
  `INVENTORY, not a gate. Tree: ${process.env.GIT_TIP ?? '(see git log)'}. Nothing here fails.\n`,
);
console.log(
  `1. RESPONSIVE HIDES           ${hides.length} class(es) in ${Object.keys(byFile).length} file(s)`,
);
for (const [file, n] of Object.entries(byFile)
  .sort((a, b) => b[1] - a[1])
  .slice(0, 12))
  console.log(`     ${String(n).padStart(3)}  ${file}`);
console.log(
  `\n2. DIALOGS                    ${callSites} call site(s) in ${Object.keys(dialogFiles).length} file(s); ${declaredDialogs.length} declared in harness/dialogs.json`,
);
console.log(`     declared: ${declaredDialogs.map((d) => d.name).join(', ')}`);
console.log(
  `     so ${callSites - declaredDialogs.length} call site(s) have no harness state that opens them`,
);
console.log(
  `\n3. STATES                     ${states.length} declared over ${pages.length} page(s); ${openValues.length} open= value(s) in entry.tsx`,
);
console.log(`     pages: ${pages.join(', ')}`);
console.log(
  `\n4. WRITE ROUTES               ${writes.length} call(s): ${Object.entries(byMethod)
    .map(([k, v]) => `${v} ${k}`)
    .join(', ')}`,
);
console.log(`     distinct paths: ${report.writeRoutes.paths.length}`);

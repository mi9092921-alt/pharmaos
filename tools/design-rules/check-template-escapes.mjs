#!/usr/bin/env node
/**
 * A backslash inside a template literal is not a regex escape - it is the character after it.
 *
 * On 2026-12-18 three checks were found sending `/\s+/` to the page from inside a template literal.
 * The page received `/s+/`, so:
 *   - the bidi sweep collapsed runs of the LETTER s in the token excerpt it printed with every finding;
 *   - the same sweep split class names on the letter s, so the sample beside each finding was wrong;
 *   - a state assertion compared badge text with its spaces collapsed on the letter s.
 * All three had been reporting on a string nobody had read. The fixes were three lines; this is the
 * sweep that says whether there are others, and it is a parser rather than a text scan because a text
 * scan is fooled by a backtick inside a regex character class and by a backtick in a comment.
 *
 * THE QUESTION: for every template literal in every .mjs and .js under the harness, the scripts and
 * the design-rules tools, is there a backslash that is not itself escaped, followed by a character a
 * regex would treat as a class? If so the author wrote a regex that is not a regex.
 *
 * USAGE
 *   node tools/design-rules/check-template-escapes.mjs              the rule: exit 1 on any hit
 *   node tools/design-rules/check-template-escapes.mjs --self-test  both directions, on synthetic source
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const ROOT = resolve(fileURLToPath(new URL('../..', import.meta.url)));
// espree is eslint's parser and not a declared dependency of this package, so it is found where pnpm
// put it rather than by name. A gate that cannot parse must say so instead of passing on nothing: the
// run below exits 2 with UNREAD when no parser is available, and the runner counts a non-zero exit as
// red, which is the only honest outcome for a sweep that did not read the files.
function loadParser() {
  try {
    return require('espree');
  } catch {
    /* fall through to the pnpm store */
  }
  const store = join(ROOT, 'node_modules/.pnpm');
  let found = null;
  try {
    for (const entry of readdirSync(store)) {
      if (!entry.startsWith('espree@')) continue;
      const candidate = join(store, entry, 'node_modules/espree/dist/espree.cjs');
      try {
        statSync(candidate);
        found = candidate;
        break;
      } catch {
        /* keep looking */
      }
    }
  } catch {
    /* no store */
  }
  if (!found) {
    console.error(
      'template-escapes: no parser available (espree not found) - this sweep cannot run, and a sweep that cannot run is not green',
    );
    process.exit(2);
  }
  return require(found);
}
const { parse } = loadParser();
const ROOTS = ['apps/web/harness', 'apps/web/scripts', 'tools'];
// A single backslash (not preceded by another) before one of these is a regex escape written where
// it is a literal character. `\n`, `\t` and the like are real template escapes and are not listed.
const SINGLE = /(?<!\\)\\[sdwbrSDWBR.\-/+*?(){}[\]|^$]/g;

/** Every offending escape in one source string, with its line. */
export function escapesIn(source) {
  const ast = parse(source, { ecmaVersion: 'latest', sourceType: 'module', loc: true });
  const out = [];
  const visit = (node) => {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) {
      for (const n of node) visit(n);
      return;
    }
    if (node.type === 'TemplateElement' && node.value && typeof node.value.raw === 'string') {
      SINGLE.lastIndex = 0;
      let m;
      while ((m = SINGLE.exec(node.value.raw)) !== null)
        out.push({ line: node.loc.start.line, escape: m[0] });
    }
    for (const [key, value] of Object.entries(node)) {
      if (key === 'loc' || key === 'range' || key === 'parent') continue;
      visit(value);
    }
  };
  visit(ast);
  return out;
}

if (process.argv.includes('--self-test')) {
  // Both directions on synthetic source: a single escape fires, a doubled one is spared, and a regex
  // in ordinary code (not a template) is not this rule's business.
  const cases = [
    ['const a = `x.replace(/\\s+/g, "")`;', 1],
    ['const b = `x.replace(/\\\\s+/g, "")`;', 0],
    ['const c = "x".replace(/\\s+/g, "");', 0],
    ['const d = `plain ${/\\s+/.test(y)}`;', 0],
    ['const e = `a\\tb`;', 0],
  ].map(([src, expected]) => {
    let got;
    try {
      got = escapesIn(src).length;
    } catch {
      got = -1;
    }
    return { src, expected, got };
  });
  for (const c of cases)
    console.log(
      `  ${c.got === c.expected ? 'ok  ' : 'FAIL'} expected ${c.expected}, got ${c.got}: ${c.src}`,
    );
  const ok = cases.every((c) => c.got === c.expected);
  console.log(ok ? 'self-test: both directions pass' : 'self-test: FAILED');
  process.exit(ok ? 0 : 1);
}

const files = [];
const walk = (dir) => {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      if (entry !== 'node_modules' && !entry.startsWith('.')) walk(full);
    } else if (/\.(mjs|js)$/.test(entry)) files.push(full);
  }
};
for (const r of ROOTS) walk(join(ROOT, r));
if (files.length === 0) {
  console.log(
    'FAIL: the walk found no .mjs/.js under either root - a glob that stopped matching is not a clean tree',
  );
  process.exit(1);
}

const findings = [];
let unread = 0;
for (const file of files) {
  const rel = relative(ROOT, file);
  try {
    for (const hit of escapesIn(readFileSync(file, 'utf8')))
      findings.push(`${rel}:${hit.line}  ${hit.escape}`);
  } catch (error) {
    unread += 1;
    console.log(
      `  UNREAD ${rel}: ${String(error.message).slice(0, 90)} - a file this sweep could not parse is a file it did not read`,
    );
  }
}
if (findings.length > 0) {
  console.log('a regex written inside a template literal, where the backslash is the character:');
  for (const f of findings) console.log(`  ${f}`);
  console.log(
    `\n${findings.length} site(s) in ${files.length} files (${unread} unread). Double the backslash.`,
  );
  process.exit(1);
}
console.log(
  `template-escapes: ${files.length} files read, ${unread} unread, no regex escape written inside a template literal`,
);

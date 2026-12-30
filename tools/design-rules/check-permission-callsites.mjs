#!/usr/bin/env node
/**
 * A PERMISSION CODE AT A CALL SITE MUST EXIST IN THE REGISTRY.
 *
 * WHY THIS EXISTS. The registry in packages/shared/src/permissions.ts is the single source of truth for
 * what a code means, and the seeder writes the roles table from it. A call site that asks for a code the
 * registry does not declare is therefore asking a question with no answer: the database has no row for it,
 * so the check either passes for everyone or for nobody depending on how the lookup fails - and neither is
 * what the line says. Nothing scanned the call sites, so a typo in one was a permission that silently
 * stopped being a permission.
 *
 * WHAT IT READS. The registry's own keys, and every call site that names a code as a STRING LITERAL:
 * require_permission(...) in the API, hasPermission(...) / requirePermission(...) / usePermission(...) in
 * the web. An argument that is not a literal is counted and printed as unreadable rather than guessed at,
 * because a check that infers a code from an expression is a compiler with its own way of being wrong.
 *
 * MEASURED on 23 Dec 2026 before it was wired: 66 registry codes, 62 distinct codes at call sites, 0
 * unknown - so it is green by construction on this tree and only catches the future, which is the point.
 *
 * USAGE
 *   node tools/design-rules/check-permission-callsites.mjs [--plant] [--json]
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, '../..');
const args = process.argv.slice(2);
const flag = (name) => args.includes(`--${name}`);

const REGISTRY = join(REPO, 'packages/shared/src/permissions.ts');
const CALLERS = ['apps/api/src', 'apps/web/src', 'packages/shared/src'];
/** The names a permission code is asked for through. */
const CALLS =
  /\b(require_permission|hasPermission|requirePermission|usePermission|has_permission)\s*\(\s*(['"])([^'"]*)\2/g;
const CALL_ANY =
  /\b(require_permission|hasPermission|requirePermission|usePermission|has_permission)\s*\(/g;

const source = readFileSync(REGISTRY, 'utf8');
const start = source.indexOf('export const PERMISSIONS');
if (start === -1) {
  console.error('check-permission-callsites: FAIL - no `export const PERMISSIONS` in the registry');
  process.exit(2);
}
const body = source.slice(start);
const end = body.indexOf('\n};');
if (end === -1) {
  console.error('check-permission-callsites: FAIL - the PERMISSIONS object has no closing brace');
  process.exit(2);
}
const registry = new Set(
  [...body.slice(0, end).matchAll(/^\s*'([^']+)':/gm)].map((match) => match[1]),
);
if (registry.size === 0) {
  console.error(
    'check-permission-callsites: FAIL - the registry declares no code, so nothing can be checked',
  );
  process.exit(2);
}

function walk(dir, out = []) {
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return out;
  }
  for (const name of entries) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      if (name === 'node_modules' || name === '.next' || name === '__pycache__' || name === 'dist')
        continue;
      walk(full, out);
    } else if (
      /\.(ts|tsx|py)$/.test(name) &&
      !/\.test\.(ts|tsx)$/.test(name) &&
      !/^test_/.test(name)
    ) {
      out.push(full);
    }
  }
  return out;
}

const files = CALLERS.flatMap((dir) => walk(join(REPO, dir)));
if (files.length === 0) {
  console.error(
    'check-permission-callsites: FAIL - no source file was walked, so this run measured nothing',
  );
  process.exit(2);
}

const sites = [];
const unreadable = [];
for (const file of files) {
  const text = readFileSync(file, 'utf8');
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!CALL_ANY.test(line)) continue;
    CALL_ANY.lastIndex = 0;
    const literals = [...line.matchAll(CALLS)];
    if (literals.length === 0) {
      unreadable.push({
        file: file.slice(REPO.length + 1),
        line: i + 1,
        text: line.trim().slice(0, 90),
      });
      continue;
    }
    for (const match of literals)
      sites.push({
        file: file.slice(REPO.length + 1),
        line: i + 1,
        name: match[1],
        code: match[3],
      });
  }
}

// A PLANT IS A CALL SITE WITH A CODE THAT CANNOT EXIST. --plant adds one in memory and requires the
// unknown list to contain it, so the zero below is a verdict about the tree rather than a detector that
// read nothing.
if (flag('plant'))
  sites.push({
    file: '(plant)',
    line: 0,
    name: 'require_permission',
    code: 'planted.nonexistent.code',
  });

const unknown = sites.filter((site) => !registry.has(site.code));
const distinct = new Set(sites.map((site) => site.code));

console.log(
  `permission callsites: ${registry.size} registry code(s), ${sites.length} call site(s) over ${files.length} file(s), ` +
    `${distinct.size} distinct code(s) at call sites, ${unknown.length} unknown, ${unreadable.length} unreadable argument(s)`,
);
if (unknown.length > 0) {
  console.error(
    'check-permission-callsites: a call site asks for a code the registry does not declare:',
  );
  for (const site of unknown)
    console.error(`  ${site.file}:${site.line}  ${site.name}('${site.code}')`);
  console.error(
    '\nA code the registry does not declare has no roles row, so the check passes for everyone or nobody depending on how the lookup fails - and neither is what the line says.',
  );
  process.exit(1);
}
if (flag('plant')) {
  console.error(
    'check-permission-callsites: the plant was NOT caught - a fabricated code was accepted, so this gate cannot fail',
  );
  process.exit(1);
}
console.log(
  `✓ every permission code at a call site is declared in the registry` +
    (flag('plant') ? '' : ' (no plant in this invocation)'),
);

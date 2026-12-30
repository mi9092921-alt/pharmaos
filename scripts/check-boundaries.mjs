/**
 * Automated Monorepo Boundary Guard (check:boundaries).
 *
 * Enforces clean dependency direction across workspace packages:
 *   1. `packages/shared/src` must remain framework-agnostic (no react, next,
 *      electron, @pharmaos/ui, @pharmaos/db, or apps/* imports).
 *   2. `packages/ui/src` must not import from `apps/*`, `@pharmaos/db`, or `next/*`.
 *   3. `apps/web/src` must not import from `electron`, `apps/desktop`, or `apps/api`.
 *
 * Run via: `pnpm check:boundaries`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..');

const problems = [];

function walk(dir, exts, out = []) {
  if (!statSync(dir, { throwIfNoEntry: false })) return out;
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (entry === 'node_modules' || entry === '.next' || entry === 'dist' || entry === '.turbo') {
      continue;
    }
    const st = statSync(full);
    if (st.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

function stripComments(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');
}

const IMPORT_RE = /(?:import\s+(?:[\s\S]*?\s+from\s+)?|require\s*\(\s*)['"]([^'"]+)['"]/g;

const RULES = [
  {
    dir: path.join(repoRoot, 'packages/shared/src'),
    label: 'packages/shared',
    forbidden: [
      { re: /^react(?:$|\/)/, reason: 'packages/shared must be framework-agnostic (no React)' },
      { re: /^next(?:$|\/)/, reason: 'packages/shared must be framework-agnostic (no Next.js)' },
      { re: /^electron(?:$|\/)/, reason: 'packages/shared must not import electron' },
      { re: /^@pharmaos\/(?:ui|db)(?:$|\/)/, reason: 'packages/shared is a leaf package' },
      { re: /apps\//, reason: 'packages/shared must not import from apps/*' },
    ],
  },
  {
    dir: path.join(repoRoot, 'packages/ui/src'),
    label: 'packages/ui',
    forbidden: [
      { re: /^next(?:$|\/)/, reason: 'packages/ui must stay Next-agnostic' },
      { re: /^electron(?:$|\/)/, reason: 'packages/ui must not import electron' },
      { re: /^@pharmaos\/db(?:$|\/)/, reason: 'packages/ui must not depend on @pharmaos/db' },
      { re: /apps\//, reason: 'packages/ui must not import from apps/*' },
    ],
  },
  {
    dir: path.join(repoRoot, 'apps/web/src'),
    label: 'apps/web',
    forbidden: [
      { re: /^electron(?:$|\/)/, reason: 'apps/web must not import electron directly' },
      { re: /apps\/(?:desktop|api)\//, reason: 'apps/web must not cross-import other apps' },
    ],
  },
];

for (const rule of RULES) {
  for (const file of walk(rule.dir, ['.ts', '.tsx'])) {
    const r = rel(file);
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      for (const m of lines[i].matchAll(IMPORT_RE)) {
        const spec = m[1];
        for (const f of rule.forbidden) {
          if (f.re.test(spec)) {
            problems.push(`[Boundary] ${r}:${i + 1} imports "${spec}" — ${f.reason}`);
          }
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Boundary guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Boundary guard OK — all workspace import boundaries respected');

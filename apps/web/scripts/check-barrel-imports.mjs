/**
 * Automated Barrel & Boundary Imports Guard (check:imports).
 *
 * Prevents:
 *   1. Non-React wildcard namespace imports (`import * as X from ...`) that
 *      defeat tree-shaking.
 *   2. Test-only imports (`vitest`, `@testing-library/*`, `*.test`, `*.spec`)
 *      inside production source files.
 *   3. `packages/ui/src` importing from `apps/web` or `@/`.
 *
 * Run via: `pnpm check:imports` or `pnpm --filter @pharmaos/web check:imports`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');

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

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

const WILDCARD_IMPORT_RE = /^\s*import\s+\*\s+as\s+([A-Za-z0-9_$]+)\s+from\s+['"]([^'"]+)['"]/;
const TEST_IMPORT_RE = /from\s+['"](?:vitest|@testing-library\/[^'"]+|[^'"]*\.(?:test|spec))['"]/;
const UI_APP_IMPORT_RE = /from\s+['"](?:@\/|.*apps\/web)/;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  const isUiPkg = dir.includes(`packages${path.sep}ui`);
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      const wm = WILDCARD_IMPORT_RE.exec(line);
      if (wm && wm[2] !== 'react') {
        problems.push(
          `${r}:${i + 1}: Wildcard import (* as ${wm[1]} from '${wm[2]}') hurts tree-shaking; use named imports`,
        );
      }

      if (TEST_IMPORT_RE.test(line)) {
        problems.push(`${r}:${i + 1}: Test-only import is forbidden in production source`);
      }

      if (isUiPkg && UI_APP_IMPORT_RE.test(line)) {
        problems.push(`${r}:${i + 1}: packages/ui must not import from apps/web or @/`);
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-imports] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-imports] OK — imports and package boundaries are clean.');

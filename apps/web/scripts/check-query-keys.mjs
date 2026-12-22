/**
 * Automated React Query Key Guard (check:query-keys).
 *
 * Prevents cache-invalidation bugs across `apps/web/src`:
 *   1. `queryKey` must be a non-empty array literal or identifier (never a bare
 *      string/number or empty `[]`).
 *   2. `invalidateQueries()` must never be called with empty arguments `()` or
 *      `({})`, which wipes the entire React Query cache.
 *
 * Run via: `pnpm check:query-keys` or `pnpm --filter @pharmaos/web check:query-keys`.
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

const webDir = path.join(repoRoot, 'apps/web/src');

for (const file of walk(webDir, ['.ts', '.tsx'])) {
  if (isTestFile(file)) continue;
  const r = rel(file);
  const lines = stripComments(readFileSync(file, 'utf8')).split('\n');

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];

    if (/\bqueryKey\s*:\s*['"`\d]/.test(line) || /\bqueryKey\s*:\s*\[\s*\]/.test(line)) {
      problems.push(
        `[Invalid queryKey] ${r}:${i + 1} uses a bare scalar or empty [] queryKey — always pass a non-empty array`,
      );
    }

    if (/\.invalidateQueries\(\s*(?:\{\s*\})?\s*\)/.test(line)) {
      problems.push(
        `[Blanket Cache Wipe] ${r}:${i + 1} calls invalidateQueries() without a queryKey filter`,
      );
    }
  }
}

if (problems.length > 0) {
  console.error(`Query Keys guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Query Keys guard OK — all queryKeys are non-empty arrays and no blanket cache wipes');

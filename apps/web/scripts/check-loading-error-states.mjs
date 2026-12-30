/**
 * Automated Loading & Error State Guard (check:loading-states).
 *
 * Ensures every operational page under `apps/web/src/app/(app)` that fetches
 * data with `useQuery` handles loading or error states explicitly (e.g.
 * `isLoading`, `isPending`, `isFetching`, `isError`, `error`, `Spinner`, or
 * `Skeleton`) rather than silently rendering incomplete UI.
 *
 * Run via: `pnpm check:loading-states` or `pnpm --filter @pharmaos/web check:loading-states`.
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

const appDir = path.join(repoRoot, 'apps/web/src/app/(app)');
const STATE_HANDLERS_RE =
  /\b(?:isLoading|isPending|isFetching|isError|status\s*===|<Spinner|<Skeleton|EmptyState)\b/;

for (const file of walk(appDir, ['page.tsx'])) {
  const r = rel(file);
  const text = stripComments(readFileSync(file, 'utf8'));

  if (/\buseQuery\s*\(/.test(text) && !STATE_HANDLERS_RE.test(text)) {
    problems.push(
      `[Missing Query State UI] ${r} calls useQuery() without checking isLoading/isPending/isError or rendering Spinner/Skeleton`,
    );
  }
}

if (problems.length > 0) {
  console.error(`Loading & Error State guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Loading & Error State guard OK — all queried app pages handle loading/error states');

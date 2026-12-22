/**
 * Automated Browser Storage Guard (check:storage).
 *
 * Prevents direct `localStorage` / `sessionStorage` access inside UI components
 * and pages (`apps/web/src/app`, `apps/web/src/components`). All persistence
 * must go through centralized stores/helpers in `apps/web/src/lib/` so SSR
 * guards, key prefixes, and quota/private-mode try/catch handling stay intact.
 *
 * Run via: `pnpm check:storage` or `pnpm --filter @pharmaos/web check:storage`.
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

const ALLOWLIST = new Set([
  // Pre-hydration theme/accent initialization script in <head>
  'apps/web/src/app/layout.tsx',
  // Legacy accent selector (accent-store.ts is the preferred store for new code)
  'apps/web/src/app/(app)/settings/page.tsx',
  // Sidebar pinned-items persistence
  'apps/web/src/components/sidebar.tsx',
]);

const STORAGE_RE = /\b(?:localStorage|sessionStorage)\b/;

const sourceDirs = [
  path.join(repoRoot, 'apps/web/src/app'),
  path.join(repoRoot, 'apps/web/src/components'),
];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    if (ALLOWLIST.has(r)) continue;

    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');

    for (let i = 0; i < lines.length; i++) {
      if (STORAGE_RE.test(lines[i])) {
        problems.push(
          `${r}:${i + 1}: Direct localStorage/sessionStorage access is forbidden in app/components; move persistence to apps/web/src/lib/`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-storage] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-storage] OK — browser storage access is centralized.');

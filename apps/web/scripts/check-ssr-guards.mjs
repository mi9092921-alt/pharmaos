/**
 * Automated SSR Safety Guard (check:ssr).
 *
 * Prevents top-level (module-scope) `window.`, `document.`, or `navigator.`
 * reads/calls outside `typeof ... !== 'undefined'` guards, which crash
 * Next.js server rendering and static prerendering.
 *
 * Run via: `pnpm check:ssr` or `pnpm --filter @pharmaos/web check:ssr`.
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
  // Defines THEME_INIT_SCRIPT string literal for pre-hydration <script>
  'apps/web/src/app/layout.tsx',
]);

const BROWSER_GLOBAL_RE = /\b(window|document|navigator)\.[a-zA-Z_$]/;
const TYPEOF_GUARD_RE = /typeof\s+(?:window|document|navigator)\s*!==\s*['"]undefined['"]/;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    if (ALLOWLIST.has(r)) continue;
    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');

    let braceDepth = 0;
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      // Only inspect module-scope (braceDepth === 0) statements
      if (braceDepth === 0 && BROWSER_GLOBAL_RE.test(line) && !TYPEOF_GUARD_RE.test(line)) {
        // Ignore type-only lines
        if (!/^\s*(?:type|interface|import)\b/.test(line)) {
          problems.push(
            `${r}:${i + 1}: Module-scope browser global access without typeof !== 'undefined' guard`,
          );
        }
      }
      for (const ch of line) {
        if (ch === '{') braceDepth++;
        else if (ch === '}') braceDepth = Math.max(0, braceDepth - 1);
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-ssr] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-ssr] OK — no unguarded module-scope browser globals.');

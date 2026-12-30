/**
 * Automated Web Console Log Guard (check:web-logs).
 *
 * Prevents leftover `console.log(...)` and `console.debug(...)` calls in
 * `apps/web/src` and `packages/ui/src`. `console.warn` and `console.error`
 * remain allowed for genuine runtime warnings/errors.
 *
 * Run via: `pnpm check:web-logs` or `pnpm --filter @pharmaos/web check:web-logs`.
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

const CONSOLE_DEBUG_RE = /\bconsole\.(log|debug)\s*\(/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');

    for (let i = 0; i < lines.length; i++) {
      CONSOLE_DEBUG_RE.lastIndex = 0;
      const m = CONSOLE_DEBUG_RE.exec(lines[i]);
      if (m) {
        problems.push(`${r}:${i + 1}: Remove console.${m[1]}() from production web source`);
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-web-logs] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-web-logs] OK — no console.log/debug calls in web source.');

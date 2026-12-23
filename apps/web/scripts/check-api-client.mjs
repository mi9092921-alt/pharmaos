/**
 * Automated API Client & Network Guard (check:api-client).
 *
 * Prevents regressions in:
 *   1. Direct `fetch(` calls in `apps/web/src` outside `apps/web/src/lib/api.ts`
 *      — enforces `apiFetch(...)` so CSRF tokens, Accept-Language, auth refresh,
 *      and unified `ApiRequestError` handling are never bypassed.
 *   2. Hardcoded `http://localhost` or `http://127.0.0.1` URLs in `apps/web/src`
 *      and `packages/ui/src`.
 *
 * Run via: `pnpm check:api-client` or `pnpm --filter @pharmaos/web check:api-client`.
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

const RAW_FETCH_RE = /(?<![a-zA-Z0-9_$.])fetch\s*\(/g;
const LOCALHOST_URL_RE = /https?:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?/gi;

const FETCH_ALLOWLIST = new Set(['apps/web/src/lib/api.ts']);

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];

      if (!FETCH_ALLOWLIST.has(r) && RAW_FETCH_RE.test(line)) {
        RAW_FETCH_RE.lastIndex = 0;
        problems.push(
          `[Raw fetch()] ${r}:${i + 1} calls fetch() directly — use apiFetch() from @/lib/api`,
        );
      }
      RAW_FETCH_RE.lastIndex = 0;

      const localhostMatches = line.match(LOCALHOST_URL_RE);
      if (localhostMatches) {
        for (const m of localhostMatches) {
          problems.push(
            `[Hardcoded Localhost] ${r}:${i + 1} contains "${m}" — use relative /api/... proxy paths or env config`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`API Client guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('API Client guard OK — no raw fetch() calls or hardcoded localhost URLs');

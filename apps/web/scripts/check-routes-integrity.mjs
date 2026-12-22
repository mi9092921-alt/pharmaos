/**
 * Automated Routes Integrity Guard (check:routes).
 *
 * Verifies that static internal routes referenced via `<Link href="/...">`,
 * `router.push('/...')`, `router.replace('/...')`, or `apps/web/src/lib/nav.ts`
 * resolve to an actual `page.tsx` under `apps/web/src/app`.
 *
 * Run via: `pnpm check:routes` or `pnpm --filter @pharmaos/web check:routes`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const appDir = path.join(repoRoot, 'apps/web/src/app');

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

// Build set of valid static routes from page.tsx files
const validRoutes = new Set();
const dynamicPatterns = [];

for (const file of walk(appDir, ['.tsx'])) {
  if (path.basename(file) !== 'page.tsx') continue;
  const sub = path.relative(appDir, path.dirname(file)).split(path.sep);
  const segments = sub.filter((s) => s && !/^\(.*\)$/.test(s));
  const route = '/' + segments.join('/');
  if (segments.some((s) => /^\[.*\]$/.test(s))) {
    const re = new RegExp(
      '^/' +
        segments
          .map((s) => (/^\[\.\.\..*\]$/.test(s) ? '.+' : /^\[.*\]$/.test(s) ? '[^/]+' : s))
          .join('/') +
        '$',
    );
    dynamicPatterns.push(re);
  } else {
    validRoutes.add(route);
  }
}

function routeExists(rawHref) {
  const clean = rawHref.split('?')[0].split('#')[0].replace(/\/+$/, '') || '/';
  if (clean.startsWith('/api/')) return true;
  if (validRoutes.has(clean)) return true;
  return dynamicPatterns.some((re) => re.test(clean));
}

const problems = [];
const ROUTE_REF_RE =
  /(?:\bhref\s*(?:=|:)\s*|\brouter\.(?:push|replace)\s*\(\s*)["'](\/[a-zA-Z0-9_/-]*(?:\?[^"']*)?)["']/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');

    for (let i = 0; i < lines.length; i++) {
      ROUTE_REF_RE.lastIndex = 0;
      let m;
      while ((m = ROUTE_REF_RE.exec(lines[i])) !== null) {
        const href = m[1];
        if (!routeExists(href)) {
          problems.push(
            `${r}:${i + 1}: Route "${href}" has no matching page.tsx in apps/web/src/app`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-routes] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(`[check-routes] OK — all static routes resolve (${validRoutes.size} pages).`);

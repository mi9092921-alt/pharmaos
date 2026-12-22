/**
 * Automated Date & Number Format Guard (check:date-format).
 *
 * Prevents unpinned locale / Arabic-Indic digit regressions by forbidding
 * `toLocaleDateString`, `toLocaleTimeString`, `toLocaleString`,
 * `Intl.DateTimeFormat`, and `Intl.NumberFormat` calls without `-u-nu-latn`
 * outside `apps/web/src/lib/format.ts`.
 *
 * Run via: `pnpm check:date-format` or `pnpm --filter @pharmaos/web check:date-format`.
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

const ALLOWLIST = new Set(['apps/web/src/lib/format.ts']);
const LOCALE_CALL_RE =
  /(?:\.toLocale(?:Date|Time)?String|new\s+Intl\.(?:DateTimeFormat|NumberFormat))\s*\(/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    if (ALLOWLIST.has(r)) continue;

    const raw = readFileSync(file, 'utf8');
    const cleaned = stripComments(raw);
    const lines = cleaned.split('\n');

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      // The UTC day is yesterday in Egypt for the first hours after midnight.
      if (/toISOString\(\)\s*\.(?:slice\(0,\s*10\)|split\(['"]T['"]\))/.test(line)) {
        problems.push(`${r}:${i + 1}: Use localDateIso() from @/lib/format for calendar dates`);
      }
      LOCALE_CALL_RE.lastIndex = 0;
      if (!LOCALE_CALL_RE.test(line)) continue;

      // Inspect a small window around the call for `-u-nu-latn`
      const windowText = lines.slice(i, Math.min(lines.length, i + 4)).join(' ');
      if (!windowText.includes('-u-nu-latn')) {
        problems.push(
          `${r}:${i + 1}: Use formatDate/formatDateTime/formatMoney from @/lib/format (or pin -u-nu-latn) instead of bare locale formatting`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-date-format] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-date-format] OK — all date/number formatting is pinned.');

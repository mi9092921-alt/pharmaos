/**
 * Automated Currency Guard (check:currency).
 *
 * Prevents hardcoded currency codes/symbols in UI components outside `format.ts`
 * and `i18n.ts` — enforces `formatMoney(...)` and `currencySymbol(...)` from
 * `apps/web/src/lib/format.ts` so multi-country / multi-currency support stays intact.
 *
 * Run via: `pnpm check:currency` or `pnpm --filter @pharmaos/web check:currency`.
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

// Files allowed to define currency tables or default fallback codes
const CURRENCY_ALLOWLIST = new Set(['apps/web/src/lib/format.ts', 'apps/web/src/lib/i18n.ts']);

// Hardcoded Arabic currency symbols or hardcoded EGP/SAR string literals in JSX/TS
const HARDCODED_CURRENCY_SYMBOL_RE =
  /['"`](?:ج\.م|ر\.س|د\.إ|د\.ك|ر\.ق|ر\.ع|د\.ب|د\.أ)['"`]|>\s*(?:ج\.م|ر\.س|EGP|SAR)\s*</g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    if (CURRENCY_ALLOWLIST.has(r)) continue;

    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      const matches = line.match(HARDCODED_CURRENCY_SYMBOL_RE);
      if (matches) {
        for (const m of matches) {
          problems.push(
            `[Hardcoded Currency] ${r}:${i + 1} uses "${m.trim()}" — use formatMoney() or currencySymbol() from @/lib/format`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Currency guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Currency guard OK — no hardcoded currency symbols in UI components');

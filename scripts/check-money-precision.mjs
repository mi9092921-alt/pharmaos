/**
 * Automated Money Precision Guard (check:money).
 *
 * Enforces CLAUDE.md financial precision rule in `apps/api/src`:
 *   Never convert monetary fields (price, amount, total, discount, tax, cost,
 *   balance, credit, subtotal) using Python `float(...)` — use `Decimal` or
 *   integer minor units.
 *
 * Run via: `pnpm check:money`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..');

const problems = [];

function walk(dir, exts, out = []) {
  if (!statSync(dir, { throwIfNoEntry: false })) return out;
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (entry === '.venv' || entry === '__pycache__') continue;
    const st = statSync(full);
    if (st.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

const MONEY_FLOAT_CALL_RE =
  /\bfloat\(\s*[a-zA-Z0-9_.]*(?:price|amount|total|subtotal|discount|tax|cost|balance|credit|paid|change_due|net_|gross_)[a-zA-Z0-9_.]*\s*\)/gi;

for (const file of walk(path.join(repoRoot, 'apps/api/src'), ['.py'])) {
  const r = rel(file);
  const lines = readFileSync(file, 'utf8').split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (line.trim().startsWith('#')) continue;
    const code = line.replace(/#.*$/, '');
    if (/allow-float-money/i.test(line)) continue;

    const matches = code.match(MONEY_FLOAT_CALL_RE);
    if (matches) {
      for (const m of matches) {
        problems.push(
          `[Float Money] ${r}:${i + 1} uses "${m}" — use Decimal instead of float() for monetary values`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Money Precision guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Money Precision guard OK — no float() conversions on monetary values in apps/api/src');

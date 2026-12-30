// Every permission code the database seeds has a string in BOTH dictionaries.
//
// THE DEFECT THIS EXISTS FOR. The roles page printed `perm.inventory.opening_approve` RAW in both languages -
// the permission that approves an opening balance, on the screen where a manager grants it. The database seeds
// 57 codes; the dictionary had 56 strings. It survived because the page sweep that would have caught it is a
// HAND-WRITTEN LIST of pages and the roles page was not on it, which is the same defect as the nine check files
// nothing invoked and the contrast sweep that only looked at one settings page.
//
// THIS ROW NEEDS NO BROWSER. The set of codes is in the seed and in packages/shared/src/permissions.ts; the
// dictionary is a TypeScript object. Comparing two lists catches the missing string the first night, on a
// screen nobody photographs, and it cannot be fooled by a code that is deliberately visible on a page (which
// is why it is the right instrument here and a page sweep is not).
//
// The comparison is one direction per code, plus the reverse: a `perm.*` string with no code behind it is a
// leftover, and it makes the dictionary look complete when the matrix has moved on.
//
// Usage: node tools/design-rules/check-permission-strings.mjs [--plant]
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SHARED = resolve(REPO_ROOT, 'packages/shared/src/permissions.ts');
const SEED = resolve(REPO_ROOT, 'packages/db/seeds/rbac_seed.sql');
const I18N = resolve(REPO_ROOT, 'apps/web/src/lib/i18n.ts');
const plant = process.argv.includes('--plant');

const problems = [];
const report = [];

const shared = readFileSync(SHARED, 'utf8');
const codes = new Set(
  [
    ...[...shared.matchAll(/^\s{2}'([a-z_]+\.[a-z_.]+)':/gm)].map((m) => m[1]),
    // Declared once as its own constant, and seeded with the rest - so it belongs in the set by name.
    shared.match(/export const FINANCIAL_PERMISSION = '([^']+)'/)?.[1] ?? '',
  ].filter(Boolean),
);

// The seed is the other half of the contract: a code the database grants and the matrix does not name is a
// permission nothing can describe.
const seedSql = readFileSync(SEED, 'utf8');
const seedBlock = /INSERT INTO permissions[\s\S]*?;/.exec(seedSql);
const seeded = new Set(
  [...(seedBlock ? seedBlock[0] : '').matchAll(/\('([a-z_]+\.[a-z_.]+)'\)/g)].map((m) => m[1]),
);
if (seeded.size === 0)
  problems.push(
    'no permission codes found in packages/db/seeds/rbac_seed.sql - the seed is the other half of this contract',
  );
for (const code of seeded)
  if (!codes.has(code))
    problems.push(`the seed grants ${code}, which the shared matrix does not name`);
for (const code of codes)
  if (!seeded.has(code))
    problems.push(`the shared matrix names ${code}, which the seed does not grant`);
if (!problems.length)
  report.push(`${codes.size} permission code(s): the shared matrix and the seed agree`);

// The dictionaries, per language. The file is one object with an `ar` block and an `en` block, so a flat scan
// would call a string present when only one language has it - which is half the defect, not the fix.
const i18n = readFileSync(I18N, 'utf8');
const arStart = i18n.indexOf('\n  ar: {');
const enStart = i18n.indexOf('\n  en: {');
if (arStart === -1 || enStart === -1) {
  problems.push(
    'apps/web/src/lib/i18n.ts no longer has an `ar` and an `en` block - this check cannot tell the languages apart',
  );
} else {
  const financialPermission =
    shared.match(/export const FINANCIAL_PERMISSION = '([^']+)'/)?.[1] ?? '';
  const blocks = { ar: i18n.slice(arStart, enStart), en: i18n.slice(enStart) };
  for (const [locale, block] of Object.entries(blocks)) {
    const strings = new Set(
      [...block.matchAll(/'(perm\.[a-z_.]+)':/g)].map((m) => m[1].replace(/^perm\./, '')),
    );
    if (financialPermission && block.includes('[`perm.${FINANCIAL_PERMISSION}`]:')) {
      strings.add(financialPermission);
    }
    const missing = [...codes].filter((code) => !strings.has(code)).sort();
    if (plant) missing.push('planted.missing_code');
    if (missing.length) {
      problems.push(
        `${missing.length} permission code(s) have no ${locale} string: ${missing.join(', ')} - the roles page prints the raw key`,
      );
    } else {
      report.push(`${locale}: all ${codes.size} permission codes have a string`);
    }
    // `perm.group.*` are the matrix's section headings («المخزون», «المبيعات») - a different namespace on
    // purpose, not a code that lost its grant. Everything else with no code behind it is a leftover.
    const stale = [...strings]
      .filter((code) => !codes.has(code) && !code.startsWith('group.'))
      .sort();
    if (stale.length)
      problems.push(
        `${stale.length} perm.* string(s) in ${locale} have no code behind them: ${stale.join(', ')}`,
      );
  }
}

if (plant) {
  const planted = problems.some((p) => p.includes('planted.missing_code'))
    ? 'CAUGHT'
    : 'NOT CAUGHT';
  console.log(`self-test: a planted missing string ${planted}`);
  process.exit(planted === 'CAUGHT' ? 0 : 1);
}

for (const line of report) console.log(`  ${line}`);
if (problems.length > 0) {
  for (const p of problems) console.error(`FAIL ${p}`);
  process.exit(1);
}
console.log(
  'check-permission-strings: OK - every seeded code has a string in both languages, and no string outlives its code',
);

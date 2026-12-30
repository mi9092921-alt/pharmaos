/**
 * Automated Unused i18n Keys Guard (check:unused-i18n).
 *
 * Complementary to `check-i18n.mjs`: finds dictionary keys in
 * `apps/web/src/lib/i18n.ts` that are never referenced anywhere in `apps/web/src`
 * (neither statically, via template prefixes, nor via `i18n-dynamic-keys.ts`).
 *
 * Run via: `pnpm check:unused-i18n` or `pnpm --filter @pharmaos/web check:unused-i18n`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const srcDir = path.join(repoRoot, 'apps/web/src');
const i18nPath = path.join(srcDir, 'lib/i18n.ts');
const registryPath = path.join(srcDir, 'lib/i18n-dynamic-keys.ts');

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

const i18nSource = readFileSync(i18nPath, 'utf8');
const dictKeys = new Set();
const start = i18nSource.indexOf('ar: {');
if (start >= 0) {
  for (const line of i18nSource.slice(start).split('\n').slice(1)) {
    if (/^ {4}\},/.test(line)) break;
    const entry = line.match(/^ {4}'([^']+)':/);
    if (entry) dictKeys.add(entry[1]);
  }
}

const usedExact = new Set();
const usedPrefixes = new Set();

// Collect dynamic namespaces from i18n-dynamic-keys.ts
if (statSync(registryPath, { throwIfNoEntry: false })) {
  const reg = readFileSync(registryPath, 'utf8');
  for (const m of reg.matchAll(/['"]([a-z0-9_]+\.[a-z0-9_.]*)['"]/gi)) {
    usedPrefixes.add(m[1]);
  }
}

for (const file of walk(srcDir, ['.ts', '.tsx'])) {
  if (file === i18nPath) continue;
  const text = readFileSync(file, 'utf8');

  for (const m of text.matchAll(/['"]([a-z0-9_]+\.[a-z0-9_.]+)['"]/gi)) {
    usedExact.add(m[1]);
  }
  for (const m of text.matchAll(/`([a-z0-9_]+\.[a-z0-9_.]*)\$\{/gi)) {
    usedPrefixes.add(m[1]);
  }
}

// Also allow alert rule keys checked by check-i18n.mjs
usedPrefixes.add('alerts.msg.');
usedPrefixes.add('alerts.rule_');
// Permission label keys are checked in both directions by
// tools/design-rules/check-permission-strings.mjs and check-perm-coverage.mjs.
usedPrefixes.add('perm.');

const unused = [];
for (const key of dictKeys) {
  if (usedExact.has(key)) continue;
  let coveredByPrefix = false;
  for (const prefix of usedPrefixes) {
    if (key.startsWith(prefix)) {
      coveredByPrefix = true;
      break;
    }
  }
  if (!coveredByPrefix) unused.push(key);
}

if (unused.length > 0) {
  console.error(`[check-unused-i18n] Found ${unused.length} unused i18n key(s):`);
  for (const k of unused.slice(0, 50)) console.error(`  - ${k}`);
  if (unused.length > 50) console.error(`  ... and ${unused.length - 50} more`);
  process.exit(1);
}

console.log(`[check-unused-i18n] OK — all ${dictKeys.size} i18n keys are referenced.`);

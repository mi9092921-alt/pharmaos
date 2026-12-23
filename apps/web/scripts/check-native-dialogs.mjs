/**
 * Automated Native Dialogs Guard (check:dialogs).
 *
 * Prevents blocking browser `alert()`, `confirm()`, and `prompt()` calls in
 * `apps/web/src` and `packages/ui/src`. Use `toast` from `@/lib/toast-store`
 * or accessible Dialog components from `@pharmaos/ui` instead.
 *
 * Run via: `pnpm check:dialogs` or `pnpm --filter @pharmaos/web check:dialogs`.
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
  // Translation dictionary contains English prose like "alert(s)"
  'apps/web/src/lib/i18n.ts',
]);

const DIALOG_RE = /(?<![a-zA-Z0-9_$.])(?:window\.)?(alert|confirm|prompt)\s*\(/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    if (ALLOWLIST.has(r)) continue;
    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');

    for (let i = 0; i < lines.length; i++) {
      DIALOG_RE.lastIndex = 0;
      const m = DIALOG_RE.exec(lines[i]);
      if (m) {
        problems.push(
          `${r}:${i + 1}: Native ${m[1]}() is forbidden; use toast-store or @pharmaos/ui Dialog`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-dialogs] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-dialogs] OK — no native alert/confirm/prompt calls.');

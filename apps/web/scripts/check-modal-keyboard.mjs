/**
 * Automated Modal & Dialog Keyboard Guard (check:modal-keyboard).
 *
 * Ensures every custom `role="dialog"` in `apps/web/src` and `packages/ui/src`:
 *   1. Declares an accessible name (`aria-label` or `aria-labelledby`).
 *   2. Supports keyboard dismissal (`Escape` key handler in the same file) so
 *      modals/popovers never trap keyboard users.
 *
 * Run via: `pnpm check:modal-keyboard` or `pnpm --filter @pharmaos/web check:modal-keyboard`.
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

const DIALOG_TAG_RE = /<[^>]*\brole\s*=\s*["']dialog["'][^>]*>/gs;
const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const text = stripComments(readFileSync(file, 'utf8'));

    const matches = [...text.matchAll(DIALOG_TAG_RE)];
    if (matches.length === 0) continue;

    for (const m of matches) {
      const tag = m[0];
      const line = text.slice(0, m.index ?? 0).split('\n').length;
      if (!/\baria-label(?:ledby)?\s*=/.test(tag)) {
        problems.push(
          `[Unlabeled Dialog] ${r}:${line} has role="dialog" without aria-label or aria-labelledby`,
        );
      }
    }

    if (!/\bEscape\b/.test(text) && !/\buseEscapeKey\b/.test(text)) {
      problems.push(
        `[Missing Escape Handler] ${r} defines role="dialog" without handling the Escape key`,
      );
    }
  }
}

if (problems.length > 0) {
  console.error(`Modal & Dialog Keyboard guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Modal & Dialog Keyboard guard OK — all dialogs are labeled and Escape-dismissible');

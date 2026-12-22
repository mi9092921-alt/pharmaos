/**
 * Automated Touch Target Guard (check:touch-targets).
 *
 * Prevents regressions in WCAG 2.2 Target Size (Minimum 24×24px / `size-6`):
 *   - Interactive `<button>`, `<a `, and `<Link` elements must not declare
 *     sub-24px dimensions (`size-3`, `size-4`, `size-5`, `h-3`, `h-4`, `h-5`,
 *     `w-3`, `w-4`, `w-5`) on the interactive element itself.
 *
 * Run via: `pnpm check:touch-targets` or `pnpm --filter @pharmaos/web check:touch-targets`.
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

const INTERACTIVE_TAG_RE = /<(button|a|Link)\b([^>]*?)>/gs;
const TINY_SIZE_RE = /(?:^|\s)(?:size|h|w)-(?:[1-5](?:\.5)?)(?=$|\s)/;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const text = stripComments(readFileSync(file, 'utf8'));

    for (const m of text.matchAll(INTERACTIVE_TAG_RE)) {
      const tag = m[1];
      const attrs = m[2] ?? '';
      const clsMatch = attrs.match(/className\s*=\s*(?:"([^"]*)"|'([^']*)')/);
      if (!clsMatch) continue;
      const cls = clsMatch[1] ?? clsMatch[2] ?? '';
      const tiny = cls.match(TINY_SIZE_RE);
      if (tiny) {
        const line = text.slice(0, m.index ?? 0).split('\n').length;
        problems.push(
          `[Small Touch Target] ${r}:${line} <${tag}> uses "${tiny[0].trim()}" (< 24px WCAG minimum) — use at least size-6 / h-6 w-6`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Touch Target guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Touch Target guard OK — all interactive buttons and links meet >= 24px minimum');

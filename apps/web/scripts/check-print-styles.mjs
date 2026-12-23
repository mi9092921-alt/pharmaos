/**
 * Automated Print Styles Guard (check:print).
 *
 * Ensures print/receipt styles in `apps/web/src` and `packages/ui/src` remain
 * crisp, high-contrast, and ink-safe:
 *   1. `apps/web/src/app/globals.css` must define `--print-bg`, `--print-ink`,
 *      and `--print-border` tokens and use them inside `@media print`.
 *   2. JSX `print:` utility classes must not apply dark-mode or tinted surfaces
 *      (`print:bg-surface-inverse`, `print:bg-code-surface`, `print:text-primary-foreground`).
 *
 * Run via: `pnpm check:print` or `pnpm --filter @pharmaos/web check:print`.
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

function stripComments(text, isCss = false) {
  if (isCss) return text.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');
}

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

// 1) Verify print tokens & @media print in globals.css
const globalsPath = path.join(repoRoot, 'apps/web/src/app/globals.css');
const globalsCss = stripComments(readFileSync(globalsPath, 'utf8'), true);

for (const token of ['--print-bg', '--print-ink', '--print-border']) {
  if (!globalsCss.includes(token)) {
    problems.push(`[Missing Print Token] apps/web/src/app/globals.css does not define ${token}`);
  }
}

if (!globalsCss.includes('@media print')) {
  problems.push('[Missing @media print] apps/web/src/app/globals.css is missing @media print');
} else if (!globalsCss.includes('var(--print-bg)') || !globalsCss.includes('var(--print-ink)')) {
  problems.push(
    '[Print Token Unused] @media print in globals.css must reference var(--print-bg) and var(--print-ink)',
  );
}

// 2) Disallow ink-wasting / invisible print: utility classes in TSX
const BAD_PRINT_CLASS_RE =
  /\bprint:(?:bg-surface-inverse|bg-code-surface|text-primary-foreground|text-text-inverse)\b/g;

for (const dir of [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')]) {
  for (const file of walk(dir, ['.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const m = lines[i].match(BAD_PRINT_CLASS_RE);
      if (m) {
        problems.push(
          `[Unsafe Print Class] ${r}:${i + 1} uses "${m[0]}" — use print:bg-print-bg / print:text-print-ink`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Print Styles guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Print Styles guard OK — print tokens active and no ink-wasting print classes');

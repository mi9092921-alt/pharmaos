/**
 * Automated Design System Guard (check:design).
 *
 * Prevents regressions in UI consistency across `apps/web/src` and `packages/ui/src`:
 *   1. No browser native dialogs (`alert(...)`, `confirm(...)`, `prompt(...)`)
 *      — enforces `@pharmaos/ui` `ConfirmDialog` and `toast` (CLAUDE.md UX rule).
 *   2. Every operational page under `apps/web/src/app/(app)` must use the shared
 *      `PageHeader` component instead of ad-hoc `<h1>` headers (except the
 *      dashboard home and the scan-first POS checkout header).
 *   3. No raw inline `style={{ ... }}` color, background, borderColor, or
 *      fontFamily overrides in JSX — use semantic CSS classes/tokens instead.
 *   4. No `debugger` statements or `console.log(...)` in production UI code.
 *
 * Run via: `pnpm check:design` or `pnpm --filter @pharmaos/web check:design`.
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

// ---------------------------------------------------------------------------
// 1) No native browser dialogs (alert / confirm / prompt)
// ---------------------------------------------------------------------------
const NATIVE_DIALOG_RE = /(?<![a-zA-Z0-9_$.])(?:window\.)?(?:alert|confirm|prompt)\s*\(/g;

// ---------------------------------------------------------------------------
// 2) No inline style color/background/font overrides in JSX
// ---------------------------------------------------------------------------
const INLINE_STYLE_OVERRIDE_RE =
  /style=\{\{[^}]*\b(?:color|backgroundColor|background|borderColor|fontFamily)\s*:/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    if (r === 'apps/web/src/lib/i18n.ts' || r === 'apps/web/src/lib/i18n-dynamic-keys.ts') {
      continue;
    }
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];

      const dialogMatches = line.match(NATIVE_DIALOG_RE);
      if (dialogMatches) {
        for (const m of dialogMatches) {
          problems.push(
            `[Native Dialog] ${r}:${i + 1} calls "${m.trim()}" — use @pharmaos/ui ConfirmDialog or toast instead`,
          );
        }
      }

      const styleMatches = line.match(INLINE_STYLE_OVERRIDE_RE);
      if (styleMatches) {
        for (const m of styleMatches) {
          problems.push(
            `[Inline Style Override] ${r}:${i + 1} uses "${m.slice(0, 48)}..." — use semantic Tailwind/CSS token classes`,
          );
        }
      }

      if (/\bdebugger\b\s*;?/.test(line)) {
        problems.push(`[Debugger] ${r}:${i + 1} contains a "debugger" statement`);
      }
      if (/\bconsole\.log\s*\(/.test(line)) {
        problems.push(
          `[Console Log] ${r}:${i + 1} calls "console.log(...)" — remove debug logs from production UI`,
        );
      }
      if (/\bz-\[\d{4,}\]/.test(line)) {
        problems.push(
          `[Arbitrary Z-Index] ${r}:${i + 1} uses a 4+ digit arbitrary z-index — use semantic layering tokens`,
        );
      }
      if (/\btext-\[[1-9]px\]/.test(line)) {
        problems.push(
          `[Micro Text] ${r}:${i + 1} uses sub-10px text — minimum readable size is 10px/text-xs`,
        );
      }
      if (
        /\bfocus-visible:outline-none\b/.test(line) &&
        !/\bfocus-visible:ring\b|\bfocus-visible:ring-|\bring-/.test(line)
      ) {
        problems.push(
          `[Invisible Focus] ${r}:${i + 1} uses "focus-visible:outline-none" without a visible focus-visible:ring-*`,
        );
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 3) Operational pages under apps/web/src/app/(app) must use PageHeader
// ---------------------------------------------------------------------------
const PAGE_HEADER_EXEMPT = new Set([
  'apps/web/src/app/(app)/page.tsx', // Home dashboard shell
  'apps/web/src/app/(app)/pos/page.tsx', // Compact scan-first checkout header
]);

const appPagesDir = path.join(repoRoot, 'apps/web/src/app/(app)');
for (const file of walk(appPagesDir, ['page.tsx'])) {
  const r = rel(file);
  if (PAGE_HEADER_EXEMPT.has(r)) continue;
  const text = stripComments(readFileSync(file, 'utf8'));

  if (!text.includes('<PageHeader')) {
    problems.push(
      `[Missing PageHeader] ${r} does not render <PageHeader> — standardize page headings with @pharmaos/ui PageHeader`,
    );
  }
  if (/<h1\b/.test(text)) {
    problems.push(
      `[Raw <h1>] ${r} renders a raw <h1> tag — use <PageHeader title={...} /> from @pharmaos/ui`,
    );
  }
}

if (problems.length > 0) {
  console.error(`Design System guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  'Design System guard OK — no native dialogs, no inline color/font style overrides, no debug logs, all operational pages use PageHeader',
);

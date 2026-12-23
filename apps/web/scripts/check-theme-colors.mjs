/**
 * Automated Theme & Color Token Guard (check:theme).
 *
 * Prevents regressions in:
 *   1. Raw hex colors (#rgb / #rrggbb / #rrggbbaa) outside the semantic token
 *      definition blocks in `apps/web/src/app/globals.css`.
 *   2. Raw color functions (rgb/rgba/hsl/hsla/oklch) outside the semantic token
 *      definition blocks in `apps/web/src/app/globals.css`.
 *   3. Hardcoded Tailwind palette classes (bg-white, text-slate-*, bg-amber-*,
 *      border-red-*, text-black, etc.) in `apps/web/src` and `packages/ui/src`.
 *   4. Inline JS mutations of theme CSS variables via `style.setProperty('--...')`
 *      which would override `html[data-theme='dark']` and accent selectors.
 *
 * Run via: `pnpm check:theme` or `pnpm --filter @pharmaos/web check:theme`.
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

// ---------------------------------------------------------------------------
// Patterns
// ---------------------------------------------------------------------------
const HEX_COLOR_RE = /#[0-9a-fA-F]{3,8}\b/g;
const FUNC_COLOR_RE = /\b(?:rgba?|hsla?|oklch|oklab|lab|lch)\([^)]+\)/gi;
const TAILWIND_PALETTE_RE =
  /(?<![a-zA-Z0-9_-])(?:bg|text|border|ring|from|to|via|fill|stroke|outline|decoration|divide|placeholder)-(?:white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)(?:-\d{2,3})?(?:\/\d{1,3})?(?![a-zA-Z0-9_-])/g;
const INLINE_THEME_VAR_RE =
  /style\.setProperty\(\s*['"]--(?:primary|secondary|success|warning|danger|info|focus|background|surface|border|text|muted-text|disabled|pharma)/g;

const TOKEN_BLOCK_SELECTORS = [':root', "html[data-theme='dark']", 'html[data-accent='];

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

// ---------------------------------------------------------------------------
// 1) Scan TypeScript / TSX files
// ---------------------------------------------------------------------------
for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];

      const hexMatches = line.match(HEX_COLOR_RE);
      if (hexMatches) {
        for (const m of hexMatches) {
          problems.push(
            `[Hardcoded Hex] ${r}:${i + 1} uses raw hex "${m}" — define/use a semantic token in globals.css`,
          );
        }
      }

      const funcMatches = line.match(FUNC_COLOR_RE);
      if (funcMatches) {
        for (const m of funcMatches) {
          problems.push(
            `[Hardcoded Color Fn] ${r}:${i + 1} uses "${m}" — use a semantic token in globals.css`,
          );
        }
      }

      const twMatches = line.match(TAILWIND_PALETTE_RE);
      if (twMatches) {
        for (const m of twMatches) {
          problems.push(
            `[Hardcoded Tailwind Color] ${r}:${i + 1} uses "${m}" — use semantic tokens (bg-surface-elevated, text-text, text-muted-text, bg-warning-soft, etc.)`,
          );
        }
      }

      const inlineVarMatches = line.match(INLINE_THEME_VAR_RE);
      if (inlineVarMatches) {
        for (const m of inlineVarMatches) {
          problems.push(
            `[Inline Theme Mutation] ${r}:${i + 1} uses "${m}" — toggle data-theme/data-accent attributes and define palettes in globals.css`,
          );
        }
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 2) Scan CSS files — raw colors allowed ONLY in token definition blocks of globals.css
// ---------------------------------------------------------------------------
const globalsRel = 'apps/web/src/app/globals.css';
for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.css'])) {
    const r = rel(file);
    const lines = stripComments(readFileSync(file, 'utf8'), true).split('\n');
    let depth = 0;
    let inTokenBlock = false;
    let tokenBlockDepth = 0;

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      const opens = (line.match(/\{/g) || []).length;
      const closes = (line.match(/\}/g) || []).length;

      if (r === globalsRel && depth === 0 && opens > 0) {
        const selector = line.split('{')[0].trim();
        if (TOKEN_BLOCK_SELECTORS.some((sel) => selector.includes(sel))) {
          inTokenBlock = true;
          tokenBlockDepth = 0;
        }
      }

      const allowRawColor = r === globalsRel && inTokenBlock;
      if (!allowRawColor) {
        const hexMatches = line.match(HEX_COLOR_RE);
        if (hexMatches) {
          for (const m of hexMatches) {
            problems.push(
              `[CSS Hardcoded Hex] ${r}:${i + 1} uses raw hex "${m}" outside theme token blocks — reference var(--...)`,
            );
          }
        }
        const funcMatches = line.match(FUNC_COLOR_RE);
        if (funcMatches) {
          for (const m of funcMatches) {
            problems.push(
              `[CSS Hardcoded Color Fn] ${r}:${i + 1} uses "${m}" outside theme token blocks — reference var(--...)`,
            );
          }
        }
      }

      depth += opens - closes;
      if (inTokenBlock) {
        tokenBlockDepth += opens - closes;
        if (tokenBlockDepth <= 0) {
          inTokenBlock = false;
          tokenBlockDepth = 0;
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Theme & Color guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  'Theme & Color guard OK — no raw hex/rgb/hsl colors outside globals.css tokens, no hardcoded Tailwind palette classes, no inline theme mutations',
);

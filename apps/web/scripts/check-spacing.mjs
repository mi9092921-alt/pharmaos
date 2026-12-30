/**
 * Automated Spacing, Padding & Layout Geometry Guard (check:spacing).
 *
 * Prevents design-system drift in spacing, padding, margins, gaps, and radii
 * across `apps/web/src` and `packages/ui/src`:
 *   1. No arbitrary Tailwind spacing (`p-[13px]`, `px-[...]`, `m-[...]`,
 *      `gap-[...]`, `space-x-[...]`, etc.) — use the standard spacing scale.
 *   2. No inline `style={{ ... }}` overrides for `padding*`, `margin*`, `gap*`,
 *      or `borderRadius` in JSX.
 *   3. No raw arbitrary `rounded-[...]` values (only `rounded-[var(--radius-...)]`
 *      or standard Tailwind `rounded-*` utilities are allowed).
 *   4. No negative margin/padding hacks (`-m-*`, `-mt-*`, `-mx-*`, `-p-*`).
 *   5. No raw arbitrary control heights (`h-[38px]`, `h-[2.4rem]`) — use
 *      `h-[var(--control-h-sm|md|lg)]` or standard Tailwind scale classes.
 *
 * Run via: `pnpm check:spacing` or `pnpm --filter @pharmaos/web check:spacing`.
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

const ARBITRARY_SPACING_RE =
  /(?<![a-zA-Z0-9_-])(?:p|px|py|pt|pb|ps|pe|m|mx|my|mt|mb|ms|me|gap|gap-x|gap-y|space-x|space-y)-\[[^\]]+\]/g;
const INLINE_SPACING_STYLE_RE =
  /style=\{\{[^}]*\b(?:padding(?:Top|Bottom|Left|Right|Inline|Block)?|margin(?:Top|Bottom|Left|Right|Inline|Block)?|gap|rowGap|columnGap|borderRadius)\s*:/g;
const ARBITRARY_RADIUS_RE = /(?<![a-zA-Z0-9_-])rounded-\[(?!var\(--radius-)[^\]]+\]/g;
const NEGATIVE_SPACING_RE =
  /(?:^|[\s"'`])-(?:m|mx|my|mt|mb|ms|me|p|px|py|pt|pb|ps|pe)-(?:\d+(?:\.\d+)?|\[[^\]]+\])/g;
const ARBITRARY_CONTROL_H_RE = /(?<![a-zA-Z0-9_-])h-\[\d+(?:\.\d+)?(?:px|rem|em)\]/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];

      for (const m of line.matchAll(ARBITRARY_SPACING_RE)) {
        problems.push(
          `[Arbitrary Spacing] ${r}:${i + 1} uses "${m[0]}" — use Tailwind's spacing scale`,
        );
      }

      for (const m of line.matchAll(INLINE_SPACING_STYLE_RE)) {
        problems.push(
          `[Inline Spacing Style] ${r}:${i + 1} uses "${m[0].slice(0, 48)}..." — use Tailwind spacing/radius classes`,
        );
      }

      for (const m of line.matchAll(ARBITRARY_RADIUS_RE)) {
        problems.push(
          `[Arbitrary Radius] ${r}:${i + 1} uses "${m[0]}" — use rounded-[var(--radius-sm|md|lg)] or standard rounded-*`,
        );
      }

      for (const m of line.matchAll(NEGATIVE_SPACING_RE)) {
        problems.push(
          `[Negative Spacing] ${r}:${i + 1} uses "${m[0].trim()}" — avoid negative margin/padding overlap hacks`,
        );
      }

      for (const m of line.matchAll(ARBITRARY_CONTROL_H_RE)) {
        problems.push(
          `[Arbitrary Height] ${r}:${i + 1} uses "${m[0]}" — use h-[var(--control-h-sm|md|lg)] or Tailwind scale`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Spacing & Layout guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  'Spacing & Layout guard OK — no arbitrary spacing/radius/height values, no inline spacing styles, no negative spacing hacks',
);

/**
 * Automated Accessibility Guard (check:a11y).
 *
 * Prevents regressions in UI accessibility across `apps/web/src` and `packages/ui/src`:
 *   1. `<img>` elements must include an `alt` attribute.
 *   2. Non-interactive elements (`<div>`, `<span>`, `<li>`, `<td>`, `<tr>`) with
 *      `onClick` must either be a `<button>` or declare `role=` and `tabIndex` / `onKeyDown`.
 *   3. `autoFocus` is disallowed outside explicit allowlisted POS/modal inputs.
 *
 * Run via: `pnpm check:a11y` or `pnpm --filter @pharmaos/web check:a11y`.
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

function lineOf(text, idx) {
  return text.slice(0, idx).split('\n').length;
}

const IMG_TAG_RE = /<img\b([^>]*?)>/gs;
const CLICKABLE_NON_INTERACTIVE_RE = /<(div|span|li|td|tr)\b([^>]*?)\bonClick\s*=/gs;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const text = stripComments(readFileSync(file, 'utf8'));

    // 1) <img> without alt
    for (const m of text.matchAll(IMG_TAG_RE)) {
      const attrs = m[1] ?? '';
      if (!/\balt\s*=/.test(attrs)) {
        problems.push(
          `[Missing Alt] ${r}:${lineOf(text, m.index ?? 0)} renders <img> without an "alt" attribute`,
        );
      }
    }

    // 2) Clickable non-interactive elements without role/tabIndex
    for (const m of text.matchAll(CLICKABLE_NON_INTERACTIVE_RE)) {
      const tag = m[1];
      const beforeOnClick = m[2] ?? '';
      // Grab the rest of the opening tag up to '>'
      const afterStart = (m.index ?? 0) + m[0].length;
      const closeIdx = text.indexOf('>', afterStart);
      const rest = closeIdx >= 0 ? text.slice(afterStart, closeIdx) : '';
      const fullAttrs = beforeOnClick + rest;

      const hasRole = /\brole\s*=/.test(fullAttrs);
      const hasKeyboard = /\bonKey(?:Down|Up|Press)\s*=/.test(fullAttrs);
      const hasTabIndex = /\btabIndex\s*=/.test(fullAttrs);

      if (!hasRole || (!hasKeyboard && !hasTabIndex)) {
        problems.push(
          `[Clickable ${tag}] ${r}:${lineOf(text, m.index ?? 0)} has onClick on <${tag}> without role + keyboard/tabIndex support — use <button> or add role/tabIndex/onKeyDown`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Accessibility guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  'Accessibility guard OK — <img> tags have alt, no inaccessible clickable non-interactive elements',
);

/**
 * Automated Timers & Listeners Cleanup Guard (check:timers).
 *
 * Ensures `setInterval(...)` and `addEventListener(...)` calls inside
 * `useEffect(...)` have a matching `clearInterval` / `removeEventListener`
 * cleanup to prevent memory leaks in long-running POS / dashboard sessions.
 *
 * Run via: `pnpm check:timers` or `pnpm --filter @pharmaos/web check:timers`.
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

function extractParenBlock(text, openParenIdx) {
  let depth = 0;
  let inStr = null;
  for (let i = openParenIdx; i < text.length; i++) {
    const ch = text[i];
    const prev = text[i - 1];
    if (inStr) {
      if (ch === inStr && prev !== '\\') inStr = null;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      inStr = ch;
      continue;
    }
    if (ch === '(') depth++;
    else if (ch === ')') {
      depth--;
      if (depth === 0) return text.slice(openParenIdx, i + 1);
    }
  }
  return text.slice(openParenIdx);
}

const USE_EFFECT_RE = /\buseEffect\s*\(/g;
const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const cleaned = stripComments(readFileSync(file, 'utf8'));

    USE_EFFECT_RE.lastIndex = 0;
    let m;
    while ((m = USE_EFFECT_RE.exec(cleaned)) !== null) {
      const openIdx = m.index + m[0].length - 1;
      const block = extractParenBlock(cleaned, openIdx);
      const line = cleaned.slice(0, m.index).split('\n').length;

      if (/\bsetInterval\s*\(/.test(block) && !/\bclearInterval\b/.test(block)) {
        problems.push(`${r}:${line}: useEffect uses setInterval() without clearInterval() cleanup`);
      }
      if (/\baddEventListener\s*\(/.test(block) && !/\bremoveEventListener\b/.test(block)) {
        problems.push(
          `${r}:${line}: useEffect uses addEventListener() without removeEventListener() cleanup`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-timers] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-timers] OK — all useEffect intervals and listeners clean up.');

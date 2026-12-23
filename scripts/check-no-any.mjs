/**
 * Automated TypeScript Escape-Hatch Guard (check:no-any).
 *
 * Flags explicit `any` type annotations/casts (`: any`, `as any`, `<any>`) and
 * `@ts-ignore` / `@ts-nocheck` directives in production TS/TSX files unless
 * accompanied by `// allow-any: <reason>` or `// allow-ts-ignore: <reason>`.
 *
 * Run via: `pnpm check:no-any`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..');

const problems = [];

function walk(dir, exts, out = []) {
  if (!statSync(dir, { throwIfNoEntry: false })) return out;
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return out;
  }
  for (const entry of entries) {
    if (entry.startsWith('.') || entry === 'node_modules' || entry === 'dist') continue;
    const full = path.join(dir, entry);
    try {
      const st = statSync(full);
      if (st.isDirectory()) walk(full, exts, out);
      else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
    } catch {
      // Skip unreadable entries
    }
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

const ANY_RE = /(?::\s*any\b|\bas\s+any\b|<any>)/g;
const TS_SUPPRESS_RE = /@ts-(?:ignore|nocheck)\b/g;

const roots = [
  path.join(repoRoot, 'apps/web/src'),
  path.join(repoRoot, 'apps/desktop/src'),
  path.join(repoRoot, 'apps/mobile/src'),
  path.join(repoRoot, 'packages/ui/src'),
  path.join(repoRoot, 'packages/shared/src'),
];

for (const root of roots) {
  for (const file of walk(root, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = readFileSync(file, 'utf8').split('\n');

    for (let i = 0; i < lines.length; i += 1) {
      const raw = lines[i];
      if (/allow-any|allow-ts-ignore/i.test(raw)) continue;

      if (TS_SUPPRESS_RE.test(raw)) {
        TS_SUPPRESS_RE.lastIndex = 0;
        problems.push(
          `[TS Suppress] ${r}:${i + 1} uses @ts-ignore/@ts-nocheck — fix the type or use @ts-expect-error`,
        );
      }
      TS_SUPPRESS_RE.lastIndex = 0;

      // Strip comments before checking `: any` / `as any`
      const code = raw.replace(/\/\/.*$/, '');
      if (ANY_RE.test(code)) {
        ANY_RE.lastIndex = 0;
        problems.push(
          `[Explicit any] ${r}:${i + 1} uses explicit "any" — use a concrete type or unknown`,
        );
      }
      ANY_RE.lastIndex = 0;
    }
  }
}

if (problems.length > 0) {
  console.error(`No-Any guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('No-Any guard OK — no explicit any or @ts-ignore/@ts-nocheck in production TS/TSX');

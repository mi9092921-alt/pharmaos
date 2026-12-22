/**
 * Automated RBAC Permission Parity Guard (check:permissions).
 *
 * Ensures every permission string literal passed to:
 *   - `require_permission("...")` in `apps/api/src`
 *   - `hasPermission(..., "...")` in `apps/web/src` and `apps/mobile/src`
 * is defined in the canonical `PERMISSIONS` registry in
 * `packages/shared/src/permissions.ts`.
 *
 * Run via: `pnpm check:permissions`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..');

const problems = [];

function walk(dir, exts, out = []) {
  if (!statSync(dir, { throwIfNoEntry: false })) return out;
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (
      entry === 'node_modules' ||
      entry === '.next' ||
      entry === 'dist' ||
      entry === '.turbo' ||
      entry === '.venv' ||
      entry === '__pycache__'
    ) {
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

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

// 1) Parse canonical permissions from packages/shared/src/permissions.ts
const permPath = path.join(repoRoot, 'packages/shared/src/permissions.ts');
const permSrc = readFileSync(permPath, 'utf8');

// Collect const string values too (e.g. FINANCIAL_PERMISSION = 'reports.financial')
const constMap = new Map();
for (const m of permSrc.matchAll(/const\s+([A-Z0-9_]+)\s*=\s*['"]([a-z0-9_.]+)['"]/g)) {
  constMap.set(m[1], m[2]);
}

const blockMatch = permSrc.match(
  /export const PERMISSIONS(?:\s*:\s*[^=]+)?\s*=\s*\{([\s\S]*?)\n\};/,
);
if (!blockMatch) {
  throw new Error(
    'Could not locate `export const PERMISSIONS = {` in packages/shared/src/permissions.ts',
  );
}

const validPermissions = new Set();
for (const line of blockMatch[1].split('\n')) {
  const lit = line.match(/^\s*(?:'([a-z0-9_.]+)'|"([a-z0-9_.]+)"|([A-Z0-9_]+))\s*:/);
  if (!lit) continue;
  const code = lit[1] ?? lit[2] ?? constMap.get(lit[3]);
  if (code) validPermissions.add(code);
}

if (validPermissions.size === 0) {
  throw new Error('Parsed 0 permissions from packages/shared/src/permissions.ts');
}

// 2) Scan Python API require_permission("...")
const PY_PERM_RE = /\brequire_permission\(\s*['"]([a-z0-9_.]+)['"]\s*\)/g;
for (const file of walk(path.join(repoRoot, 'apps/api/src'), ['.py'])) {
  const r = rel(file);
  const lines = readFileSync(file, 'utf8').split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    for (const m of lines[i].matchAll(PY_PERM_RE)) {
      if (!validPermissions.has(m[1])) {
        problems.push(
          `[Unknown API Permission] ${r}:${i + 1} uses require_permission("${m[1]}") not in packages/shared/src/permissions.ts`,
        );
      }
    }
  }
}

// 3) Scan TS/TSX hasPermission(..., "...")
const TS_PERM_RE = /\bhasPermission\(\s*[^,]+,\s*['"]([a-z0-9_.]+)['"]\s*\)/g;
for (const dir of [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'apps/mobile/src')]) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = readFileSync(file, 'utf8').split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      for (const m of lines[i].matchAll(TS_PERM_RE)) {
        if (!validPermissions.has(m[1])) {
          problems.push(
            `[Unknown UI Permission] ${r}:${i + 1} uses hasPermission(..., "${m[1]}") not in packages/shared/src/permissions.ts`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Permissions guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  `Permissions guard OK — all API/UI permission checks match ${validPermissions.size} canonical permissions`,
);

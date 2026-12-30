/**
 * Automated RBAC Permission Parity Guard (check:permissions).
 *
 * Ensures every permission string literal passed to a permission check
 * (API guards and helpers, `hasPermission`, `<RequirePermission>`, nav entries)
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

// Collect const string values too (e.g. SOME_PERMISSION = 'domain.action')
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

// 2) Scan every permission-check call. Whole-file scan, so multi-line calls count.
const PY_CALL_RE =
  /\b(?:require_permission|require_any_permission|require_all_permissions|require_aliased_permission|require_capability|has_aliased_permission|has_any_permission|has_all_permissions|user_has_permission|has_permission|Capability)\(/g;
const TS_CALL_RE =
  /\bhasPermission\(|\bpermission=\{|\bpermission=(?=['"])|\bpermission:\s*(?=['"[])|\bIAM_ACCESS\s*=\s*(?=\{)/g;
const CODE_RE = /['"]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)['"]/g;

/** The text a match introduces: a bracketed group (balanced) or one literal. */
function argumentText(src, from) {
  let i = from;
  if (!'([{'.includes(src[i - 1])) {
    if (src[i] === "'" || src[i] === '"') return src.slice(i, src.indexOf(src[i], i + 1) + 1);
    i += 1;
  }
  let depth = 1;
  let j = i;
  for (; j < src.length && depth > 0; j += 1) {
    if ('([{'.includes(src[j])) depth += 1;
    else if (')]}'.includes(src[j])) depth -= 1;
  }
  return src.slice(from, j);
}

function findCodes(src, callRe) {
  const found = [];
  for (const call of src.matchAll(callRe)) {
    const start = call.index + call[0].length;
    const text = argumentText(src, start);
    for (const m of text.matchAll(CODE_RE)) {
      found.push({ code: m[1], line: src.slice(0, start + m.index).split('\n').length });
    }
  }
  return found;
}

// Self-test: a guard that silently stops matching would pass everything.
for (const [sample, re] of [
  ['require_permission("a.b")', PY_CALL_RE],
  ['require_any_permission("x.y", "a.b")', PY_CALL_RE],
  ['require_aliased_permission(\n  "x.y",\n  "a.b",\n)', PY_CALL_RE],
  ['has_aliased_permission(session, actor, ("x.y", "a.b"))', PY_CALL_RE],
  ['user_has_permission(session, user, "a.b")', PY_CALL_RE],
  ['X = Capability(("a.b",), ("x.y",))', PY_CALL_RE],
  ["useAuth((s) => s.hasPermission('a.b'))", TS_CALL_RE],
  ["hasPermission(role, 'a.b')", TS_CALL_RE],
  ["<RequirePermission permission={['x.y', 'a.b']}>", TS_CALL_RE],
  ['<RequirePermission permission="a.b">', TS_CALL_RE],
  ["{ permission: 'a.b' }", TS_CALL_RE],
  ["const IAM_ACCESS = { read: ['a.b'] }", TS_CALL_RE],
]) {
  if (!findCodes(sample, re).some((f) => f.code === 'a.b')) {
    throw new Error(`check:permissions self-test failed for: ${sample}`);
  }
}

const targets = [
  { dir: 'apps/api/src', exts: ['.py'], re: PY_CALL_RE, label: 'API' },
  { dir: 'apps/web/src', exts: ['.ts', '.tsx'], re: TS_CALL_RE, label: 'UI' },
  { dir: 'apps/mobile/src', exts: ['.ts', '.tsx'], re: TS_CALL_RE, label: 'UI' },
];
for (const { dir, exts, re, label } of targets) {
  for (const file of walk(path.join(repoRoot, dir), exts)) {
    if (isTestFile(file)) continue;
    for (const { code, line } of findCodes(readFileSync(file, 'utf8'), re)) {
      if (!validPermissions.has(code)) {
        problems.push(
          `[Unknown ${label} Permission] ${rel(file)}:${line} uses "${code}" not in packages/shared/src/permissions.ts`,
        );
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

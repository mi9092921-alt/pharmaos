/**
 * Automated Bundle & Client Boundary Guard (check:bundle).
 *
 * Prevents bundle bloat and accidental server-only imports in client code:
 *   1. `packages/ui/src` must stay lightweight — disallow heavy data/chart/export
 *      libraries (`recharts`, `xlsx`, `jspdf`, `html2canvas`, `qrcode`).
 *   2. `'use client'` files in `apps/web/src` and `packages/ui/src` must never
 *      import Node built-ins (`node:*`, `fs`, `path`, `crypto`) or server DB
 *      packages (`@pharmaos/db`, `better-sqlite3`, `pg`).
 *
 * Run via: `pnpm check:bundle` or `pnpm --filter @pharmaos/web check:bundle`.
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

const HEAVY_UI_IMPORTS_RE =
  /from\s+['"](?:recharts|xlsx|jspdf|html2canvas|qrcode|monaco-editor)['"]/g;
const SERVER_ONLY_IMPORTS_RE =
  /from\s+['"](?:node:[^'"]+|fs|path|child_process|better-sqlite3|pg|@pharmaos\/db)['"]/g;

// 1) Keep packages/ui/src lightweight
const uiDir = path.join(repoRoot, 'packages/ui/src');
for (const file of walk(uiDir, ['.ts', '.tsx'])) {
  if (isTestFile(file)) continue;
  const r = rel(file);
  const text = stripComments(readFileSync(file, 'utf8'));
  for (const m of text.matchAll(HEAVY_UI_IMPORTS_RE)) {
    const line = text.slice(0, m.index ?? 0).split('\n').length;
    problems.push(
      `[Heavy UI Import] ${r}:${line} imports heavy dependency (${m[0]}) inside @pharmaos/ui`,
    );
  }
}

// 2) Keep 'use client' files free of Node/server-only imports
for (const dir of [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')]) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const raw = readFileSync(file, 'utf8');
    const firstNonEmpty = raw.trimStart();
    if (!firstNonEmpty.startsWith("'use client'") && !firstNonEmpty.startsWith('"use client"')) {
      continue;
    }
    const text = stripComments(raw);
    for (const m of text.matchAll(SERVER_ONLY_IMPORTS_RE)) {
      const line = text.slice(0, m.index ?? 0).split('\n').length;
      problems.push(
        `[Server Import in Client] ${r}:${line} is 'use client' but imports server-only module (${m[0]})`,
      );
    }
  }
}

if (problems.length > 0) {
  console.error(`Bundle & Boundary guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  'Bundle & Boundary guard OK — @pharmaos/ui stays lightweight and client modules stay pure',
);

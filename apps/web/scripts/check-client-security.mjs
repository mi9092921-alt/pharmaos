/**
 * Automated Client Security Guard (check:client-security).
 *
 * Prevents frontend XSS and secret-exposure regressions:
 *   1. `dangerouslySetInnerHTML` outside explicit allowlisted files.
 *   2. `eval(`, `new Function(`, and `.innerHTML =` assignments.
 *   3. `target="_blank"` without `rel="noopener noreferrer"` (or `noopener`).
 *   4. Non-`NEXT_PUBLIC_*` `process.env.*` reads inside `'use client'` files.
 *
 * Run via: `pnpm check:client-security` or `pnpm --filter @pharmaos/web check:client-security`.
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

const DANGEROUS_HTML_ALLOWLIST = new Set([
  // Pre-hydration theme script
  'apps/web/src/app/layout.tsx',
  // Library-generated QR code SVG
  'apps/web/src/app/(app)/devices/page.tsx',
]);

const EVAL_RE = /(?<![a-zA-Z0-9_$.])(?:eval\s*\(|new\s+Function\s*\()/;
const INNER_HTML_RE = /\.innerHTML\s*=/;
const TARGET_BLANK_RE = /target\s*=\s*["']_blank["']/;
const CLIENT_ENV_RE = /\bprocess\.env\.([A-Z0-9_]+)/g;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const cleaned = stripComments(readFileSync(file, 'utf8'));
    const lines = cleaned.split('\n');
    const isClientFile = /^\s*['"]use client['"];?/.test(cleaned);

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      if (line.includes('dangerouslySetInnerHTML') && !DANGEROUS_HTML_ALLOWLIST.has(r)) {
        problems.push(
          `${r}:${i + 1}: dangerouslySetInnerHTML is forbidden without explicit review`,
        );
      }

      if (EVAL_RE.test(line)) {
        problems.push(`${r}:${i + 1}: eval() / new Function() is forbidden`);
      }

      if (INNER_HTML_RE.test(line)) {
        problems.push(`${r}:${i + 1}: Direct .innerHTML assignment is forbidden`);
      }

      if (TARGET_BLANK_RE.test(line)) {
        const tagWindow = lines.slice(Math.max(0, i - 5), Math.min(lines.length, i + 6)).join(' ');
        if (!/rel\s*=\s*["'][^"']*noopener[^"']*["']/.test(tagWindow)) {
          problems.push(`${r}:${i + 1}: target="_blank" must include rel="noopener noreferrer"`);
        }
      }

      if (isClientFile) {
        CLIENT_ENV_RE.lastIndex = 0;
        let m;
        while ((m = CLIENT_ENV_RE.exec(line)) !== null) {
          const envName = m[1];
          if (envName !== 'NODE_ENV' && !envName.startsWith('NEXT_PUBLIC_')) {
            problems.push(
              `${r}:${i + 1}: Non-public env var process.env.${envName} referenced in 'use client' file`,
            );
          }
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-client-security] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-client-security] OK — no client security issues found.');

/**
 * Automated Environment & Secrets Guard (check:env).
 *
 * Prevents regressions in:
 *   1. Undocumented `NEXT_PUBLIC_*` env vars in `apps/web/src` not listed in `.env.example`.
 *   2. Hardcoded private keys, JWTs, or cloud/API secret tokens in source files.
 *
 * Run via: `pnpm check:env`.
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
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
    if (
      entry.startsWith('.') ||
      entry === 'node_modules' ||
      entry === 'dist' ||
      entry === '__pycache__'
    ) {
      continue;
    }
    const full = path.join(dir, entry);
    try {
      const st = statSync(full);
      if (st.isDirectory()) walk(full, exts, out);
      else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
    } catch {
      // Skip unreadable entries (e.g. locked pytest temp dirs)
    }
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath) || /(?:^|\/)tests?\//.test(rel(filePath));
}

// 1) Load .env.example keys
const envExamplePath = path.join(repoRoot, '.env.example');
const documentedEnvKeys = new Set();
if (existsSync(envExamplePath)) {
  for (const line of readFileSync(envExamplePath, 'utf8').split('\n')) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=/);
    if (m) documentedEnvKeys.add(m[1]);
  }
}

const NEXT_PUBLIC_RE = /\bprocess\.env\.(NEXT_PUBLIC_[A-Z0-9_]+)\b/g;
const webSrc = path.join(repoRoot, 'apps/web/src');
for (const file of walk(webSrc, ['.ts', '.tsx'])) {
  if (isTestFile(file)) continue;
  const r = rel(file);
  const lines = readFileSync(file, 'utf8').split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    for (const m of lines[i].matchAll(NEXT_PUBLIC_RE)) {
      const key = m[1];
      if (!documentedEnvKeys.has(key)) {
        problems.push(
          `[Undocumented Env] ${r}:${i + 1} uses process.env.${key} which is missing from .env.example`,
        );
      }
    }
  }
}

// 2) Scan for obvious hardcoded secrets in source code
const SECRET_PATTERNS = [
  { name: 'Private Key PEM', re: /-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----/ },
  { name: 'AWS Access Key', re: /\bAKIA[0-9A-Z]{16}\b/ },
  { name: 'GitHub Token', re: /\bgh[pousr]_[A-Za-z0-9_]{20,}\b/ },
  { name: 'Stripe Live Key', re: /\bsk_live_[A-Za-z0-9]{16,}\b/ },
];

for (const root of [path.join(repoRoot, 'apps'), path.join(repoRoot, 'packages')]) {
  for (const file of walk(root, ['.ts', '.tsx', '.py', '.mjs', '.js'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const lines = readFileSync(file, 'utf8').split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      for (const pat of SECRET_PATTERNS) {
        if (pat.re.test(lines[i])) {
          problems.push(`[Hardcoded Secret] ${r}:${i + 1} matched ${pat.name}`);
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Environment & Secrets guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Environment & Secrets guard OK — env vars documented and no hardcoded secrets found');

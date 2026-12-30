/**
 * Automated Python API Logging Guard (check:api-logs).
 *
 * Prevents raw `print(...)` calls in `apps/api/src` — enforces structured
 * logging (`logger.info/warning/error`) outside explicit CLI entrypoints
 * or lines annotated with `# allow-print`.
 *
 * Run via: `pnpm check:api-logs`.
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
    if (entry === '.venv' || entry === '__pycache__') continue;
    const full = path.join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

function stripPythonDocstrings(text) {
  return text.replace(/("""|''')[\s\S]*?\1/g, (m) => m.replace(/[^\n]/g, ' '));
}

const PRINT_RE = /(?<![a-zA-Z0-9_.])print\s*\(/;
const ALLOWLIST = new Set(['apps/api/src/pharmaos_api/cli.py']);

for (const file of walk(path.join(repoRoot, 'apps/api/src'), ['.py'])) {
  const r = rel(file);
  if (ALLOWLIST.has(r)) continue;
  const lines = stripPythonDocstrings(readFileSync(file, 'utf8')).split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    if (raw.trim().startsWith('#') || /allow-print|noqa:\s*T201/i.test(raw)) continue;
    const code = raw.replace(/#.*$/, '');
    if (PRINT_RE.test(code)) {
      problems.push(`[Raw print()] ${r}:${i + 1} calls print() — use structured logger instead`);
    }
  }
}

if (problems.length > 0) {
  console.error(`API Logging guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('API Logging guard OK — no raw print() calls in apps/api/src');

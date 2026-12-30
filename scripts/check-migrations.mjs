/**
 * Automated SQL Migration Guard (check:migrations).
 *
 * Enforces CLAUDE.md v1.1.0 PostgreSQL lessons on forward migration `.sql` files
 * (excluding `packages/db/downs/` which are intentional down-migrations):
 *   1. No `CONCURRENTLY` inside migrations (fails inside a transaction block).
 *   2. No `to_tsvector('arabic'` (PostgreSQL has no built-in 'arabic' text search config).
 *   3. No destructive `DROP TABLE`, `DROP COLUMN`, or `TRUNCATE` unless the line
 *      (or previous line) has `-- allow-destructive`.
 *
 * Run via: `pnpm check:migrations`.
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
    if (entry === 'node_modules' || entry === 'downs') continue;
    const st = statSync(full);
    if (st.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

const sqlRoots = [path.join(repoRoot, 'packages/db'), path.join(repoRoot, 'supabase')];
let checkedFiles = 0;

for (const root of sqlRoots) {
  for (const file of walk(root, ['.sql'])) {
    checkedFiles += 1;
    const r = rel(file);
    const lines = readFileSync(file, 'utf8').split('\n');

    for (let i = 0; i < lines.length; i += 1) {
      const raw = lines[i];
      const trimmed = raw.trim();
      if (trimmed.startsWith('--')) continue;
      // Strip inline SQL comments for statement checks
      const code = raw.replace(/--.*$/, '');

      if (/\bCONCURRENTLY\b/i.test(code)) {
        problems.push(
          `[Migration CONCURRENTLY] ${r}:${i + 1} uses CONCURRENTLY — not allowed inside transactional migrations (CLAUDE.md)`,
        );
      }

      if (/to_tsvector\s*\(\s*'arabic'/i.test(code)) {
        problems.push(
          `[Unsupported tsvector] ${r}:${i + 1} uses to_tsvector('arabic', ...) — PostgreSQL lacks 'arabic' config (CLAUDE.md)`,
        );
      }

      if (/\b(?:DROP\s+TABLE|DROP\s+COLUMN)\b/i.test(code) || /(?:^|;)\s*TRUNCATE\b/i.test(code)) {
        const prev = i > 0 ? lines[i - 1] : '';
        if (!/allow-destructive/i.test(raw) && !/allow-destructive/i.test(prev)) {
          problems.push(
            `[Destructive SQL] ${r}:${i + 1} runs DROP/TRUNCATE without "-- allow-destructive" annotation`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Migration guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(`Migration guard OK — checked ${checkedFiles} forward SQL file(s)`);

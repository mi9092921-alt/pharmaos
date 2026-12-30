/**
 * The perimeter around the one place that prints: `pharmaos_api.cli_output.say()`.
 *
 * WHY A SECOND ARM AND NOT A COMMENT. check-api-logs refuses a raw `print()` in
 * apps/api/src, and the 28 calls that guard used to carry were all a command line's own
 * result - JSON for a person or a pipe, which a logger would have sent to stderr and
 * broken. The exception is now one module with one annotated print inside it. That
 * trades "no print anywhere" for "no print outside cli_output.py", and a rule stated in
 * a comment does not survive the first person who wants to see a value while debugging a
 * request: `from pharmaos_api.cli_output import say` inside a router is exactly as
 * invisible as the print it replaced, and one line shorter to write.
 *
 * So the reach is checked by structure, not by intention. A module may import cli_output
 * only if it IS a command entrypoint: it carries `if __name__ == "__main__"`, or defines
 * `main(...)` / `run_cli(...)`, or is named cli.py, or lives under apps/api/scripts/.
 * Anything else is refused by path and line.
 *
 * The allowlist exists for a real exception and requires a written reason; an entry whose
 * file no longer imports cli_output is itself a finding, so the list cannot rot into a
 * pile of permissions. It is empty on the day this landed.
 *
 * Run: node apps/web/scripts/check-cli-output-reach.mjs [--self-test]
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const API = join(ROOT, 'apps/api');

const IMPORT = /^\s*(?:from\s+pharmaos_api\.cli_output\s+import|import\s+pharmaos_api\.cli_output)/;
const ENTRYPOINT = [
  /^if\s+__name__\s*==\s*["']__main__["']/m,
  /^(?:async\s+)?def\s+main\s*\(/m,
  /^(?:async\s+)?def\s+run_cli\s*\(/m,
];

/** A written exception: path -> reason. Empty today, and it may only hold what has one. */
const ALLOW = new Map([
  // 'apps/api/src/pharmaos_api/example.py': 'why this module is a command entrypoint in disguise',
]);

function walk(dir, out = []) {
  if (!existsSync(dir)) return out;
  let entries;
  try {
    entries = readdirSync(dir);
  } catch (err) {
    if (err && (err.code === 'EPERM' || err.code === 'EACCES')) return out;
    throw err;
  }
  for (const entry of entries) {
    if (
      entry === '__pycache__' ||
      entry === '.venv' ||
      entry === 'node_modules' ||
      entry.startsWith('.pytest-tmp-')
    ) {
      continue;
    }
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (entry.endsWith('.py')) out.push(full);
  }
  return out;
}

const rel = (file) => relative(ROOT, file).split('\\').join('/');

function isEntrypoint(path, text) {
  if (path.endsWith('/cli.py')) return true;
  if (path.startsWith('apps/api/scripts/')) return true;
  return ENTRYPOINT.some((re) => re.test(text));
}

export function reach(text, path) {
  const importers = [];
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    if (IMPORT.test(lines[i])) importers.push(i + 1);
  }
  if (importers.length === 0) return { importers, refused: [] };
  if (ALLOW.get(path) !== undefined) return { importers, refused: [] };
  if (isEntrypoint(path, text)) return { importers, refused: [] };
  return { importers, refused: importers.map((line) => `${path}:${line}`) };
}

if (process.argv.includes('--self-test')) {
  const arms = [
    [
      'apps/api/src/pharmaos_api/routers/stock.py',
      'from pharmaos_api.cli_output import say\n',
      true,
    ],
    ['apps/api/src/pharmaos_api/routers/stock.py', 'import pharmaos_api.cli_output\n', true],
    [
      'apps/api/src/pharmaos_api/services/x.py',
      'from pharmaos_api.cli_output import say\n\ndef main() -> int:\n    return 0\n',
      false,
    ],
    ['apps/api/src/pharmaos_catalog/cli.py', 'from pharmaos_api.cli_output import say\n', false],
    ['apps/api/scripts/tool.py', 'from pharmaos_api.cli_output import say\n', false],
    [
      'apps/api/src/pharmaos_api/services/x.py',
      'from pharmaos_api.cli_output import say\n\nif __name__ == "__main__":\n    pass\n',
      false,
    ],
    [
      'apps/api/src/pharmaos_api/services/x.py',
      'from pharmaos_api.cli_output import say\n\ndef run_cli() -> int:\n    return 0\n',
      false,
    ],
    ['apps/api/src/pharmaos_api/services/x.py', 'import logging\n', false],
  ];
  let bad = 0;
  for (const [path, text, shouldRefuse] of arms) {
    const refused = reach(text, path).refused.length > 0;
    if (refused !== shouldRefuse) {
      console.error(
        `SELF-TEST FAILED: ${path} ${JSON.stringify(text.split('\n')[0])} should ${shouldRefuse ? '' : 'not '}be refused`,
      );
      bad += 1;
    }
  }
  if (bad > 0) process.exit(1);
  console.log(`[check-cli-output-reach] self-test OK - ${arms.length} arms, both directions.`);
  process.exit(0);
}

const files = walk(API);
const findings = [];
let importerCount = 0;
const seen = new Set();
for (const file of files) {
  const path = rel(file);
  const { importers, refused } = reach(readFileSync(file, 'utf8'), path);
  if (importers.length > 0) {
    importerCount += 1;
    seen.add(path);
  }
  for (const r of refused) {
    findings.push(
      `${r}: imports pharmaos_api.cli_output, but this module is not a command entrypoint - a service or a router that writes to stdout is the print this exception replaced`,
    );
  }
}
for (const [path, reason] of ALLOW) {
  if (!seen.has(path)) {
    findings.push(
      `allowlist entry ${path} imports nothing from cli_output any more (${reason}) - delete it`,
    );
  } else if (!reason || !reason.trim()) {
    findings.push(`allowlist entry ${path} carries no reason`);
  }
}
// A GUARD OVER NOTHING IS NOT A PASS: if nothing imports cli_output, this check bounds nothing.
if (importerCount === 0) {
  console.error(
    'REFUSING: no module imports pharmaos_api.cli_output, so this guard bounds nothing.',
  );
  process.exit(2);
}
if (findings.length > 0) {
  console.error(`[check-cli-output-reach] ${findings.length} finding(s):`);
  for (const f of findings) console.error(`  - ${f}`);
  process.exit(1);
}
console.log(
  `[check-cli-output-reach] OK - ${importerCount} command entrypoint(s) may reach cli_output, ${files.length} python file(s) read, no service or router does.`,
);

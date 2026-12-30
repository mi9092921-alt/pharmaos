#!/usr/bin/env node
/**
 * Fill `script` in plant-audit.json from package.json, for every row that has none.
 *
 * WHY A SCRIPT AND NOT A PATCH. The register is JSON, so a patch to it conflicts on every tree that has its own
 * entries - measured 2026-12-19: the same one-row-per-gate fill conflicted on all four lane tips I tried, and a
 * conflict in a register is the one thing nobody should be resolving by hand at midnight. This is idempotent and
 * reads the command from the tree it runs on, so a lane gets its own package.json's commands rather than mine.
 *
 * WHAT IT DOES NOT DO. It never touches a row that already has a script, never invents a command for a gate
 * package.json does not define (it lists those instead), and never edits a plant story.
 *
 * Run: node tools/design-rules/backfill-plant-audit-scripts.mjs [--dry-run]
 * Exit 1 if a registered gate has no script and no package.json command to fill it with - a row that cannot be
 * made runnable by this tool needs a person, and saying so is the point.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const DRY = process.argv.includes('--dry-run');
const AUDIT = join(ROOT, 'tools/design-rules/plant-audit.json');
const PKG = join(ROOT, 'apps/web/package.json');

const README =
  'TWO COLUMNS, TWO DIFFERENT CLAIMS. `script` is the command that runs this gate: a row with a script is a ' +
  'gate, and check:gate-manifest fails on a row whose script is empty or missing, naming it. `plant` is the ' +
  'planted failure that should make it red: a row with a plant is a gate somebody has tried to defeat. A blank ' +
  'script is a BLANK COLUMN, not an unrunnable gate - measured 2026-12-19, the forty rows with no script on the ' +
  'lane trees all had their command in apps/web/package.json under the same name. The rows that genuinely do ' +
  'not run are the ones with a command the runner never calls, and those are invisible: six on the union tip. ' +
  "Read the runner's list, not only this file.";

const audit = JSON.parse(readFileSync(AUDIT, 'utf8'));
const scripts = JSON.parse(readFileSync(PKG, 'utf8')).scripts ?? {};

const filled = [];
const unfillable = [];
for (const [name, row] of Object.entries(audit)) {
  if (name.startsWith('_') || !row || typeof row !== 'object') continue;
  if (String(row.script ?? '').trim()) continue;
  if (scripts[name]) {
    row.script = scripts[name];
    filled.push(name);
  } else {
    unfillable.push(name);
  }
}
if (!audit._readme) audit._readme = README;

if (!DRY) writeFileSync(AUDIT, `${JSON.stringify(audit, null, 2)}\n`);

console.log(
  `plant-audit backfill: ${filled.length} row(s) filled from apps/web/package.json${DRY ? ' (dry run)' : ''}`,
);
if (filled.length) console.log(`  filled: ${filled.join(', ')}`);
if (unfillable.length) {
  console.log(`\n  no package.json command for: ${unfillable.join(', ')}`);
  console.log(
    "  A registered gate with no command anywhere is a person's decision, not a backfill.",
  );
  process.exit(1);
}
console.log(
  `  ${Object.keys(audit).filter((k) => !k.startsWith('_')).length} row(s) now carry a command or already had one`,
);

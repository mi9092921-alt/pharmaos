#!/usr/bin/env node
/**
 * The raw-value budget is a measurement, not a declaration.
 *
 * tools/design-rules/raw-value-budget.json records, per file, how many raw spacing and type values
 * the tree holds. It is the ratchet the design gate compares against, and until now it was edited by
 * hand: when the gate said "lower the budget to N" a person typed N, and when a new file appeared a
 * person added a line. That is how it drifted to declaring 23 across 13 files while the gate measured
 * 28 across 16, with four files holding raw values and no line at all. A hand-edited number that
 * describes code is a number that is wrong the first time somebody is in a hurry.
 *
 * So the file is written from the tree, by the same scan the gate runs (raw-values.mjs), and the
 * generator is the only writer:
 *
 *   node tools/design-rules/raw-value-budget.mjs           write the budget from the tree
 *   node tools/design-rules/raw-value-budget.mjs --check   regenerate to a temp path, diff, exit 1
 *   node tools/design-rules/raw-value-budget.mjs --print   print the measurement without writing
 *
 * The gate already refuses a budget that differs from its own measurement in either direction, so
 * --check is not a second rule: it is the same comparison, run against the artefact itself, which is
 * what a CI job or a reviewer wants when the question is "does this file still describe this code".
 *
 * WRITING IT IS A REVIEWED ACT, NOT A FIX. The number can only fall by fixing a site: a run of this
 * script after adding a raw value raises the budget, which is the shape the design gate rejects. Fix
 * the site, then write.
 */
/* the report is stdout. The path rule in eslint.config.mjs says this once for tools/**; a per-file directive
   here would be a second copy of it, and a directive that suppresses nothing is worse than none. */
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { compareBudget, measureRawValues } from './raw-values.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const FILE = 'tools/design-rules/raw-value-budget.json';

// AN EXCEPTION WITHOUT A REASON IS AN EXCEPTION THAT GETS RAISED AGAIN. A file whose raw values are
// legitimate - the prescription sheet prints to paper, where millimetres are the medium and a token would
// make a printed prescription inherit the screen's dark theme - needs its number to carry the sentence that
// justifies it, or the next lane sees fourteen raw values and "fixes" them. So a `_why` map is preserved
// across regenerations: the generator owns the counts and the tree owns the numbers, and the reason is
// written by a person and kept.
const render = (counts, why = {}) =>
  `${JSON.stringify({ ...(Object.keys(why).length ? { _why: why } : {}), ...counts }, null, 2)}\n`;

function main(argv) {
  const measured = measureRawValues(ROOT);
  // THE REASONS SURVIVE THE REGENERATION. Read the committed file first: whatever `_why` a person wrote
  // stays, and only the counts are replaced.
  let why = {};
  try {
    why = JSON.parse(readFileSync(join(ROOT, FILE), 'utf8'))._why ?? {};
  } catch {
    why = {};
  }
  const text = render(measured, why);

  if (argv.includes('--print')) {
    process.stdout.write(text);
    return 0;
  }

  if (argv.includes('--check')) {
    // Regenerate to a temp path and diff, so the check is the same code path as the write: a check
    // that compares in memory can agree with itself while the file on disk says something else.
    const scratch = mkdtempSync(join(tmpdir(), 'raw-value-budget-'));
    const fresh = join(scratch, 'raw-value-budget.json');
    writeFileSync(fresh, text);
    const committed = readFileSync(join(ROOT, FILE), 'utf8');
    if (committed === readFileSync(fresh, 'utf8')) {
      console.log(
        `✓ ${FILE} matches the tree: ${Object.values(measured).reduce((a, b) => a + b, 0)} raw value(s) in ${Object.keys(measured).length} file(s)`,
      );
      return 0;
    }
    let budget = {};
    try {
      budget = JSON.parse(committed);
    } catch (error) {
      console.error(`✖ ${FILE} is not valid JSON: ${error.message}`);
      return 1;
    }
    const { problems, measuredTotal, budgetTotal } = compareBudget(measured, budget);
    console.error(
      `✖ ${FILE} does not describe the tree: ${measuredTotal} measured, ${budgetTotal} declared`,
    );
    for (const problem of problems) console.error(`  ${problem}`);
    console.error(
      `  run node tools/design-rules/raw-value-budget.mjs --fix to regenerate it on purpose`,
    );
    return 1;
  }

  // READ-ONLY BY DEFAULT. This script used to write the budget whenever it was run with no flag, so a
  // lane that ran it to read its own numbers rewrote the tree - and the next lane to commit would carry
  // three other lanes' numbers with it. That is the same defect as a ratchet that can be raised by editing
  // a number: a gate that mutates what it measures cannot be trusted to report on it.
  if (!argv.includes('--fix')) {
    console.error(
      `REFUSING  no flag: writing ${FILE} rewrites the tree, so it has to be asked for. ` +
        `--check compares the committed budget with this tree and exits 1 when they differ; ` +
        `--fix regenerates it on purpose.`,
    );
    return 2;
  }

  writeFileSync(join(ROOT, FILE), text);
  console.log(
    `wrote ${FILE}: ${Object.values(measured).reduce((a, b) => a + b, 0)} raw value(s) in ${Object.keys(measured).length} file(s)`,
  );
  return 0;
}

process.exit(main(process.argv.slice(2)));

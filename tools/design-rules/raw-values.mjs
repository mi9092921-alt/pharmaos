// One measurement of the raw spacing and type values in the tree.
//
// The design gate compares them against a budget, and the budget file records them. Two scans of the
// same question is how the two answers start to disagree: the file said 23 across 13 files while the
// gate measured 28 across 16, and nothing could tell which number was the defect. So the scan lives
// here, the gate calls it, and tools/design-rules/raw-value-budget.mjs writes and checks the file
// from the same call.
//
// What counts as a raw value is decided in patterns.mjs: a bracketed utility whose inside is not a
// `var(--token)` reference. `rounded-[var(--radius-md)]` is the intended way to reach a CSS variable
// from a utility class; `text-[11px]` is the thing the budget exists to count.
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

import { classifyBracketed, stripCommentsKeepingLines } from './patterns.mjs';

/** The two trees the rule covers: the app's screens and the package's primitives. */
export const RAW_VALUE_ROOTS = ['apps/web/src', 'packages/ui/src'];

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry === 'node_modules' || entry === '.next') continue;
      walk(full, out);
    } else if (/\.(ts|tsx)$/.test(entry) && !/\.test\.(ts|tsx)$/.test(entry)) {
      out.push(full);
    }
  }
  return out;
}

/** Every file that can carry a utility class, as absolute paths. */
export function rawValueFiles(root) {
  return RAW_VALUE_ROOTS.flatMap((dir) => walk(join(root, dir)));
}

/**
 * The raw value count per file, keyed by repo-relative path and sorted, which is exactly the shape
 * the budget file has on disk. A file with none is absent rather than zero: a line of zeroes is a
 * line somebody has to keep deleting.
 */
export function measureRawValues(root) {
  const counts = {};
  for (const file of rawValueFiles(root)) {
    const { raw } = classifyBracketed(stripCommentsKeepingLines(readFileSync(file, 'utf8')));
    if (raw.length) counts[relative(root, file)] = raw.length;
  }
  return Object.fromEntries(Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)));
}

/**
 * Compare a measurement against the recorded budget, in both directions. A file over its number is a
 * new literal; a number over the file's count is a budget that was not lowered when the file was
 * cleaned, which is how an allowance starts. Both are problems, and each names the count to write.
 */
export function compareBudget(measured, budget) {
  const problems = [];
  for (const [file, count] of Object.entries(measured)) {
    const allowed = budget[file];
    if (allowed === undefined) {
      problems.push(`${file} declares ${count} raw value(s) and has no budget line`);
    } else if (count > allowed) {
      problems.push(`${file} declares ${count} raw values, budget ${allowed}`);
    } else if (count < allowed) {
      problems.push(
        `${file} declares ${count} raw values, budget ${allowed} - lower the budget to ${count}`,
      );
    }
  }
  for (const file of Object.keys(budget)) {
    if (!(file in measured)) {
      problems.push(
        `${file} has a budget of ${budget[file]} and no raw values at all - delete the line`,
      );
    }
  }
  return {
    problems,
    measuredTotal: Object.values(measured).reduce((sum, n) => sum + n, 0),
    budgetTotal: Object.values(budget).reduce((sum, n) => sum + n, 0),
    measuredFiles: Object.keys(measured).length,
    budgetFiles: Object.keys(budget).length,
  };
}

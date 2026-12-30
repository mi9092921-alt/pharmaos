/**
 * The ratchet rule, in one place.
 *
 * A budget file records, per file, how many findings are tolerated today. An entry whose file no
 * longer produces any hit is not a budget - it is a permanent allowance for a number that has
 * already been paid, and it will absorb the next defect that lands in that file without anyone
 * noticing. So a zero-hit entry is a failure: the entry goes in the commit that removed the last hit.
 *
 * This lived as four identical copies in check-display-formatting, check-logical-direction,
 * check-money-render and check-bidi-isolation. Four copies drift; the rule is one rule.
 *
 * @param {Record<string, number>} budget  file -> tolerated count
 * @param {Map<string, unknown[]>} byFile  file -> the hits found in it this run
 * @returns {string[]} one message per entry that should be deleted
 */
export function staleRatchetEntries(budget, byFile) {
  return Object.keys(budget)
    .filter((file) => !byFile.has(file))
    .map((file) => `${file} has a ratchet of ${budget[file]} and no hit left - delete the line`);
}

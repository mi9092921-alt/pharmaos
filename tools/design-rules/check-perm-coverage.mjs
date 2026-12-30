// Permission coverage gate: every permission code the system can emit has a word in both dictionaries,
// and every word in the dictionaries names a code the system can emit.
//
// THE POPULATION IS THE POINT. check:rawkeys scans rendered pages, so it can only see codes some harness
// fixture happens to produce - it saw the eight codes the roles fixtures carry, all of them translated,
// and was silent about the other fifty-three. A rendered scan cannot answer "is every code translated"
// because the answer depends on which codes were rendered. This gate asks the source of truth instead.
//
// THE SOURCE OF TRUTH is packages/shared/src/permissions.ts, whose header says so in its own words: the
// roles/permissions tables are seeded from PERMISSIONS on every migration run, and code always wins. The
// keys of that object are the codes a role can be granted. One of them is written as a computed key
// ([FINANCIAL_PERMISSION]) because the API imports the same constant, so the gate resolves simple string
// constants rather than matching only quoted keys - the first version of this check counted 60 codes and
// missed the sixty-first, which is exactly the defect it exists to find.
//
// BOTH DIRECTIONS. A code with no perm.* entry renders as `inventory.opening_approve` where a capability
// should be named. A perm.* entry with no code is a word for a capability the product cannot grant - dead
// weight that reads as coverage. Each is a finding.
//
// THE HEADINGS ARE NOT CODES. The roles screen groups its permission list, and those headings are keys
// (perm.group.inventory and friends) with no code behind them by design. They are excluded from the code
// comparison and checked instead against the namespaces the codes actually use, so a heading for a
// namespace that has no codes fails rather than sitting there looking translated.
//
// Usage: node tools/design-rules/check-perm-coverage.mjs [--self-test]
// Exit: 0 covered both ways, 1 a finding, 2 the gate could not read its population.

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..', '..');
const SOURCE = join(ROOT, 'packages/shared/src/permissions.ts');
const DICTIONARY = join(ROOT, 'apps/web/src/lib/i18n.ts');

const readOrRefuse = (path, what) => {
  try {
    return readFileSync(path, 'utf8');
  } catch (error) {
    console.error(`REFUSING a verdict: cannot read ${what} at ${path} (${error.message}).`);
    process.exit(2);
  }
};

/** The codes a role can be granted, from the file the seeder generates the tables from. */
export const readCodes = (source) => {
  const constants = new Map();
  for (const m of source.matchAll(
    /export const (\w+)\s*=\s*'([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)'/g,
  )) {
    constants.set(m[1], m[2]);
  }
  const start = source.indexOf('export const PERMISSIONS');
  if (start === -1) return { codes: [], reason: 'no PERMISSIONS object in the source of truth' };
  const block = source.slice(start);
  const codes = new Set();
  for (const line of block.split('\n')) {
    const quoted = line.match(/^\s{2}'([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)'\s*:/);
    const computed = line.match(/^\s{2}\[(\w+)\]\s*:/);
    if (quoted) codes.add(quoted[1]);
    else if (computed) {
      const resolved = constants.get(computed[1]);
      if (resolved) codes.add(resolved);
      else
        return {
          codes: [],
          reason: `a computed key [${computed[1]}] resolves to no string constant`,
        };
    }
  }
  return { codes: [...codes].sort() };
};

/** The perm.* entries in the web dictionaries, with how many dictionaries carry each. */
export const readWords = (dictionary, constants = new Map()) => {
  const words = new Map();
  for (const m of dictionary.matchAll(/'perm\.([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)'\s*:/g)) {
    words.set(m[1], (words.get(m[1]) ?? 0) + 1);
  }
  for (const m of dictionary.matchAll(/\[`perm\.\$\{(\w+)\}`\]\s*:/g)) {
    const resolved = constants.get(m[1]);
    if (resolved) words.set(resolved, (words.get(resolved) ?? 0) + 1);
  }
  return words;
};

/**
 * THE CATCH-ALL IS NOT A NAMESPACE HEADING. roles/page.tsx maps a permission's namespace to a
 * heading with a switch whose `default:` branch returns perm.group.other - it groups whatever a
 * namespace arrives that the switch does not name yet. The rule below asks whether a heading names
 * a namespace that has codes, and "other" never names one, so it is excluded by name rather than by
 * an allowlist entry, and the self-test proves that a real orphan heading still fails.
 *
 * Measured 22 Dec 2026: this was the gate's only finding, and it was the gate's own fallback being
 * counted as a claim.
 */
const CATCH_ALL_HEADING = 'group.other';

/** Every finding, in both directions. Pure, so --self-test can drive it with synthetic input. */
export const diff = (codes, words) => {
  const findings = [];
  const codeSet = new Set(codes);
  const headings = [...words.keys()].filter((word) => word.startsWith('group.'));
  const wordCodes = [...words.keys()].filter((word) => !word.startsWith('group.'));
  for (const code of [...codeSet].sort()) {
    if (!words.has(code)) {
      findings.push(
        `code with no perm.* word: ${code} - a role can be granted it and the roles screen prints the code`,
      );
    } else if (words.get(code) < 2) {
      findings.push(`code translated in one dictionary only: ${code} - ${words.get(code)} of 2`);
    }
  }
  for (const word of wordCodes.sort()) {
    if (!codeSet.has(word)) {
      findings.push(
        `perm.* word with no code in the catalogue: ${word} - a capability the product cannot grant`,
      );
    }
  }
  const namespaces = new Set([...codeSet].map((code) => code.split('.')[0]));
  for (const heading of headings.sort()) {
    if (heading === CATCH_ALL_HEADING) continue;
    const namespace = heading.slice('group.'.length);
    if (!namespaces.has(namespace)) {
      findings.push(
        `group heading for a namespace with no codes: ${heading} - nothing groups under it`,
      );
    }
  }
  return findings;
};

const SELF_TEST = () => {
  const arms = [
    [
      'equal sets pass',
      ['a.b', 'a.c'],
      new Map([
        ['a.b', 2],
        ['a.c', 2],
      ]),
      0,
    ],
    ['a code with no word', ['a.b', 'a.c'], new Map([['a.b', 2]]), 1],
    [
      'a word with no code',
      ['a.b'],
      new Map([
        ['a.b', 2],
        ['a.z', 2],
      ]),
      1,
    ],
    ['one dictionary only', ['a.b'], new Map([['a.b', 1]]), 1],
    [
      'a heading for a missing namespace',
      ['a.b'],
      new Map([
        ['a.b', 2],
        ['group.z', 2],
      ]),
      1,
    ],
    [
      'a heading for a live namespace',
      ['a.b'],
      new Map([
        ['a.b', 2],
        ['group.a', 2],
      ]),
      0,
    ],
    [
      'the catch-all heading groups a namespace nobody has named yet, so it is not a finding',
      ['a.b'],
      new Map([
        ['a.b', 2],
        ['group.other', 2],
      ]),
      0,
    ],
    [
      'excluding the catch-all does not excuse a real orphan heading',
      ['a.b'],
      new Map([
        ['a.b', 2],
        ['group.other', 2],
        ['group.zzz', 2],
      ]),
      1,
    ],
  ];
  let failed = 0;
  for (const [name, codes, words, expected] of arms) {
    const got = diff(codes, words).length;
    const ok = got === expected;
    if (!ok) failed += 1;
    console.log(`  ${ok ? 'ok  ' : 'FAIL'} ${name}: ${got} finding(s), expected ${expected}`);
  }
  if (failed > 0) {
    console.error(
      `perm-coverage self-test: ${failed} arm(s) did not behave - the gate cannot be trusted.`,
    );
    process.exit(1);
  }
  console.log(`perm-coverage self-test: ${arms.length} arm(s) behave.`);
  process.exit(0);
};

if (process.argv.includes('--self-test')) SELF_TEST();

const permissionSource = readOrRefuse(SOURCE, 'the permission source of truth');
const { codes, reason } = readCodes(permissionSource);
const permissionConstants = new Map();
for (const m of permissionSource.matchAll(
  /export const (\w+)\s*=\s*'([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)'/g,
)) {
  permissionConstants.set(m[1], m[2]);
}
if (reason) {
  console.error(`REFUSING a verdict: ${reason}.`);
  process.exit(2);
}
if (codes.length < 40) {
  console.error(
    `REFUSING a verdict: read ${codes.length} permission code(s) from the source of truth, which cannot be the catalogue. ` +
      'A population that lost its rows would pass every comparison below.',
  );
  process.exit(2);
}
const words = readWords(readOrRefuse(DICTIONARY, 'the web dictionaries'), permissionConstants);
const findings = diff(codes, words);
const translated = codes.filter((code) => (words.get(code) ?? 0) >= 2).length;
const headings = [...words.keys()].filter((word) => word.startsWith('group.')).length;
console.log(
  `perm-coverage: ${codes.length} code(s) in the catalogue, ${translated} translated in both dictionaries, ` +
    `${headings} group heading(s), ${findings.length} finding(s)`,
);
for (const finding of findings) console.log(`  ✖ ${finding}`);
if (findings.length > 0) {
  console.log(
    '  a code without a word prints as a code; a word without a code reads as coverage. Both are defects.',
  );
  process.exit(1);
}

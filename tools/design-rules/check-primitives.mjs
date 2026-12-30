#!/usr/bin/env node
/**
 * A shared style re-implemented per page is not a shared style.
 *
 * On 2026-12-18 the same defect arrived three times in different clothes: catalog and inventory wrote raw
 * `<th className="p-2 ...">` instead of using the DataTable, so the primitive's 600 never reached them and
 * eight and five headings stayed at the browser's 700; twelve files write a raw
 * `<input type="checkbox" className="size-4">`, so the control boundary no token change can reach belongs
 * to the browser in twelve places and none of them is reviewed; and a page that writes its own table gets
 * a heading weight, a sticky header and a border that the primitive was built to own.
 *
 * THE RULE: in apps/web/src, a table heading and a checkbox come from the primitives. packages/ui is where
 * the primitives live, so it is not scanned.
 *
 * WHAT THIS IS NOT: a style opinion about markup. Each finding is a place where a change to the primitive
 * will not reach, which is the defect - not the tag itself.
 *
 * USAGE
 *   node tools/design-rules/check-primitives.mjs                  the rule
 *   node tools/design-rules/check-primitives.mjs --inventory      every site, grouped
 *   node tools/design-rules/check-primitives.mjs --ratchet FILE   fail only above the recorded counts
 *   node tools/design-rules/check-primitives.mjs --write-ratchet FILE
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';

import { stripCommentsKeepingLines } from './patterns.mjs';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const argv = process.argv.slice(2);
const value = (n) => {
  const i = argv.indexOf(n);
  return i === -1 ? null : argv[i + 1];
};

const RULES = [
  {
    name: 'raw-th',
    re: /<th[\s>]/,
    why: 'a table heading belongs to the DataTable, which owns its weight, sticky band and border',
  },
  {
    name: 'raw-checkbox',
    re: /type="checkbox"/,
    // THE MESSAGE ASSERTED A STATE THE TREE DID NOT HAVE. It said "there is no Checkbox primitive yet" long
    // after packages/ui/src/checkbox.tsx existed - written for the POS customer line - and the lane building
    // the privacy screen read it, nearly built a second Checkbox, and only caught it by looking. A gate
    // message that describes the tree wrongly is the same defect as a verdict that names nothing: the
    // reader trusts it instead of the code.
    why: 'a checkbox belongs to the Checkbox primitive (packages/ui/src/checkbox.tsx), which owns the box, the size, the focus ring and the accent; a raw type="checkbox" is a control boundary no token change reaches',
  },
];

const files = execSync(
  `grep -rl "<th\\|type=\\"checkbox\\"" ${ROOT}/apps/web/src --include='*.tsx' || true`,
  {
    encoding: 'utf8',
  },
)
  .split('\n')
  .filter(Boolean);

const findings = [];
for (const file of files) {
  const rel = file.replace(`${ROOT}/`, '');
  if (rel.includes('.test.')) continue;
  // COMMENTS ARE NOT CODE. The first run of this check after the catalogue migration counted the
  // comment that explains the migration - "ten <th>" - as a raw table heading, so the page that had
  // just gone to zero read as one. Same defect the date check had an hour earlier.
  const source = stripCommentsKeepingLines(readFileSync(file, 'utf8'));
  for (const rule of RULES) {
    const count = (source.match(new RegExp(rule.re.source, 'g')) || []).length;
    if (count > 0) findings.push({ where: rel, rule: rule.name, count, why: rule.why });
  }
}

if (argv.includes('--self-test')) {
  // Both directions against a synthetic file: a raw <th> and a raw checkbox must be found, and the
  // primitive's own markup must not be. The detector is a regex over source, so the plant can be too.
  const planted = '<table><tr><th>x</th></tr><input type="checkbox" /></table>';
  const clean = '<DataTable columns={cols} rows={rows} />';
  const caught = RULES.filter((r) => new RegExp(r.re.source).test(planted)).length;
  const quiet = RULES.filter((r) => new RegExp(r.re.source).test(clean)).length;
  const ok = caught === RULES.length && quiet === 0;
  console.log(
    `self-test: planted violation caught by ${caught}/${RULES.length} rule(s), clean primitive markup flagged ${quiet} time(s) - ${ok ? 'both directions pass' : 'FAILED'}`,
  );
  process.exit(ok ? 0 : 1);
}

const byRule = (name) => findings.filter((f) => f.rule === name);

if (argv.includes('--inventory')) {
  for (const rule of RULES) {
    const rows = byRule(rule.name);
    const total = rows.reduce((n, r) => n + r.count, 0);
    console.log(`\n${rule.name}: ${total} site(s) in ${rows.length} file(s) - ${rule.why}`);
    for (const r of rows) console.log(`  ${String(r.count).padStart(3)}  ${r.where}`);
  }
  process.exit(0);
}

const writePath = value('--write-ratchet');
if (writePath) {
  const out = {};
  for (const r of findings) out[`${r.rule}:${r.where}`] = r.count;
  writeFileSync(resolve(ROOT, writePath), `${JSON.stringify(out, null, 2)}\n`);
  console.log(`primitives: wrote ${findings.length} recorded site(s) to ${writePath}`);
  process.exit(0);
}

const ratchetPath = value('--ratchet');
if (ratchetPath) {
  const file = resolve(ROOT, ratchetPath);
  // THE RATCHET FILE CARRIES ITS OWN REASONS. Its documented shape is {why, accepted_at,
  // accepted_raises, debt, entries}; a bare map is still accepted so an older file keeps working.
  const raw = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : {};
  const recorded = raw.entries ?? raw;
  const fresh = findings.filter((f) => (recorded[`${f.rule}:${f.where}`] ?? 0) < f.count);
  const fixed = Object.keys(recorded).filter(
    (k) => !findings.some((f) => `${f.rule}:${f.where}` === k),
  );
  if (fixed.length)
    console.log(
      `primitives: ${fixed.length} recorded site(s) are gone - lower the ratchet with --write-ratchet`,
    );
  if (fresh.length === 0) {
    console.log(
      `primitives: ${findings.length} site(s), all recorded (${Object.keys(recorded).length} in ${ratchetPath})`,
    );
    process.exit(0);
  }
  console.log('\nA shared primitive re-implemented per page:');
  for (const f of fresh) console.log(`  ${f.count} x ${f.rule} in ${f.where} - ${f.why}`);
  process.exit(1);
}

if (findings.length === 0) {
  console.log('primitives: no page re-implements the table heading or the checkbox');
  process.exit(0);
}
console.log('A shared primitive re-implemented per page:');
for (const f of findings) console.log(`  ${f.count} x ${f.rule} in ${f.where} - ${f.why}`);
process.exit(1);

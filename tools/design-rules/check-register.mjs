#!/usr/bin/env node
/**
 * One register across the product: MSA, not Egyptian colloquial Arabic.
 *
 * THE RULE, stated once (packages/ui/src/register.md): every sentence the product says to a
 * pharmacist is written in Modern Standard Arabic. The interface is Arabic-first, and a product
 * that switches register between screens reads as though two different companies wrote it.
 *
 * THE COUNTER-EXAMPLE, which is why the rule is safe to apply: «كود» is an identifier - a device,
 * a branch, an activity, a shelf, a barcode - and «رمز» is a one-time or secret code. A branch code
 * from ETA is neither secret nor one-time, so «رمز الفرع» would be wrong. A rule without its
 * counter-example is a rule that will be over-applied.
 *
 * WHAT THIS CHECK IS, AND IS NOT. It is not a style linter over vocabulary. It reads the
 * DISCRIMINATING forms only - the Egyptian particles and verb prefixes, the ones that cannot appear
 * in a correct MSA sentence - because a marker list built from vocabulary reports sixty sentences
 * and is switched off within a week. Each hit is a SENTENCE TO REVIEW, not a failure: the reviewer
 * either rewrites it or records why it stays.
 *
 * INVENTORY BEFORE FIXES: the first run of this check reported 3 sentences, and all three were
 * rewritten in the commit that landed it. The ratchet records the keys, so a new one is a finding.
 *
 * WHAT DOES NOT COUNT:
 *   the English block     i18n.ts carries en-GB values; only Arabic strings are read
 *   identifiers           «كود الفرع», «كود النشاط», «كود الجهاز», «الباركود»: see the counter-example
 *   MSA look-alikes       «تبقى», «كما هي», «يبقى القرار», «بيانات», «هيئة»: the whitelist in
 *                         register.mjs, proven by a self-test case in both directions
 *
 * USAGE
 *   node tools/design-rules/check-register.mjs                  the rule: exit 1 on any hit
 *   node tools/design-rules/check-register.mjs --inventory      every hit with its sentence
 *   node tools/design-rules/check-register.mjs --ratchet FILE   fail only above the recorded keys
 *   node tools/design-rules/check-register.mjs --write-ratchet FILE
 *   node tools/design-rules/check-register.mjs --self-test      prove the detector in both directions
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';
import { findRegisterHits, SELF_TESTS } from './register.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const I18N = join(ROOT, 'apps/web/src/lib/i18n.ts');

const argv = process.argv.slice(2);
const flag = (name) => argv.includes(name);
const value = (name) => {
  const i = argv.indexOf(name);
  return i === -1 ? null : argv[i + 1];
};

/** Every `'key': 'value'` pair in i18n.ts whose value carries Arabic letters. */
function arabicStrings(file) {
  const text = readFileSync(file, 'utf8');
  const out = [];
  const re = /'([a-zA-Z0-9_.-]+)'\s*:\s*\n?\s*'((?:[^'\\]|\\.)*)'/g;
  const CONT = /^\s*\+\s*'((?:[^'\\]|\\.)*)'/;
  let m;
  while ((m = re.exec(text)) !== null) {
    const [, key, first] = m;
    // A VALUE SPLIT ACROSS LITERALS IS ONE SENTENCE, and this reader used to see only its first half.
    // audit.chain_seals_missing_desc is written as two concatenated literals, and the Egyptian half sat
    // in the second one where this loop never looked - so the gate passed a sentence whose own text it
    // had truncated. The continuation is consumed here and the lastIndex is advanced past it, so a key
    // cannot be counted twice.
    let raw = first;
    let cursor = m.index + m[0].length;
    let next = CONT.exec(text.slice(cursor));
    while (next !== null) {
      raw += next[1];
      cursor += next[0].length;
      re.lastIndex = cursor;
      next = CONT.exec(text.slice(cursor));
    }
    if (!/[\u0600-\u06FF]/.test(raw)) continue;
    const line = text.slice(0, m.index).split('\n').length;
    out.push({ key, line, value: raw.replace(/\\'/g, "'") });
  }
  return out;
}

if (flag('--self-test')) {
  let failed = 0;
  for (const [text, want] of SELF_TESTS) {
    const hits = findRegisterHits(text);
    const ok = want === null ? hits.length === 0 : hits.some((h) => h.marker === want);
    if (!ok) {
      failed += 1;
      console.log(
        `FAIL want=${want ?? 'none'} got=${hits.map((h) => h.marker).join(',') || 'none'}`,
      );
      console.log(`     ${text}`);
    }
  }
  console.log(
    failed === 0
      ? `self-test: ${SELF_TESTS.length}/${SELF_TESTS.length} pass`
      : `self-test: ${failed} failing`,
  );
  process.exit(failed === 0 ? 0 : 1);
}

if (!existsSync(I18N)) {
  console.error(`register: cannot find ${I18N}`);
  process.exit(2);
}

const findings = [];
for (const { key, line, value } of arabicStrings(I18N)) {
  const hits = findRegisterHits(value);
  if (hits.length === 0) continue;
  findings.push({
    key,
    line,
    markers: [...new Set(hits.map((h) => h.word))],
    sentence: value,
  });
}

// EVERY GATE COUNTS WHAT IT LOOKED AT, AND A COUNT OF ZERO REFUSES A VERDICT. This gate reads
// i18n.ts with a regex and passed on "0 sentence(s), all recorded": zero sentences means the reader
// stopped matching the file, not that the register is clean. The count is the evidence.
if (findings.length === 0) {
  console.error(
    `✖ REFUSING: looked for Arabic sentences in ${I18N}, found none - the register gate reads ` +
      'that file with a regex, and a reader that matches nothing is not a clean register.',
  );
  process.exit(2);
}

const ratchetPath = value('--ratchet');
const writePath = value('--write-ratchet');

if (writePath) {
  const out = {};
  for (const f of findings.sort((a, b) => a.key.localeCompare(b.key))) out[f.key] = 1;
  writeFileSync(resolve(ROOT, writePath), `${JSON.stringify(out, null, 2)}\n`);
  console.log(`register: wrote ${findings.length} keys to ${writePath}`);
  process.exit(0);
}

const show = (list, title) => {
  console.log(`\n${title} (${list.length})`);
  for (const f of list) {
    console.log(`  apps/web/src/lib/i18n.ts:${f.line}  ${f.key}`);
    console.log(`    markers: ${f.markers.join(', ')}`);
    console.log(`    ${f.sentence.length > 150 ? `${f.sentence.slice(0, 150)}…` : f.sentence}`);
  }
};

if (flag('--inventory')) {
  show(findings, 'register: sentences to review');
  process.exit(0);
}

if (ratchetPath) {
  const file = resolve(ROOT, ratchetPath);
  // A RATCHET THAT COULD NOT BE READ IS NOT AN EMPTY RATCHET. This used to fall back to `{}` when the
  // path did not resolve - and the path resolves against the REPO ROOT, so running the gate from
  // apps/web with a `../../` path read a file that does not exist and printed "NEW sentences in a
  // non-MSA register (30)" exit 1: a confident red about the gate's own argument, nearly written up as
  // a defect in the tree. Measured 30 Dec 2026, in the hands of the person who had just widened this
  // gate's marker list. A missing ratchet refuses with exit 2 and says which path it looked at.
  if (!existsSync(file)) {
    console.error(
      `register: refusing to judge against a ratchet that is not there: ${file} does not exist. ` +
        `--ratchet resolves against the repo root (${ROOT}), not against the directory you ran from.`,
    );
    process.exit(2);
  }
  const recorded = JSON.parse(readFileSync(file, 'utf8'));
  const known = new Set(Object.keys(recorded));
  const fresh = findings.filter((f) => !known.has(f.key));
  const fixed = [...known].filter((k) => !findings.some((f) => f.key === k));
  if (fixed.length)
    console.log(
      `register: ${fixed.length} recorded sentence(s) no longer hit - lower the ratchet with --write-ratchet`,
    );
  if (fresh.length === 0) {
    console.log(
      `register: ${findings.length} sentence(s), all recorded (${known.size} in ${ratchetPath})`,
    );
    process.exit(0);
  }
  show(fresh, 'register: NEW sentences in a non-MSA register');
  console.log(
    '\nEach one is a sentence to review, not a failure: rewrite it, or record why it stays.',
  );
  process.exit(1);
}

show(findings, 'register: sentences to review');
process.exit(findings.length === 0 ? 0 : 1);

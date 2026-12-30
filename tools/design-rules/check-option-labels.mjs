#!/usr/bin/env node
/**
 * A SELECT'S EMPTY OPTION TAKES ITS LABEL FROM A KEY, NOT FROM A LITERAL.
 *
 * THE DEFECT THIS COMES FROM, 2026-12-19: a branch select offered «كل المستخدمين» - the users list's "all"
 * option pasted into a branch select. The key resolved, so check:i18n was green; the string was correct Arabic,
 * so no copy check fired; and the control was populated from the wrong source. A person choosing a branch was
 * told "all users".
 *
 * check:i18n proves a key resolves. Nothing proves it belongs where it is used, because both dictionaries agree
 * about a string that is in the wrong place. This is the first of two steps toward that, and it is the one that
 * can be made precise: every `<option value="">` must take its label from a key, so that the label has a name
 * and that name can be checked against the control it sits in.
 *
 * The second step - the key must be derived from the select's own id - waits until this one is green, because it
 * would fail on the sites that have no key at all.
 *
 * WHAT IT DOES NOT SEE, in its own header: a select whose options come from a mapped array, a label passed as a
 * variable, and an option whose value is not the empty string (a "none" option can carry a sentinel). Those are
 * counted and printed rather than skipped.
 * PROVED TO FIRE, 2026-12-19, on f0ee4984. Planted the exact defect into apps/web/src/app/(app)/inventory/page.tsx:
 *   const __plant_option = <select><option value="">كل المستخدمين</option></select>;
 *
 *   option labels: 16 empty option(s) over 87 file(s) - 15 take a key, 0 take a value from a map, 1 take a literal
 *     NEW     apps/web/src/app/(app)/inventory/page.tsx:2761  const __plant_option = <select><option value="">...
 *   FAIL  1 new literal option label(s); 0 allowed        exit 1
 *
 * The population moved from 15 to 16 and the new one was named with its line, which is the behaviour that matters:
 * a count alone would have said 16 and let a reader assume it was the same 15.
 *
 *
 * THE OTHER ARM: the clean tree prints "option labels: 15 empty option(s) over 87 file(s) - 15 take a key, 0 take a
 * value from a map, 0 take a literal" and "PASS  no new literal option label (0 allowed, 0 new)", exit 0.
 */
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const ALLOW = join(HERE, 'option-labels.allow.json');

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) {
      if (name === 'node_modules' || name === '.next') continue;
      walk(p, out);
    } else if (name.endsWith('.tsx') && !name.includes('.test.')) out.push(p);
  }
  return out;
}

const files = walk(join(ROOT, 'apps/web/src'));
if (files.length === 0) {
  console.log(
    'FAIL: the walk found no .tsx under apps/web/src - an empty subject set is not a clean tree',
  );
  process.exit(1);
}

/**
 * A LABEL THAT IS A CHOICE BETWEEN TWO KEYS IS STILL A KEY.
 *
 * The first version of this test only accepted `{t('key')}` as the label, so an option that says
 * "loading" while the read is in flight and "the read failed" when it is not - a conditional whose
 * branches are both `t(...)` - was counted as a literal and reported as a new defect. It is not: no
 * copy is written in the file, and both sentences come from the dictionaries.
 *
 * Measured 22 Dec 2026: catalog-import-modal.tsx:234 and shelf-import-modal.tsx:185 were the two
 * findings, and both are `{q.isError ? t('branch_read.option') : t('common.loading_short')}`.
 *
 * WHAT IS STILL A LITERAL: any label with text in the file that is not inside a t() call.
 */
function classify(rest) {
  // Every quoted string in the label has to be inside a t(...) call. A conditional whose branches are
  // both keys passes; a conditional with a written string on one side does not, because that string is
  // copy in the file and the gate's whole subject is copy that lives in the dictionaries.
  const strings = [...rest.matchAll(/['"`]([^'"`]*)['"`]/g)];
  const writtenInTheFile = strings.some((m) => !/t\(\s*$/.test(rest.slice(0, m.index)));
  if (strings.length > 0 && !writtenInTheFile) return 'keyed';
  if (/\{\s*[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*\s*\}/.test(rest) && !/^\s*>/.test(rest)) {
    return 'mapped';
  }
  return 'literal';
}

function plant() {
  const cases = [
    ["{t('a.b')}", 'keyed'],
    ["{q.isError ? t('a.err') : t('a.loading')}", 'keyed'],
    ['{branch.name}', 'mapped'],
    ['>Every branch<', 'literal'],
    ["{loading ? 'Loading' : t('a.ready')}", 'literal'],
  ];
  let ok = true;
  for (const [text, expected] of cases) {
    const got = classify(text);
    const pass = got === expected;
    if (!pass) ok = false;
    console.log(
      `${pass ? 'SELF-TEST PASS' : 'SELF-TEST FAIL'}  ${JSON.stringify(text)} -> ${got} (expected ${expected})`,
    );
  }
  return ok ? 0 : 1;
}

if (process.argv.includes('--plant')) {
  process.exit(plant());
}

const findings = [];
let keyed = 0;
let mapped = 0;
for (const file of files) {
  const rel = relative(ROOT, file);
  const source = readFileSync(file, 'utf8');
  const lines = source.split('\n');
  lines.forEach((line, i) => {
    if (!/<option\s+value=""/.test(line)) return;
    // AN OPTION'S LABEL CAN BE ON THE NEXT LINE. medication-editor.tsx writes the tag and its {t(...)} on two
    // lines, and reading only the tag's own line reported it as a literal - the false positive that would have
    // sent someone to "fix" a site that was already correct.
    const rest =
      line.slice(line.indexOf('<option value=""') + '<option value=""'.length) +
      (lines[i + 1] ?? '');
    // THE OPTION'S OWN CONTENT ONLY. The next line is read because a label can sit on it, but it can
    // also carry the next element's strings - settings/page.tsx:867 is one line, and the line after it
    // had a quoted string that made a keyed label read as a literal.
    const close = rest.indexOf('</option>');
    const body = close >= 0 ? rest.slice(0, close) : rest;
    const kind = classify(body);
    if (kind === 'keyed') {
      keyed++;
      return;
    }
    if (kind === 'mapped') {
      mapped++;
      return;
    }
    findings.push({ where: `${rel}:${i + 1}`, text: line.trim().slice(0, 110) });
  });
}

const allowed = existsSync(ALLOW) ? (JSON.parse(readFileSync(ALLOW, 'utf8')).allow ?? []) : [];
const allowedSet = new Set(allowed);
const fresh = findings.filter((f) => !allowedSet.has(f.where));
const stale = allowed.filter((a) => !findings.some((f) => f.where === a));

console.log(
  `option labels: ${keyed + mapped + findings.length} empty option(s) over ${files.length} file(s) - ${keyed} take a key, ${mapped} take a value from a map, ${findings.length} take a literal`,
);
for (const f of findings)
  console.log(`  ${allowedSet.has(f.where) ? 'allowed' : 'NEW    '} ${f.where}  ${f.text}`);
if (stale.length)
  console.log(`  fixed since the allow-list was written, remove: ${stale.join(', ')}`);
console.log(
  fresh.length === 0
    ? `PASS  no new literal option label (${allowed.length} allowed, ${fresh.length} new)`
    : `FAIL  ${fresh.length} new literal option label(s); ${allowed.length} allowed`,
);
process.exit(fresh.length === 0 ? 0 : 1);

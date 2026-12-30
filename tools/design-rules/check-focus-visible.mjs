#!/usr/bin/env node
/**
 * A control that removes the browser's focus outline must put something visible in its place.
 *
 * The defect, measured by the catalogue lane on 2026-12-18: the search field's only focus cue was its
 * 1px border going from #e2e8f0 to #2563eb, with `focus:outline-none` on the input. A keyboard user
 * could not see where focus was at all - WCAG 2.4.7 failing outright, and a different defect from a
 * resting border that is merely hard to see.
 *
 * THE RULE IS STRUCTURAL, NOT VOCABULARY: in one class list, `focus:outline-none` (or
 * `focus-visible:outline-none`) must be accompanied by a ring on the same state. It is the pairing that
 * matters, which is why this reads the class string as a set of tokens rather than searching for a word.
 *
 * A WRAPPER'S `focus-within:ring` COUNTS, and it has to: a transparent input inside a bordered wrapper
 * cannot carry its own ring without drawing a second rounded rectangle inside the first. So a class list
 * that removes the outline is covered when the SAME FILE declares a focus-within ring within a few lines
 * of it - proximity, not a whitelist, which is the same shape as the duplicate detector's landmark rule.
 *
 * WHAT IT STILL CANNOT SEE: a focus indicator built from a border or a shadow rather than a ring. That is
 * a finding here, deliberately: the fix is to use the ring the rest of the product uses.
 *
 * USAGE
 *   node tools/design-rules/check-focus-visible.mjs            the rule: exit 1 on any finding
 *   node tools/design-rules/check-focus-visible.mjs --inventory every class list that removes the outline
 */
import { readFileSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');

// THE POPULATION IS CLASS LISTS, NOT ASSERTIONS ABOUT THEM. A test that asserts a control carries
// `focus:outline-none` beside its ring quotes the class list without being one, and this gate reported the
// assertion in packages/ui/src/input.test.tsx as a control with no ring - the rule flagging correct work,
// which costs as much as the defect it exists for. Test files are excluded by name.
const files = execSync(
  `grep -rl "outline-none" ${ROOT}/apps/web/src ${ROOT}/packages/ui/src --include='*.tsx' || true`,
  { encoding: 'utf8' },
)
  .split('\n')
  .filter(Boolean)
  .filter((file) => !/\.test\.tsx?$/.test(file));

const findings = [];
for (const file of files) {
  const source = readFileSync(file, 'utf8');
  source.split('\n').forEach((line, i) => {
    if (!line.includes('outline-none')) return;
    if (line.trim().startsWith('//') || line.trim().startsWith('*')) return;
    const removes = /focus(-visible)?:outline-none/.test(line);
    if (!removes) return;
    // A ring on the same state, in the same class list.
    const rings =
      /focus(-visible)?:ring(-inset)?(-[0-9])?/.test(line) || /focus(-visible)?:ring-\[/.test(line);
    const where = file.replace(`${ROOT}/`, '');
    if (rings) return;
    // A wrapper's focus-within ring, declared near the element it wraps, is the product's answer for a
    // transparent control inside a bordered container.
    const near = source
      .split('\n')
      .slice(Math.max(0, i - 20), i + 2)
      .join('\n');
    if (/focus-within:ring/.test(near)) return;
    findings.push({ where, line: i + 1, text: line.trim().slice(0, 120) });
  });
}

if (process.argv.includes('--inventory')) {
  console.log(`focus-visible: ${findings.length} class list(s) remove the outline with no ring`);
  for (const f of findings) console.log(`  ${f.where}:${f.line}\n    ${f.text}`);
  process.exit(findings.length === 0 ? 0 : 1);
}

if (findings.length === 0) {
  // THE POPULATION: the grep lists the files that remove the outline, which is the whole set this rule
  // is about. A green that does not say how many files it looked at covers a set nobody can name.
  console.log(
    `focus-visible: ${files.length} file(s) remove the outline and every one has a ring beside it`,
  );
  process.exit(0);
}
console.log(
  `focus-visible: ${files.length} file(s) remove the outline, ${findings.length} with nothing in its place`,
);
for (const f of findings) console.log(`  ${f.where}:${f.line}\n    ${f.text}`);
console.log(
  '\nA keyboard user cannot see where focus is. Put the product ring (focus-visible:ring-2 focus-visible:ring-primary-500) on the same element, or on the wrapper with focus-within.',
);
process.exit(1);

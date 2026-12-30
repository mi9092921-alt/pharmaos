/**
 * Field-association gate: a visible label must name its control.
 *
 * A bare <Label> beside an <Input> looks labelled and is not. With no htmlFor and
 * no id the two are only visually adjacent: a screen reader announces an unnamed
 * edit field, and clicking the label does not focus the input. That is not
 * cosmetic on the screen where a pharmacist corrects stock - it is the difference
 * between a labelled control and two things that happen to sit near each other.
 *
 * The fix is the Field primitive, which owns one id, the htmlFor and the
 * aria-describedby for the hint and the error. A control can also be associated
 * by aria-label or aria-labelledby when a Field would restructure the layout (a
 * toolbar select, a scan box beside its button) - the gate accepts any of the
 * three, because the point is that the control HAS a name, not that it got one a
 * particular way.
 *
 * WHAT THIS GATE DOES NOT ACCEPT, and it is the first thing people get wrong: a
 * <Label htmlFor="x"> beside an <Input id="x">. That is a valid association in
 * HTML and a screen reader honours it, but the check below reads the CONTROL's
 * own opening tag for aria-label or aria-labelledby, so htmlFor plus a matching
 * id fails here. Wrap the pair in a Field, or name the control with
 * aria-label/aria-labelledby as well. pos-drawer-gate.tsx hit exactly this: a
 * correct pair, flagged, and the fix was one aria-label on the input rather than
 * a restructuring.
 *
 * Deliberately not a parser. It reads what it can see - a <Label> followed by a
 * sibling control, outside any Field - and it prints the count per file so the
 * number falling is the progress bar for the migration. It cannot see a control
 * that a conditional renders three lines later; those are caught by the rule the
 * gate is built on, which is the rule a reviewer applies by eye.
 */
import { readFileSync, readdirSync, writeFileSync, existsSync } from 'node:fs';
import { stripCommentsKeepingLines as stripComments } from '../../../tools/design-rules/patterns.mjs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const APP = dirname(dirname(fileURLToPath(import.meta.url)));
const SRC = join(APP, 'src');
const RATCHET_FILE = join(APP, 'scripts/field-association.ratchet.json');

const walk = (dir) =>
  readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return walk(path);
    return /\.tsx$/.test(entry.name) && !/\.test\.tsx$/.test(entry.name) ? [path] : [];
  });

const CONTROL = /^\s*<(Input|Select|DateInput|Textarea)\b/;

/** The opening tag of the first element in `text`, braces and all. */
function openingTag(text) {
  let depth = 0;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (ch === '{') depth += 1;
    else if (ch === '}') depth -= 1;
    else if (ch === '>' && depth === 0) return text.slice(0, i + 1);
  }
  return text;
}
const ASSOCIATED = /\baria-label(ledby)?\s*=/;

/** Spans of every <Field ...>…</Field> in the file, by counting nesting. */
function fieldSpans(text) {
  const spans = [];
  const open = /<Field\b/g;
  let match;
  while ((match = open.exec(text)) !== null) {
    let depth = 1;
    let index = match.index + match[0].length;
    while (depth > 0 && index < text.length) {
      const nextOpen = text.indexOf('<Field', index);
      const nextClose = text.indexOf('</Field>', index);
      if (nextClose === -1) break;
      if (nextOpen !== -1 && nextOpen < nextClose) {
        depth += 1;
        index = nextOpen + 6;
      } else {
        depth -= 1;
        index = nextClose + 8;
      }
    }
    spans.push([match.index, index]);
  }
  return spans;
}

const offenders = [];
// EVERY GATE COUNTS WHAT IT LOOKED AT, AND A COUNT OF ZERO REFUSES A VERDICT. Until now this gate
// failed on an empty walk only by accident: every ratchet entry went stale and the staleness check
// fired. A guard that depends on the ratchet being non-empty is content, not a decision, so the
// count is checked here as well.
const scanned = walk(SRC);
if (scanned.length === 0) {
  console.error(
    `✖ REFUSING: looked for label/control pairs in ${relative(APP, SRC)}, found no files at all`,
  );
  process.exit(2);
}
// --plant runs one synthetic source through the same scan, so the gate has been shown to report the pair it
// exists for rather than only the pairs the product happens to contain. The pair below is the one the header
// calls the first thing people get wrong: a Label and a control that look associated and are not.
const PLANT = process.argv.includes('--plant');
const PLANT_SOURCE = `
export function Planted() {
  return (
    <div>
      <Label>الكمية</Label>
      <Input value="1" onChange={() => {}} />
    </div>
  );
}
`;
// The second shape, because it is the one that shipped: a wrapper div between the label and the field.
const PLANT_WRAPPED = `
export function PlantedWrapped() {
  return (
    <div>
      <Label>العميل</Label>
      <div className="relative mt-1">
        <Input value="" onChange={() => {}} />
      </div>
    </div>
  );
}
`;
function scanSource(file, source) {
  const found = [];
  if (!source.includes('<Label')) return found;
  const spans = fieldSpans(source);
  const label = /<Label\b[\s\S]*?<\/Label>/g;
  let match;
  while ((match = label.exec(source)) !== null) {
    const inside = spans.some(([start, end]) => match.index > start && match.index < end);
    if (inside) continue;
    let after = source.slice(match.index + match[0].length);
    // A WRAPPER BETWEEN THE LABEL AND THE CONTROL IS STILL THE SAME PAIR. The POS customer field was
    // `<Label>` then `<div className="relative mt-1">` then `<Input>`, and this gate read the div,
    // found no control, and reported 0 unassociated labels in 89 files while that field had no name
    // at all. A `<div>`/`<span>` opening tag carrying no aria of its own is layout, not a boundary, so
    // one of them is stepped over - one, not a loop: a control two wrappers down is a structure the
    // gate should not pretend to read.
    const wrapper = /^\s*<(div|span)\b[^>]*>/.exec(after);
    if (wrapper && !ASSOCIATED.test(wrapper[0])) after = after.slice(wrapper[0].length);
    if (!CONTROL.test(after)) continue;
    // htmlFor PLUS A MATCHING id IS THE ASSOCIATION THIS GATE SAYS IT IS. The header calls that pair
    // valid and the code only looked for aria-label on the control, so a correct pair was counted as an
    // offender - and once the wrapper rule above let this gate see past a layout div, a correct pair in
    // login/page.tsx turned a green gate red for a file whose label does name its input. The match is
    // exact and local: the label's own htmlFor value against the control's own id.
    const htmlFor = /\bhtmlFor="([^"]+)"/.exec(match[0]);
    if (htmlFor && new RegExp(`\\bid="${htmlFor[1]}"`).test(openingTag(after))) continue;
    // The control's own opening tag decides whether it already has a name. The
    // tag ends at the first ">" that is not inside braces: an arrow function in
    // onChange contains one, and cutting there would read a correctly labelled
    // control as unlabelled because its aria-label came after the handler.
    const tag = openingTag(after);
    if (ASSOCIATED.test(tag)) continue;
    const line = source.slice(0, match.index).split('\n').length;
    found.push({
      file: relative(APP, file),
      line,
      label: match[0].replace(/\s+/g, ' ').slice(0, 70),
    });
  }
  return found;
}

for (const file of scanned) {
  offenders.push(...scanSource(file, stripComments(readFileSync(file, 'utf8'))));
}

if (PLANT) {
  const planted = scanSource(join(SRC, 'plant/synthetic.tsx'), stripComments(PLANT_SOURCE));
  if (!planted.length) {
    console.error(
      'field association: PLANT NOT CAUGHT - a Label beside a control with no htmlFor, no id and no aria-label was scanned and reported as associated, so this gate is not reading the pair it names.',
    );
    process.exit(2);
  }
  console.log(
    `field association: plant caught - ${planted[0].label} reported at line ${planted[0].line}`,
  );
  // THE SHAPE THAT SHIPPED. Without this arm the wrapper rule is untested, and a rule nobody has seen
  // fire is a rule nobody knows works.
  const wrapped = scanSource(join(SRC, 'plant/synthetic.tsx'), stripComments(PLANT_WRAPPED));
  if (!wrapped.length) {
    console.error(
      'field association: WRAPPED PLANT NOT CAUGHT - a Label followed by a wrapper div and then a control with no name was reported as associated. This is the POS customer field, which shipped with no name while this gate said 0.',
    );
    process.exit(2);
  }
  console.log(
    `field association: wrapped plant caught - ${wrapped[0].label} reported at line ${wrapped[0].line}`,
  );
}

// --pairs prints the offending labels with their line numbers. The count is the
// progress bar; this is how a file gets worked, so nobody has to guess which of
// eight labels in a 2,000-line screen the gate is pointing at.
if (process.argv.includes('--pairs')) {
  for (const o of offenders) console.log(`${o.file}:${o.line}  ${o.label}`);
  process.exit(0);
}

const byFile = new Map();
for (const o of offenders) byFile.set(o.file, (byFile.get(o.file) ?? 0) + 1);

// A per-file ceiling that may only fall. Built after the first run so the 108
// pairs that already existed do not block every build, and from here the number
// falling IS the progress bar for the migration: a file that reaches zero must be
// deleted from the ratchet, and a file that grows fails the build.
const ratchet = existsSync(RATCHET_FILE) ? JSON.parse(readFileSync(RATCHET_FILE, 'utf8')) : null;
if (ratchet === null) {
  const seed = Object.fromEntries([...byFile].sort((a, b) => a[0].localeCompare(b[0])));
  writeFileSync(RATCHET_FILE, JSON.stringify(seed, null, 2) + '\n');
  console.log(
    `field association: seeded the ratchet with ${offenders.length} pair(s) in ${byFile.size} file(s)`,
  );
  console.log(`  ${RATCHET_FILE}`);
  process.exit(0);
}

const grew = [];
const stale = [];
for (const [file, count] of byFile) {
  const allowed = ratchet[file] ?? 0;
  if (count > allowed) grew.push([file, count, allowed]);
}
for (const [file, allowed] of Object.entries(ratchet)) {
  const count = byFile.get(file) ?? 0;
  if (count < allowed) stale.push([file, count, allowed]);
}

const total = offenders.length;
const allowedTotal = Object.values(ratchet).reduce((sum, n) => sum + n, 0);
// THE DENOMINATOR IS THE POINT. This line used to read "0 unassociated label(s) in 0 file(s), ceiling 0" and
// then print "gate OK" - on a tree with four real unassociated labels and on the tree that fixed them. The
// number that makes a green mean something is how many files were READ, not how many had a finding.
if (scanned.length === 0) {
  console.log(
    `FAIL: the walk found no source under ${SRC} - a glob that stopped matching is not a clean tree`,
  );
  process.exit(1);
}
console.log(
  `field association: ${total} unassociated label(s) in ${scanned.length} source file(s) scanned, ${byFile.size} with a finding, ceiling ${allowedTotal}`,
);
for (const [file, count] of [...byFile].sort((a, b) => b[1] - a[1]).slice(0, 10)) {
  console.log(`  · ${file}: ${count}`);
}
for (const [file, count, allowed] of grew) {
  console.log(`  ✗ ${file}: ${count} (ceiling ${allowed}) - a new unassociated label`);
}
for (const [file, count, allowed] of stale) {
  console.log(
    `  ↓ ${file}: ${count} (was ${allowed}) - lower the ceiling in scripts/field-association.ratchet.json${
      count === 0 ? ', or delete the entry' : ''
    }`,
  );
}
// EVERY SOURCE FILE GETS A LINE, INCLUDING THE ONES WITH NOTHING TO REPORT. A gate that prints only files
// with a finding cannot distinguish "this file is clean" from "this file was never read", and tonight that
// difference decided a score: "roles is clean" was an inference from silence. The population is every file
// the walk read - the same 91 the summary line counts - so the lines add up to the summary.
if (!process.argv.includes('--no-per-file')) {
  for (const file of scanned) {
    const rel = relative(APP, file);
    const n = byFile.get(rel) ?? 0;
    console.log(`  ${String(n).padStart(3)} finding(s)  ${rel}${n === 0 ? '  (clean)' : ''}`);
  }
}

if (grew.length || stale.length) {
  console.log(
    '\nFAIL: a visible label must name its control - use <Field>, or aria-label/aria-labelledby where a Field would restructure the layout',
  );
  process.exit(1);
}
console.log('field-association gate OK');

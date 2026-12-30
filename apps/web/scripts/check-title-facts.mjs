#!/usr/bin/env node
// A FACT THAT LIVES ONLY IN A title= IS UNREACHABLE ON A TOUCH SCREEN.
//
// `title` is a hover affordance, and hover does not exist on a phone or a tablet at any width. On
// 2026-12-19 the POS put an expiry date in a title on a chip; the date also appeared in the shortage
// sentence, so nothing was lost - but nothing in the codebase distinguished that from a title carrying the
// only copy. The same night a max-sm:hidden span deleted the attached customer's name at one width. Two
// instances of one shape: an affordance that exists for one input method, carrying a fact, with nothing
// recording that it was a decision.
//
// THE RULE. Every `title=` on an HTML element must have the same information in visible text elsewhere in
// the same file. A title that duplicates passes; one carrying the only copy fails and names its line.
//
// WHAT IT CANNOT SEE, named so a green is not read as more than it is: it compares EXPRESSIONS, not
// rendered strings, so `title={a}` and a visible `{a}` match while `title={a}` and a visible `{format(a)}`
// do not, and a title built inline from several values has no expression to match. It also treats a
// component's `title` prop as a heading rather than a tooltip, which is true of Modal and Card and is a
// convention this gate assumes rather than proves.
//
// Usage: node scripts/check-title-facts.mjs [--ratchet <file>]
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOTS = [join(HERE, '..', 'src'), join(HERE, '..', '..', '..', 'packages', 'ui', 'src')];
const argv = process.argv.slice(2);
const at = (flag, fallback) => {
  const i = argv.indexOf(flag);
  return i === -1 ? fallback : argv[i + 1];
};
const RATCHET = at('--ratchet', join(HERE, '..', 'harness', 'title-facts.ratchet.json'));

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });

const problems = [];
const screenReaderOnly = [];
const componentProps = [];
let htmlTitles = 0;

for (const root of ROOTS) {
  let files = [];
  try {
    files = walk(root).filter((p) => p.endsWith('.tsx') && !p.includes('.test.'));
    if (files.length === 0) {
      console.log(
        `FAIL: the walk found no .tsx page under ${root} - a glob that stopped matching is not a clean tree`,
      );
      process.exit(1);
    }
  } catch {
    continue;
  }
  for (const file of files) {
    const text = readFileSync(file, 'utf8');
    const rel = relative(join(HERE, '..', '..', '..'), file);
    const lines = text.split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      if (!/\btitle=/.test(lines[i])) continue;
      // The nearest tag opening before this attribute, across the previous few lines, because a JSX
      // attribute may sit on its own line under the tag it belongs to.
      let tag = null;
      for (let back = i; back >= 0 && back > i - 8 && !tag; back -= 1) {
        const m = /<([A-Za-z][\w.]*)/.exec(lines[back]);
        if (m) tag = m[1];
      }
      if (!tag) continue;
      // AN IFRAME'S TITLE IS ITS ACCESSIBLE NAME, NOT A TOOLTIP, and an SVG <title> is the same: both are
      // read by assistive technology and are required rather than optional. Flagging them was this gate's
      // first false positive - the same "the attribute means a different thing here" error it exists to catch.
      if (/^(iframe|svg|title|object|embed)$/i.test(tag)) continue;
      if (/^[A-Z]/.test(tag)) {
        componentProps.push(`${rel}:${i + 1} <${tag} title>`);
        continue;
      }
      htmlTitles += 1;
      // The expression after title=, on this line or the next one for a multi-line attribute.
      const joined = `${lines[i]}\n${lines[i + 1] ?? ''}`;
      const expr = /\btitle=\{([\s\S]*?)\}\s*(?:\/|>|\n)/.exec(joined)?.[1]?.trim();
      if (!expr) continue;
      // Does the same expression appear anywhere else in the file, outside a title= context?
      const withoutTitles = text
        .split('\n')
        .filter((l) => !/\btitle=/.test(l))
        .join('\n');
      const literal = /^['"](.+?)['"]$/.exec(expr)?.[1];
      const key = /t\(\s*'([^']+)'/.exec(expr)?.[1];
      const visible = literal
        ? withoutTitles.includes(literal)
        : key
          ? new RegExp(
              `(?<!title=\\{)\\bt\\(\\s*'${key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}'`,
            ).test(withoutTitles)
          : new RegExp(`\\b${expr.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`).test(withoutTitles);
      if (!visible) {
        // A SCREEN-READER-ONLY COPY IS A COPY, BUT NOT FOR A SIGHTED TOUCH USER. The top menus carry
        // «قريباً» in an sr-only span on purpose - the owner's decision, recorded in the file - so the fact is
        // not in the title alone and this is not the defect the gate is for. It is still a fact a sighted
        // thumb cannot see, so it is counted and printed as its own line rather than folded into a pass.
        // Structural, not key-matched: the same element's JSX block carries an sr-only copy. The top menus put
        // «قريباً» in an sr-only span beside a title that says the same thing in different words, so a key
        // comparison cannot see it and a block comparison can.
        const block = lines.slice(Math.max(0, i - 2), i + 16).join('\n');
        const srOnlyCopy = /sr-only/.test(block);
        if (srOnlyCopy)
          screenReaderOnly.push(`${rel}:${i + 1} <${tag} title={${expr.slice(0, 60)}}>`);
        else problems.push(`${rel}:${i + 1} <${tag} title={${expr.slice(0, 60)}}>`);
      }
    }
  }
}

console.log(
  `title-facts: ${htmlTitles} HTML title attribute(s), ${componentProps.length} component title prop(s) (a heading, not a tooltip)`,
);
if (screenReaderOnly.length) {
  console.log(
    `\n${screenReaderOnly.length} title(s) duplicate an sr-only copy: reachable by a screen reader, invisible to a sighted thumb - counted, not failed:`,
  );
  for (const p of screenReaderOnly) console.log(`  ${p}`);
}
if (problems.length) {
  console.error(
    `\n${problems.length} title attribute(s) carry the only copy of their fact - unreachable on a touch screen:`,
  );
  for (const p of problems) console.error(`  ${p}`);
}

let ratchet;
try {
  ratchet = JSON.parse(readFileSync(RATCHET, 'utf8'));
} catch (error) {
  console.error(`\ntitle-facts: no ratchet at ${RATCHET} (${error.message}).`);
  process.exit(2);
}
if (!ratchet.measured_at_commit) {
  console.error('\ntitle-facts: the ratchet names no measured_at_commit.');
  process.exit(2);
}
if (problems.length > ratchet.max) {
  console.error(
    `\ntitle-facts: ${problems.length}, the ratchet allows ${ratchet.max} (measured at ${ratchet.measured_at_commit.slice(0, 8)}).`,
  );
  process.exit(1);
}
if (problems.length < ratchet.max) {
  console.error(
    `\ntitle-facts: ${problems.length}, the ratchet still allows ${ratchet.max} - lower it to ${problems.length} in this commit.`,
  );
  process.exit(1);
}
console.log(
  `\ntitle-facts: ${problems.length}, equal to the ratchet measured at ${ratchet.measured_at_commit.slice(0, 8)} - it may only go down.`,
);

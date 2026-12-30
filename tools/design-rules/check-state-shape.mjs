#!/usr/bin/env node
/**
 * NO STATE MAY BE CARRIED BY COLOUR ALONE. A state carries a label or an icon; colour reinforces it.
 *
 * WHY THIS IS THE RULE AND NOT A PALETTE. A palette cannot do this job, twice over:
 *
 *   1. Five semantic colours pairwise 3:1 apart need a luminance spread of 3^4 = 81. The WCAG formula
 *      tops out at 21:1 (black on white), so no palette of five exists - and not of four either
 *      (3^3 = 27 > 21).
 *   2. These are inks on a white page. AA text needs 4.5:1 against white, which caps relative luminance
 *      at 0.183; inside that band the widest ratio available is 4.66:1, which holds two 3:1 rungs and
 *      not three. So among states that are readable as text there are at most TWO luminance levels for
 *      all five semantics.
 *
 * Measured on the shipped palette: warning/success 1.03, info/neutral 1.15, danger/success 1.47,
 * danger/warning 1.52, danger/neutral 1.57, danger/info 1.81, success/neutral 2.30. Under simulated
 * deuteranopia danger/warning collapses to 1.04 and warning/success rises to 1.72 - the pairs reorder,
 * so hue alone does not even keep its own ordering.
 *
 * The till also prints in greyscale, where every one of these pairs is identical by definition.
 *
 * SO: a state element must contain text or an icon. This check finds a JSX element that carries a state
 * colour and has no children to say what the state is.
 *
 * WHAT DOES NOT COUNT: a decorative dot or a filled background on its own. Those are colour-only states
 * with more pixels.
 *
 * USAGE
 *   node tools/design-rules/check-state-shape.mjs              the rule
 *   node tools/design-rules/check-state-shape.mjs --inventory  every colour-only state, with its file
 *   node tools/design-rules/check-state-shape.mjs --self-test  both directions
 */
import { readFileSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');

// A state colour: the semantic ink or fill, not the neutral scale.
const STATE = /\b(?:text|bg|border|fill|stroke)-(?:danger|warning|success|info)(?:-[a-z]+)?\b/;
// A self-closing element, or an open/close pair with nothing between them.
const SELF_CLOSING = /<([A-Za-z][\w.]*)([^>]*?)\/>/g;
const EMPTY_PAIR = /<([A-Za-z][\w.]*)([^>]*?)>\s*<\/\1>/g;

if (process.argv.includes('--self-test')) {
  // Both directions, and the negative cases are the load-bearing half: the first run of this check failed
  // on two CORRECT dots that sit beside their own words, and a guard that fails on correct code is one
  // people argue with instead of obeying.
  const cases = [
    ['colour-only, no label anywhere', '<p><span className="text-danger" /></p>', false],
    [
      'a dot beside its own label',
      '<p><span className="bg-success" aria-hidden />{t("shell.online")}</p>',
      true,
    ],
    ['a dot beside a word', '<p><span className="bg-danger" aria-hidden />غير متصل</p>', true],
    ['a state with its text inside', '<span className="text-danger">منتهي</span>', true],
    [
      'a state with an icon inside',
      '<span className="text-danger"><Icon name="alert" /></span>',
      true,
    ],
    [
      'a state that names itself',
      '<span className="bg-warning" aria-label="قريب الانتهاء" />',
      true,
    ],
  ];
  let failed = 0;
  for (const [name, markup, shouldPass] of cases) {
    const flagged = [SELF_CLOSING, EMPTY_PAIR].some((re) => {
      re.lastIndex = 0;
      return [...markup.matchAll(re)].some((m) => {
        if (!STATE.test(m[2])) return false;
        if (/aria-label=|title=/.test(m[2])) return false;
        const after = markup.slice(m.index + m[0].length, m.index + m[0].length + 400);
        const close = after.indexOf('</');
        const tail = close === -1 ? after : after.slice(0, close);
        return !(/\{[^}]*\}/.test(tail) || /[\u0600-\u06FFA-Za-z]/.test(tail));
      });
    });
    const ok = flagged !== shouldPass;
    if (!ok) failed += 1;
    console.log(
      `  ${ok ? 'ok  ' : 'FAIL'} ${name}: ${flagged ? 'flagged' : 'clean'} (expected ${shouldPass ? 'clean' : 'flagged'})`,
    );
  }
  const ok = failed === 0;
  console.log(
    ok ? `self-test: ${cases.length}/${cases.length} pass` : `self-test: ${failed} failing`,
  );
  process.exit(ok ? 0 : 1);
}

const files = execSync(
  `grep -rl "text-danger\\|text-warning\\|text-success\\|text-info\\|bg-danger\\|bg-warning\\|bg-success\\|bg-info" ${ROOT}/apps/web/src --include='*.tsx' || true`,
  { encoding: 'utf8' },
)
  .split('\n')
  .filter(Boolean);

const findings = [];
for (const file of files) {
  const rel = file.replace(`${ROOT}/`, '');
  if (rel.includes('.test.')) continue;
  const source = readFileSync(file, 'utf8');
  for (const re of [SELF_CLOSING, EMPTY_PAIR]) {
    re.lastIndex = 0;
    for (const m of source.matchAll(re)) {
      if (!STATE.test(m[2])) continue;
      // An element that carries an aria-label or a title says what it is without a child.
      if (/aria-label=|title=/.test(m[2])) continue;
      // A DECORATIVE DOT BESIDE A WORD IS NOT A COLOUR-ONLY STATE. The first run of this check flagged two
      // dots that each sit inside a paragraph whose text already says «متصل» / «غير متصل» - correct code,
      // and a guard that fails on correct code gets switched off. So the question is not "does this element
      // have a child" but "does its parent say what the state is": an expression (`{t(...)}`) or a run of
      // letters inside the same element is a label.
      const after = source.slice(m.index + m[0].length, m.index + m[0].length + 400);
      const close = after.indexOf('</');
      const tail = close === -1 ? after : after.slice(0, close);
      if (/\{[^}]*\}/.test(tail) || /[\u0600-\u06FFA-Za-z]/.test(tail)) continue;
      findings.push({ where: rel, tag: m[1], snippet: m[0].replace(/\s+/g, ' ').slice(0, 110) });
    }
  }
}

const ratchetPath = (() => {
  const i = process.argv.indexOf('--ratchet');
  return i === -1 ? null : process.argv[i + 1];
})();
if (ratchetPath) {
  const { existsSync, readFileSync } = await import('node:fs');
  const file = resolve(ROOT, ratchetPath);
  const recorded = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : {};
  const fresh = findings.filter((f) => !(f.where in recorded));
  if (fresh.length === 0) {
    console.log(
      `state-shape: ${findings.length} colour-only state(s), all recorded (${Object.keys(recorded).length} in ${ratchetPath})`,
    );
    process.exit(0);
  }
  console.log(`state-shape: ${fresh.length} NEW colour-only state(s)`);
  for (const f of fresh) console.log(`  ${f.where}  <${f.tag}>  ${f.snippet}`);
  process.exit(1);
}

if (findings.length === 0) {
  console.log(
    'state-shape: every state colour is carried by an element that says what the state is',
  );
  process.exit(0);
}
console.log(`state-shape: ${findings.length} colour-only state(s)`);
for (const f of process.argv.includes('--inventory') ? findings : findings.slice(0, 20)) {
  console.log(`  ${f.where}  <${f.tag}>  ${f.snippet}`);
}
console.log(
  '\nA state that is only a colour is invisible to a deuteranope, to greyscale print, and to a screen reader.',
);
process.exit(1);

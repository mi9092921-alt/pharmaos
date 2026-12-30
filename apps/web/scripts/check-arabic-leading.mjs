#!/usr/bin/env node
/**
 * Arabic leading gate.
 *
 * Arabic glyph ink sits outside the Latin box the font declares: measured in
 * this product's own font stack, the ink of a normal Arabic sentence is
 * 1.275-1.313 x the font size, while the declared font box is 1.125-1.188.
 * So a line-height of 1.3 is fine for English and touching for Arabic, and at
 * 1.35 the gap is under a pixel. That is a defect that only appears in the
 * language the product is written in, which is exactly the kind that survives
 * review - so it gets a gate rather than a note.
 *
 * The floor is 1.45: above the 1.375 a 1px gap needs at the largest body size,
 * with room for the diacritics Arabic actually carries. Anything tighter must
 * be declared here with a reason, and the list only shrinks by decision, not by
 * drift.
 *
 * Usage: node scripts/check-arabic-leading.mjs [--json]
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const FLOOR = 1.45;
const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

/** Tight leading that is allowed, with the reason it is not Arabic prose. */
const ALLOWED = [
  {
    file: 'src/app/(app)/pos/page.tsx',
    what: 'leading-none',
    reason: 'the × close glyph, one character, never wraps',
  },
  // THE FIVE BELOW ARE THE RULE MEETING TEXT IT WAS NOT WRITTEN FOR (20 Dec). The rule is about Arabic
  // BODY ink: a sentence at 1.25 can lose a diacritic between its own lines. None of these can wrap, so
  // none of them has a second line to lose anything between. The alternative - changing five classes -
  // would have tightened nothing and made the product worse to satisfy a rule that does not apply.
  {
    file: 'src/app/(app)/page.tsx',
    what: 'leading-tight',
    reason:
      'the keyboard chip: font-mono, dir=ltr, aria-hidden, a shortcut glyph and never a sentence',
  },
  {
    file: 'src/components/catalog-grid.tsx',
    what: 'leading-tight',
    reason:
      'the three single-line labels on this grid: two column headers (a sort button and a static th) and the one-word «مرفوض» refusal marker; each is one line by construction, and the marker was moved out of the 124px cell for exactly that reason',
  },
  {
    // MOVED WITH THE CODE (21 Dec). The unread-count badge lived in top-menus.tsx and now lives
    // in its own component, shared by the rail, the phone bell and the drawer row. The reason is
    // unchanged and so is the thing it describes: tabular digits or a single muted glyph, no
    // prose, never wraps - the sentence about not knowing is in the element's title, not its text.
    // The allowance moved because the class moved; the number of allowances did not rise.
    file: 'src/components/unread-badge.tsx',
    what: 'leading-tight',
    reason: 'the unread-count badge: tabular digits only, no prose, never wraps',
  },
];

const UTILITY = {
  'leading-none': 1,
  'leading-tight': 1.25,
  'leading-snug': 1.375,
  'leading-normal': 1.5,
  'leading-relaxed': 1.625,
  'leading-loose': 2,
};

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) {
      if (['node_modules', '.next', 'dist'].includes(name)) continue;
      walk(p, out);
    } else if (/\.(tsx|ts|css)$/.test(name)) out.push(p);
  }
  return out;
}

const files = [join(ROOT, 'src'), join(ROOT, '../../packages/ui/src')]
  .filter((dir) => existsSync(dir))
  .flatMap((dir) => walk(dir));
// EVERY GATE COUNTS WHAT IT LOOKED AT, AND A COUNT OF ZERO REFUSES A VERDICT. The stale-allowance
// check below catches an empty walk only while the allowance list is non-empty; the count is the
// decision, so it is checked here.
if (files.length === 0) {
  console.error('✖ REFUSING: looked for .tsx/.ts files under src and packages/ui/src, found none');
  process.exit(2);
}

const findings = [];

for (const file of files) {
  const rel = relative(ROOT, file);
  const text = readFileSync(file, 'utf8');
  const lines = text.split('\n');
  lines.forEach((line, i) => {
    for (const [cls, ratio] of Object.entries(UTILITY)) {
      if (ratio >= FLOOR) continue;
      if (!new RegExp(`(^|[\\s"'\`])${cls}([\\s"'\`]|$)`).test(line)) continue;
      findings.push({ file: rel, line: i + 1, what: cls, ratio, where: line.trim().slice(0, 80) });
    }
    // Arbitrary values: leading-[1.2] and inline line-height.
    const arb = line.match(/leading-\[([\d.]+)\]/);
    if (arb && Number(arb[1]) < FLOOR) {
      findings.push({
        file: rel,
        line: i + 1,
        what: `leading-[${arb[1]}]`,
        ratio: Number(arb[1]),
        where: line.trim().slice(0, 80),
      });
    }
    const lh = line.match(/line-height:\s*([\d.]+)\s*;/);
    if (lh && Number(lh[1]) < FLOOR && Number(lh[1]) < 3) {
      findings.push({
        file: rel,
        line: i + 1,
        what: `line-height: ${lh[1]}`,
        ratio: Number(lh[1]),
        where: line.trim().slice(0, 80),
      });
    }
  });
}

const allowed = (f) => ALLOWED.some((a) => a.file === f.file && a.what === f.what);

const unexpected = findings.filter((f) => !allowed(f));
const unusedAllowances = ALLOWED.filter(
  (a) => !findings.some((f) => f.file === a.file && a.what === f.what),
);

if (process.argv.includes('--json')) {
  console.log(JSON.stringify({ floor: FLOOR, findings, unexpected, unusedAllowances }, null, 2));
} else {
  console.log(
    `arabic leading: ${files.length} files scanned, ${findings.length} tight declaration(s), ${unexpected.length} unexpected, floor ${FLOOR}`,
  );
  for (const f of unexpected)
    console.log(`  ✗ ${f.what} (${f.ratio}) ${f.file}:${f.line}\n    ${f.where}`);
  for (const a of unusedAllowances) console.log(`  ~ stale allowance: ${a.file} ${a.what}`);
}

if (unexpected.length || unusedAllowances.length) {
  console.error(
    'FAIL: Arabic body text needs line-height >= ' + FLOOR + ' (ink is ~1.31x the font size).',
  );
  process.exit(1);
}
// THE POPULATION. This gate measures Arabic body leading across the app and the packages, and it used to
// report "OK" with no count at all - a green tick over an unknown set, which the runner's population rule
// now refuses. The count is the walk itself, and a walk that found nothing is a red rather than a pass.
if (files.length === 0) {
  console.error('FAIL check-arabic-leading: the walk found 0 files, so this gate measured nothing');
  process.exit(1);
}
console.log(`arabic-leading gate OK over ${files.length} files scanned`);

#!/usr/bin/env node
/**
 * DOES THE MORE SEVERE STATE READ LOUDER THAN THE LESS SEVERE ONE?
 *
 * This is not a contrast check and a contrast check cannot be made to do it. Measured on 19 Dec, every
 * state badge pair passes 3:1 comfortably in both themes (danger ink on danger soft 7.60 light / 9.26
 * dark, warning 6.84 / 11.13, success 6.81 / 11.68) and the depleted badge is still QUIETER than the
 * low-stock one, because in dark theme the depleted ink is #fca5a5 at 35% chroma and the low-stock ink
 * is #fcd34d at 69%. Contrast asks "can I read it"; this asks "which one shouts louder".
 *
 * WHAT IT MEASURES: how far each state's ink stands out from its OWN soft ground - the contrast ratio
 * of ink against the fill it is painted on - and the order between them:
 *   danger >= warning >= success   (severity: out of stock > low > available)
 * with a tolerance of TOLERANCE, in both themes.
 *
 * WHY NOT CHROMA, which was the first attempt: HSV saturation cannot pass red against amber. Ambers sit
 * at 0.90-0.96 and dark reds at 0.70-0.85, so an amber is always "more saturated" than a red whatever
 * the design intends - the measure would have forced the palette to make red artificially pure to obey
 * an order that is about loudness, not hue. Contrast against the ground is what makes a badge shout, and
 * it reproduces the reported defect exactly: light 7.60 / 6.84 / 6.81 ordered, dark 9.26 / 11.13 / 11.68
 * inverted.
 *
 * WHAT IT CANNOT SEE, stated here because a gate that hides its blind spot is the defect this
 * programme spent the night finding:
 *   - HUE. Red and amber read differently at equal chroma; a palette could pass this and still invert
 *     in perception. Chroma is a proxy for loudness, not a model of it.
 *   - AREA, WEIGHT, ICONS, POSITION. A quieter badge with a 3px border and an icon can out-shout a
 *     louder flat one. None of that is measured here.
 *   - THE ORDER ITSELF. It asserts the order the product declares; it cannot know whether "out of
 *     stock" should in fact shout louder than "low stock" in this pharmacy's workflow.
 *
 * USAGE
 *   node tools/design-rules/check-state-hierarchy.mjs                    judge the tree
 *   node tools/design-rules/check-state-hierarchy.mjs --self-test        prove it can fail
 *   node tools/design-rules/check-state-hierarchy.mjs --ratchet FILE     fail only on a NEW inversion
 *   node tools/design-rules/check-state-hierarchy.mjs --write-ratchet FILE
 */
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const CSS = resolve(ROOT, 'apps/web/src/app/globals.css');
const TOLERANCE = 0.02;
const ORDER = ['--danger-ink', '--warning-ink', '--success-ink'];

const flag = (name) => process.argv.includes(name);
const value = (name) => {
  const i = process.argv.indexOf(name);
  return i === -1 ? null : process.argv[i + 1];
};

const hexToRgb = (h) => {
  const s = h.replace('#', '');
  return [parseInt(s.slice(0, 2), 16), parseInt(s.slice(2, 4), 16), parseInt(s.slice(4, 6), 16)];
};

/** WCAG relative luminance and contrast ratio - the same maths check:statecontrast uses. */
const lum = (hex) => {
  const c = hexToRgb(hex).map((v) => v / 255);
  const [r, g, b] = c.map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a, b) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return Math.round(((hi + 0.05) / (lo + 0.05)) * 100) / 100;
};

/** How far a state's ink stands out from the fill it is painted on. */
const salience = (ink, soft) => ratio(ink, soft);

function tokens() {
  const text = readFileSync(CSS, 'utf8');
  const out = { light: {}, dark: {} };
  let theme = 'light';
  let depth = 0;
  let skipAt = null;
  for (const line of text.split('\n')) {
    if (/^\s*@media[^{]*\{/.test(line)) skipAt = depth + 1;
    if (/^\s*:root\s*\{/.test(line) || /^\s*\[data-theme='light'\]\s*\{/.test(line))
      theme = 'light';
    else if (/^\s*\[data-theme='dark'\]\s*\{/.test(line)) theme = 'dark';
    const m = /^\s*(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;/.exec(line);
    if (m && skipAt === null) out[theme][m[1]] = m[2];
    depth += (line.match(/\{/g) || []).length;
    depth -= (line.match(/\}/g) || []).length;
    if (skipAt !== null && depth < skipAt) skipAt = null;
  }
  return out;
}

/** Inversions for one palette: [ {index, higher, lower, a, b} ]. */
const softOf = (ink) => ink.replace('-ink', '-soft');

function inversions(palette) {
  const found = [];
  for (let i = 0; i < ORDER.length - 1; i += 1) {
    const hi = ORDER[i];
    const lo = ORDER[i + 1];
    if (!palette[hi] || !palette[lo]) continue;
    const a = salience(palette[hi], palette[softOf(hi)]);
    const b = salience(palette[lo], palette[softOf(lo)]);
    if (a + TOLERANCE < b) found.push({ higher: hi, lower: lo, a, b });
  }
  return found;
}

const keyOf = (theme, r) => `${theme}:${r.higher}<${r.lower}`;

if (flag('--self-test')) {
  // BOTH DIRECTIONS: a palette that obeys the order must pass, and tonight's dark values - which are
  // the case this check exists for - must fail. A check that cannot reproduce the defect it was built
  // for is the gate this programme keeps finding.
  // The tree's own light inks (ordered 7.60 / 6.84 / 6.81) and its own dark inks (inverted
  // 9.26 / 11.13 / 11.68). Both are real values, not invented ones.
  const good = {
    '--danger-ink': '#991b1b',
    '--danger-soft': '#fef2f2',
    '--warning-ink': '#92400e',
    '--warning-soft': '#fffbeb',
    '--success-ink': '#166534',
    '--success-soft': '#f0fdf4',
  };
  const bad = {
    '--danger-ink': '#fca5a5',
    '--danger-soft': '#2a1214',
    '--warning-ink': '#fcd34d',
    '--warning-soft': '#2a2007',
    '--success-ink': '#86efac',
    '--success-soft': '#0c2417',
  };
  const goodFails = inversions(good).length;
  const badFails = inversions(bad).length;
  const ok = goodFails === 0 && badFails > 0;
  console.log(
    `self-test: ordered palette ${goodFails} inversion(s) (want 0), tonight's dark inks ${badFails} (want > 0) - ${ok ? 'both directions hold' : 'THE CHECK IS WRONG'}`,
  );
  process.exit(ok ? 0 : 1);
}

const t = tokens();
const rows = [];
for (const theme of ['light', 'dark']) {
  for (const name of ORDER) {
    if (t[theme][name]) {
      const soft = t[theme][softOf(name)];
      rows.push({
        theme,
        name,
        hex: t[theme][name],
        soft,
        salience: soft ? salience(t[theme][name], soft) : null,
      });
    }
  }
}
for (const r of rows)
  console.log(
    `  ${r.theme.padEnd(5)} ${r.name.padEnd(15)} ${r.hex} on ${r.soft ?? '(no soft token)'}  ${r.salience}:1`,
  );

const failing = [];
for (const theme of ['light', 'dark']) {
  for (const inv of inversions(t[theme])) failing.push({ theme, ...inv });
}

const ratchetPath = value('--ratchet');
const writePath = value('--write-ratchet');

if (writePath) {
  const out = {};
  for (const f of failing) out[keyOf(f.theme, f)] = `${f.a} < ${f.b}`;
  writeFileSync(resolve(ROOT, writePath), `${JSON.stringify(out, null, 2)}\n`);
  console.log(`state-hierarchy: wrote ${failing.length} inversion(s) to ${writePath}`);
  process.exit(0);
}

const show = (list) => {
  for (const f of list) {
    console.log(
      `\n  ${f.theme}: ${f.higher} is quieter than ${f.lower} - ${f.a}:1 against its own ground where ${f.lower} measures ${f.b}:1. The more severe state reads softer than the less severe one.`,
    );
  }
};

if (ratchetPath) {
  const file = resolve(ROOT, ratchetPath);
  const recorded = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : {};
  const fresh = failing.filter((f) => !(keyOf(f.theme, f) in recorded));
  const fixed = Object.keys(recorded).filter((k) => !failing.some((f) => keyOf(f.theme, f) === k));
  if (fixed.length)
    console.log(
      `state-hierarchy: ${fixed.length} recorded inversion(s) now hold - lower the ratchet with --write-ratchet`,
    );
  if (fresh.length === 0) {
    console.log(
      `state-hierarchy: ${rows.length} inks measured, ${failing.length} inversion(s) - ${failing.length ? `all ${failing.length} named in the ratchet as recorded debt, and a new one fails this gate` : 'none, so this is a plain rule and the ratchet is empty'}`,
    );
    process.exit(0);
  }
  show(fresh);
  console.log(
    '\nThe answer is weight, size or an icon, not a louder hue: severity has to survive greyscale.',
  );
  process.exit(1);
}

if (failing.length === 0) {
  console.log(`state-hierarchy: ${rows.length} inks measured, 0 inversions`);
  process.exit(0);
}
show(failing);
console.log(
  '\nThe answer is weight, size or an icon, not a louder hue: severity has to survive greyscale.',
);
process.exit(1);

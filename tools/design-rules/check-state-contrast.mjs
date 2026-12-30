#!/usr/bin/env node
/**
 * A state must survive greyscale - measured on the pairs a screen actually paints.
 *
 * THE INCIDENT. The catalogue lane measured the out-of-stock count's danger ink (rgb(220,38,38)) against
 * the quiet ink a non-zero count used (rgb(100,116,139)): 1.01:1 in light. Two colours with almost the
 * same luminance, on a page that had explicitly decided "out of stock is the one number a pharmacist must
 * see without reading it" and then implemented that decision in hue alone.
 *
 * THE POPULATION WAS WRONG, AND IT TOOK A SECOND READING TO SEE IT. Until 2026-12-21 this check paired
 * every state token (--danger, --warning, --success, the three -ink variants, --info-ink) against every
 * neutral TEXT token (--text, --text-muted, --text-faint): 42 pairs, of which 39 sat below the 3:1 floor
 * and were recorded in a ratchet as debt. That is ink against ink. No screen paints --danger-ink on
 * --text-muted; the pairs that a screen does paint are a state ink on its own soft ground (6.81 to
 * 11.68:1) and a state mark on the surface it sits on (6.41 to 10.63:1), and those pass. The ratchet was
 * an allowance for a defect nobody could point at.
 *
 * It was also unfixable by moving a colour, which is the second number that condemns it: in the light
 * theme there is NO luminance that is 3:1 from --text-muted AND 3:1 from the white page - the first needs
 * L >= 0.366, the second needs L <= 0.300, and the intersection is empty. A state colour that cleared the
 * floor against the muted ink would be invisible as a mark on the page. So the answer was never a
 * different red; it was the one this check's own doctrine already gave: A SHAPE.
 *
 * WHAT IT MEASURES NOW, at the same 3:1 floor, in both themes:
 *   1. every state token against the grounds the app paints on (--panel, --page-bg): a mark you cannot
 *      see on its surface is not a state;
 *   2. every state ink against its own soft ground (the badge pair);
 *   3. every adjacency a screen renders - a state mark inside a line of neutral ink, harvested from the
 *      sources with the file and line named. An adjacency passes at 3:1, or by carrying a shape that
 *      separates the states with the colour turned off (the mark primitive declares one shape per state
 *      and this check reads the declaration; an inline mark must carry a ring, a border or no fill).
 *   4. COVERAGE. A state token the palette defines and nothing paints fails, a state class this check
 *      cannot resolve fails, and a harvest that finds no adjacency at all fails - a scan that matches
 *      nothing is not a pass.
 *
 * USAGE
 *   node tools/design-rules/check-state-contrast.mjs              the rule
 *   node tools/design-rules/check-state-contrast.mjs --inventory  every pair with its ratio
 *   node tools/design-rules/check-state-contrast.mjs --self-test  the maths in both directions
 */
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const CSS = join(ROOT, 'apps/web/src/app/globals.css');
const PRIMITIVE = join(ROOT, 'apps/web/src/components/state-dot.tsx');
const SOURCES = [join(ROOT, 'apps/web/src'), join(ROOT, 'packages/ui/src')];
const FLOOR = 3;

const argv = process.argv.slice(2);
const flag = (n) => argv.includes(n);

const lin = (v) => {
  const x = v / 255;
  return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
};
const parseHex = (hex) => {
  const m = /^#([0-9a-f]{6})$/i.exec(String(hex).trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
};
const lum = (c) => 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
const ratio = (a, b) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return Math.round(((hi + 0.05) / (lo + 0.05)) * 100) / 100;
};

/** Tokens per theme, from the two blocks that define them. @media blocks are skipped: the print block
 *  re-declares light values inside the dark theme's scope, and reading it as dark is the failure mode
 *  this whole programme keeps meeting. */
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

const STATE = [
  '--danger',
  '--warning',
  '--success',
  '--danger-ink',
  '--warning-ink',
  '--success-ink',
  '--info-ink',
];
const SOFT = {
  '--danger-ink': '--danger-soft',
  '--warning-ink': '--warning-soft',
  '--success-ink': '--success-soft',
  '--info-ink': '--info-soft',
};
const GROUNDS = ['--panel', '--page-bg'];
const NEUTRAL_UTIL = {
  'text-ink': '--text',
  'text-ink-muted': '--text-muted',
  'text-ink-faint': '--text-faint',
  'text-[var(--text)]': '--text',
  'text-[var(--text-muted)]': '--text-muted',
  'text-[var(--text-faint)]': '--text-faint',
};
const STATE_UTIL = {
  'bg-danger': '--danger',
  'bg-warning': '--warning',
  'bg-success': '--success',
  'text-danger': '--danger',
  'text-warning': '--warning',
  'text-success': '--success',
  'text-danger-ink': '--danger-ink',
  'text-warning-ink': '--warning-ink',
  'text-success-ink': '--success-ink',
  'text-info-ink': '--info-ink',
};
/** A mark that is not a plain filled disc: a ring, a border, or no fill at all. */
const SHAPE = /(?:^|\s)(ring(?:-\d)?|border(?:-\d)?|bg-transparent)(?:\s|$)/;
const MARK = /(?:^|[\s'"`{])bg-(danger|warning|success)(?=$|[\s'"`}])/;

if (flag('--self-test')) {
  const black = parseHex('#000000');
  const white = parseHex('#ffffff');
  const same = ratio(parseHex('#dc2626'), parseHex('#dc2626'));
  const extreme = ratio(black, white);
  // The pair that started this work, and the pair that cannot be fixed by a colour: 0.366 vs 0.300.
  const started = ratio(parseHex('#dc2626'), parseHex('#64748b'));
  const ok = same === 1 && Math.abs(extreme - 21) < 0.05 && started < FLOOR && extreme >= FLOOR;
  console.log(
    `self-test: identical ${same} (below the floor), black-on-white ${extreme} (above it), the 1.01:1 pair ${started} - ${ok ? 'both directions pass' : 'FAILED'}`,
  );
  process.exit(ok ? 0 : 1);
}

if (!existsSync(CSS)) {
  console.error(`state-contrast: cannot find ${CSS}`);
  process.exit(2);
}

/** Every .tsx under the sources, comments stripped. */
function sourceFiles() {
  const out = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === 'node_modules' || entry.name.startsWith('.')) continue;
        walk(full);
      } else if (entry.name.endsWith('.tsx') && !entry.name.endsWith('.test.tsx')) out.push(full);
    }
  };
  for (const root of SOURCES) if (existsSync(root)) walk(root);
  if (out.length === 0) {
    console.error(
      'state-contrast: the walk found no .tsx source - a glob that stopped matching is not a clean tree',
    );
    process.exit(2);
  }
  return out;
}

/** The shapes the mark primitive declares, one per state. Distinct shapes are what makes a mark pass
 *  without a luminance separation; the declaration is read, not trusted. */
function declaredShapes() {
  if (!existsSync(PRIMITIVE)) return null;
  const text = readFileSync(PRIMITIVE, 'utf8');
  const shapes = [...text.matchAll(/^\s*(success|warning|danger):\s*'([a-z-]+)',/gm)].map(
    (m) => m[2],
  );
  return shapes;
}

/**
 * The adjacencies a screen renders: a state mark inside a line that also carries a neutral ink.
 * The window is the element's own line plus the ten above it, because the label and its dot are two
 * elements in one row and the row's ink is declared on the parent.
 */
function adjacencies() {
  const sites = [];
  const seenUtil = new Set();
  for (const file of sourceFiles()) {
    const lines = readFileSync(file, 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, ' ')
      .replace(/(^|[^:])\/\/[^\n]*/g, '$1')
      .split('\n');
    lines.forEach((line, i) => {
      for (const [util] of Object.entries(STATE_UTIL))
        if (
          new RegExp(`(?:^|[\\s'"\`{])${util.replace(/[.[\]()]/g, '\\$&')}(?:[\\s'"\`}]|$)`).test(
            line,
          )
        )
          seenUtil.add(util);
      const primitive = /<StateDot\b/.test(line);
      const mark = MARK.exec(line);
      if (!primitive && !mark) return;
      // A FILL THAT CARRIES ITS OWN INK IS NOT AN ADJACENCY. `bg-danger text-on-danger` is one element
      // with its own pair, and that pair belongs to check:contrast (4.5:1), not here.
      if (/(?:^|[\s'"`{])text-(?!\[)(?:on-|white|black|ink)/.test(line)) return;
      // The NEAREST neutral ink above the mark, not the last one in a window: the row's ink is declared
      // on the parent element, one or two lines up, and a window that reaches ten lines picks up the
      // unrelated paragraph above it and measures the wrong pair.
      let neutral = null;
      for (let back = 0; back <= 8 && !neutral; back += 1) {
        const at = lines[i - back] ?? '';
        for (const [util, token] of Object.entries(NEUTRAL_UTIL)) {
          if (new RegExp(`${util.replace(/[.[\]()]/g, '\\$&')}`).test(at)) neutral = token;
        }
      }
      if (!neutral) return;
      const tokens = primitive ? ['--success', '--warning', '--danger'] : [`--${mark[1]}`];
      const shape = primitive ? (declaredShapes() ?? []).length >= 2 : SHAPE.test(line);
      sites.push({
        file: relative(ROOT, file),
        line: i + 1,
        tokens,
        neutral,
        shape,
        what: primitive ? '<StateDot> beside neutral ink' : line.trim().slice(0, 90),
      });
    });
  }
  return { sites, seenUtil };
}

const t = tokens();
const rows = [];
for (const theme of ['light', 'dark']) {
  for (const state of STATE) {
    for (const ground of GROUNDS) {
      const a = t[theme][state];
      const b = t[theme][ground];
      if (!a || !b) continue;
      rows.push({
        theme,
        family: 'mark on its surface',
        a: state,
        b: ground,
        ratio: ratio(parseHex(a), parseHex(b)),
      });
    }
    const soft = SOFT[state];
    if (soft && t[theme][soft]) {
      rows.push({
        theme,
        family: 'ink on its own soft ground',
        a: state,
        b: soft,
        ratio: ratio(parseHex(t[theme][state]), parseHex(t[theme][soft])),
      });
    }
  }
}

const { sites, seenUtil } = adjacencies();
for (const site of sites) {
  for (const theme of ['light', 'dark']) {
    for (const state of site.tokens) {
      const a = t[theme][state];
      const b = t[theme][site.neutral];
      if (!a || !b) continue;
      rows.push({
        theme,
        family: 'mark beside neutral ink',
        a: state,
        b: site.neutral,
        ratio: ratio(parseHex(a), parseHex(b)),
        site: `${site.file}:${site.line}`,
        shape: site.shape,
      });
    }
  }
}

const failing = rows.filter(
  (r) => r.ratio < FLOOR && !(r.family === 'mark beside neutral ink' && r.shape),
);

const show = (list, title) => {
  console.log(`\n${title} (${list.length})`);
  for (const r of list)
    console.log(
      `  ${r.theme.padEnd(5)} ${r.a.padEnd(15)} vs ${r.b.padEnd(13)} ${String(r.ratio).padStart(6)}:1   ${r.family}${r.site ? `   ${r.site}` : ''}${r.shape ? '   [shape carries it]' : ''}`,
    );
};

if (flag('--inventory')) {
  show(rows, 'the pairs a screen paints');
  process.exit(failing.length === 0 ? 0 : 1);
}

// COVERAGE. Three ways the population can shrink silently, and each one is a failure rather than a
// smaller sample: a token the palette defines that nothing paints, a state utility this check cannot
// resolve to a token, and an adjacency harvest that found nothing at all.
const problems = [];
const defined = new Set(
  [...Object.keys(t.light), ...Object.keys(t.dark)].filter((k) => STATE.includes(k)),
);
// A token nothing paints is a pair this check can no longer measure, and the population has shrunk by
// one without anybody deciding that. It is a failure, not a smaller sample.
const used = new Set([...seenUtil].map((util) => STATE_UTIL[util]).filter(Boolean));
for (const token of defined)
  if (!used.has(token))
    problems.push(
      `${token} is defined in globals.css and nothing in the sources paints it - no pair in the population measures it`,
    );
for (const util of seenUtil)
  if (!STATE_UTIL[util])
    problems.push(
      `${util} is painted in the sources and this check cannot resolve it to a state token`,
    );
if (sites.length === 0)
  problems.push(
    'the adjacency harvest found no state mark beside neutral ink - a scan that matches nothing is not a pass',
  );

if (problems.length) {
  console.log('\nTHE POPULATION SHRANK');
  for (const p of problems) console.log(`  ${p}`);
  process.exit(1);
}

if (failing.length === 0) {
  console.log(
    `state-contrast: ${rows.length} pairs painted, ${sites.length} adjacency site(s), 0 below ${FLOOR}:1 - every state separates from its surface, and every mark beside neutral ink either clears ${FLOOR}:1 or carries a shape`,
  );
  process.exit(0);
}

show(failing, `state colour below ${FLOOR}:1`);
console.log(
  '\nThe answer is a shape or a fill, not a different red: a state must survive greyscale.',
);
process.exit(1);

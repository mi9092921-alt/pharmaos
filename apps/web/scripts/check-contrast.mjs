/**
 * Automated Color Contrast & Anti-Merge Guard (check:contrast).
 *
 * Prevents regressions in visual legibility and color separation across:
 *   1. Theme token pairs in `apps/web/src/app/globals.css` across all 8 theme
 *      combinations (light/dark × default/teal/violet/amber):
 *        - WCAG 2.1 AA contrast ratio checks for text, buttons, alerts, and
 *          shell chrome tokens.
 *        - Perceptual color distance (CIELAB ΔE76) checks so adjacent surfaces,
 *          borders, text hierarchy levels, and semantic status colors never
 *          become too close and visually merge/blend together.
 *   2. Component & UI JSX className pairings in `apps/web/src` and
 *      `packages/ui/src`:
 *        - Same-token foreground + background on the same element
 *          (e.g. `bg-surface text-surface`).
 *        - Invisible border matching background (`bg-surface border-surface`).
 *        - `text-primary-foreground` / `text-danger-foreground` used on light
 *          or neutral surfaces without a solid colored background.
 *
 * Run via: `pnpm check:contrast` or `pnpm --filter @pharmaos/web check:contrast`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');

const problems = [];

function walk(dir, exts, out = []) {
  if (!statSync(dir, { throwIfNoEntry: false })) return out;
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (entry === 'node_modules' || entry === '.next' || entry === 'dist' || entry === '.turbo') {
      continue;
    }
    const st = statSync(full);
    if (st.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

function stripComments(text, isCss = false) {
  if (isCss) return text.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');
}

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

// ---------------------------------------------------------------------------
// Color math: Hex -> RGB, WCAG Relative Luminance, Contrast Ratio, CIELAB ΔE76
// ---------------------------------------------------------------------------
function hexToRgb(hex) {
  if (!hex || !hex.startsWith('#')) return null;
  let h = hex.slice(1).trim();
  if (h.length === 3) {
    h = h
      .split('')
      .map((c) => c + c)
      .join('');
  }
  if (h.length !== 6) return null;
  const n = Number.parseInt(h, 16);
  if (Number.isNaN(n)) return null;
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function relativeLuminance([r, g, b]) {
  const [R, G, B] = [r, g, b].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * R + 0.7152 * G + 0.0722 * B;
}

function contrastRatio(hex1, hex2) {
  const rgb1 = hexToRgb(hex1);
  const rgb2 = hexToRgb(hex2);
  if (!rgb1 || !rgb2) return null;
  const l1 = relativeLuminance(rgb1);
  const l2 = relativeLuminance(rgb2);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function rgbToLab([r, g, b]) {
  const [R, G, B] = [r, g, b].map((v) => {
    const s = v / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  // sRGB -> XYZ (D65)
  const x = (R * 0.4124564 + G * 0.3575761 + B * 0.1804375) / 0.95047;
  const y = (R * 0.2126729 + G * 0.7151522 + B * 0.072175) / 1.0;
  const z = (R * 0.0193339 + G * 0.119192 + B * 0.9503041) / 1.08883;

  const f = (t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  const fx = f(x);
  const fy = f(y);
  const fz = f(z);
  return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
}

function deltaE(hex1, hex2) {
  const rgb1 = hexToRgb(hex1);
  const rgb2 = hexToRgb(hex2);
  if (!rgb1 || !rgb2) return null;
  const [L1, a1, b1] = rgbToLab(rgb1);
  const [L2, a2, b2] = rgbToLab(rgb2);
  return Math.hypot(L1 - L2, a1 - a2, b1 - b2);
}

// ---------------------------------------------------------------------------
// 1) Parse globals.css token blocks & build all 8 theme maps
// ---------------------------------------------------------------------------
const globalsPath = path.join(repoRoot, 'apps/web/src/app/globals.css');
const globalsCss = stripComments(readFileSync(globalsPath, 'utf8'), true);

function extractBlockVars(cssText, selectorStart) {
  const idx = cssText.indexOf(selectorStart);
  if (idx < 0) return {};
  const openIdx = cssText.indexOf('{', idx);
  if (openIdx < 0) return {};
  let depth = 0;
  let endIdx = openIdx;
  for (let i = openIdx; i < cssText.length; i += 1) {
    if (cssText[i] === '{') depth += 1;
    else if (cssText[i] === '}') {
      depth -= 1;
      if (depth === 0) {
        endIdx = i;
        break;
      }
    }
  }
  const body = cssText.slice(openIdx + 1, endIdx);
  const vars = {};
  for (const m of body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
    vars[m[1].trim()] = m[2].trim();
  }
  return vars;
}

function resolveVars(map) {
  const out = { ...map };
  for (let pass = 0; pass < 4; pass += 1) {
    for (const [k, v] of Object.entries(out)) {
      const m = v.match(/^var\(\s*(--[a-z0-9-]+)\s*\)$/i);
      if (m && out[m[1]]) {
        out[k] = out[m[1]];
      }
    }
  }
  return out;
}

const rootVars = extractBlockVars(globalsCss, ':root {');
const darkVars = extractBlockVars(globalsCss, "html[data-theme='dark']");
const accents = ['teal', 'violet', 'amber'];

const themes = [
  { name: 'light:blue', vars: resolveVars(rootVars) },
  { name: 'dark:blue', vars: resolveVars({ ...rootVars, ...darkVars }) },
];

for (const accent of accents) {
  const lightAccent = extractBlockVars(globalsCss, `html[data-accent='${accent}']`);
  const darkAccent = extractBlockVars(
    globalsCss,
    `html[data-theme='dark'][data-accent='${accent}']`,
  );
  themes.push({
    name: `light:${accent}`,
    vars: resolveVars({ ...rootVars, ...lightAccent }),
  });
  themes.push({
    name: `dark:${accent}`,
    vars: resolveVars({ ...rootVars, ...darkVars, ...lightAccent, ...darkAccent }),
  });
}

// Contrast requirements (WCAG 2.1 AA: 4.5 for normal text, 3.0 for large/UI)
const CONTRAST_CHECKS = [
  ['--text', '--background', 4.5],
  ['--text', '--surface', 4.5],
  ['--text', '--surface-elevated', 4.5],
  ['--text', '--surface-subtle', 4.5],
  ['--text-secondary', '--background', 4.5],
  ['--text-secondary', '--surface', 4.5],
  ['--text-secondary', '--surface-elevated', 4.5],
  ['--muted-text', '--surface-elevated', 4.5],
  ['--muted-text', '--surface', 4.0],
  ['--muted-text', '--background', 4.0],
  ['--primary-foreground', '--primary-600', 4.5],
  ['--primary-700', '--primary-50', 4.5],
  ['--primary-700', '--primary-100', 4.5],
  ['--success-text', '--success-soft', 4.5],
  ['--success-text', '--success-soft-strong', 4.5],
  ['--warning-text', '--warning-soft', 4.5],
  ['--warning-text', '--warning-soft-strong', 4.5],
  ['--danger-text', '--danger-soft', 4.5],
  ['--danger-text', '--danger-soft-strong', 4.5],
  ['--info-text', '--info-soft', 4.5],
  ['--pharma-ink', '--pharma-canvas', 4.5],
  ['--pharma-ink', '--pharma-surface', 4.5],
  ['--pharma-ink', '--pharma-rail-bg', 4.5],
  ['--pharma-ink-secondary', '--pharma-canvas', 4.5],
  ['--pharma-ink-secondary', '--pharma-surface', 4.5],
  ['--pharma-ink-muted', '--pharma-surface', 4.0],
  ['--pharma-tooltip-ink', '--pharma-tooltip-bg', 4.5],
  ['--pharma-alert-ink', '--pharma-alert-bg', 4.5],
  ['--code-text', '--code-surface', 4.5],
];

// Anti-merge / Perceptual Separation checks (CIELAB ΔE)
const PROXIMITY_CHECKS = [
  // Surface layering: cards/elevated surfaces must not melt into background
  ['--background', '--surface-elevated', 2.0, 'Surface layering (background vs surface-elevated)'],
  ['--surface', '--surface-elevated', 1.5, 'Surface layering (surface vs surface-elevated)'],
  [
    '--surface-elevated',
    '--surface-muted',
    5.0,
    'Surface layering (surface-elevated vs surface-muted)',
  ],
  ['--pharma-canvas', '--pharma-rail-bg', 2.0, 'Shell layering (pharma-canvas vs pharma-rail-bg)'],
  // Borders must remain distinguishable from surfaces
  ['--border', '--surface-elevated', 5.0, 'Border visibility (border vs surface-elevated)'],
  [
    '--border-strong',
    '--surface-elevated',
    10.0,
    'Strong border visibility (border-strong vs surface-elevated)',
  ],
  [
    '--pharma-line',
    '--pharma-surface',
    5.0,
    'Shell border visibility (pharma-line vs pharma-surface)',
  ],
  // Text hierarchy must not collapse into identical shades
  ['--text', '--muted-text', 15.0, 'Text hierarchy (text vs muted-text)'],
  ['--muted-text', '--text-subtle', 8.0, 'Text hierarchy (muted-text vs text-subtle)'],
  // Semantic status colors must be clearly distinguishable from one another
  ['--success', '--warning', 20.0, 'Semantic status distinctness (success vs warning)'],
  ['--success', '--danger', 25.0, 'Semantic status distinctness (success vs danger)'],
  ['--warning', '--danger', 15.0, 'Semantic status distinctness (warning vs danger)'],
  ['--info', '--success', 20.0, 'Semantic status distinctness (info vs success)'],
  ['--info', '--danger', 25.0, 'Semantic status distinctness (info vs danger)'],
];

for (const theme of themes) {
  for (const [fg, bg, minRatio] of CONTRAST_CHECKS) {
    const ratio = contrastRatio(theme.vars[fg], theme.vars[bg]);
    if (ratio !== null && ratio < minRatio) {
      problems.push(
        `[Low Contrast] (${theme.name}) ${fg} (${theme.vars[fg]}) on ${bg} (${theme.vars[bg]}) has contrast ${ratio.toFixed(2)}:1 < ${minRatio}:1`,
      );
    }
  }

  for (const [c1, c2, minDeltaE, label] of PROXIMITY_CHECKS) {
    const dE = deltaE(theme.vars[c1], theme.vars[c2]);
    if (dE !== null && dE < minDeltaE) {
      problems.push(
        `[Color Merge Risk] (${theme.name}) ${label}: ${c1} (${theme.vars[c1]}) and ${c2} (${theme.vars[c2]}) are too close (ΔE=${dE.toFixed(1)} < ${minDeltaE})`,
      );
    }
  }
}

// ---------------------------------------------------------------------------
// 2) Scan TSX className pairings for colliding/merging tokens on same element
// ---------------------------------------------------------------------------
const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];
const CLASS_STRING_RE = /className\s*=\s*(?:"([^"]*)"|'([^']*)'|\{`([^`]*)`\})/g;

const LIGHT_ONLY_SURFACES = new Set([
  'surface',
  'surface-elevated',
  'surface-subtle',
  'surface-muted',
  'background',
  'primary-50',
  'primary-100',
  'success-soft',
  'warning-soft',
  'danger-soft',
  'info-soft',
]);

const SOLID_COLORED_BG = new Set([
  'primary-500',
  'primary-600',
  'primary-700',
  'danger',
  'success',
  'warning',
  'info',
  'surface-inverse',
  'code-surface',
]);

function extractTokens(cls, prefix) {
  const out = [];
  const re = new RegExp(`(?:^|\\s)${prefix}-([a-z0-9-]+)(?=$|\\s)`, 'g');
  for (const m of cls.matchAll(re)) {
    out.push(m[1]);
  }
  return out;
}

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const text = stripComments(readFileSync(file, 'utf8'));

    for (const m of text.matchAll(CLASS_STRING_RE)) {
      const cls = m[1] ?? m[2] ?? m[3] ?? '';
      if (!cls || cls.includes('${')) continue;
      const line = text.slice(0, m.index ?? 0).split('\n').length;

      const bgs = extractTokens(cls, 'bg');
      const texts = extractTokens(cls, 'text');
      const borders = extractTokens(cls, 'border');

      for (const bg of bgs) {
        if (texts.includes(bg)) {
          problems.push(
            `[Same Fg/Bg Token] ${r}:${line} uses "bg-${bg}" and "text-${bg}" on the same element — text will blend into background`,
          );
        }
        if (borders.includes(bg)) {
          problems.push(
            `[Invisible Border] ${r}:${line} uses "bg-${bg}" and "border-${bg}" on the same element — border merges with background`,
          );
        }
      }

      if (texts.includes('primary-foreground') || texts.includes('danger-foreground')) {
        const hasSolidBg = bgs.some((b) => SOLID_COLORED_BG.has(b));
        const hasLightBg = bgs.some((b) => LIGHT_ONLY_SURFACES.has(b));
        if (hasLightBg && !hasSolidBg) {
          problems.push(
            `[Foreground/Surface Mismatch] ${r}:${line} pairs "text-primary-foreground" with a neutral/soft surface (${bgs.join(', ')})`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Contrast & Anti-Merge guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  `Contrast & Anti-Merge guard OK — checked ${themes.length} theme variants (WCAG AA + CIELAB ΔE) and JSX token pairings`,
);

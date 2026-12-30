#!/usr/bin/env node
/**
 * A direction written physically is a margin on the wrong side in Arabic.
 *
 * PharmaOS is Arabic-first: the document direction is `rtl`, and every physical direction property is a
 * place where a margin, a border, a radius or a text alignment sits on the wrong side of the screen. It
 * looks correct in an English preview and wrong in the product, which is the worst pair of readings a
 * layout defect can have: the reviewer sees the good one.
 *
 * The design gate already counts Tailwind direction utilities, with a ceiling of zero. That is the right
 * shape for a number and the wrong shape for a rule: it reads class strings only, so a `margin-left` in a
 * stylesheet, a `marginLeft` in a style object and a `text-align: left` inside a print rule are invisible
 * to it. This is the rule - one check that reads all three spellings and fails.
 *
 * WHAT COUNTS, and the logical form each one has:
 *   css property   margin-left / margin-right, padding-left / padding-right, border-left(-width|-color|
 *                  -style), border-top-left-radius and its three siblings, left / right, inset-left /
 *                  inset-right   ->  margin-inline-start / margin-inline-end, padding-inline-start,
 *                  border-inline-start, border-start-start-radius, inset-inline-start
 *   css value      text-align: left / right, float: left / right, clear, background-position,
 *                  transform-origin   ->  text-align: start / end, float: inline-start / inline-end
 *   style object   marginLeft, paddingRight, borderLeftWidth, borderTopLeftRadius, left, right,
 *                  textAlign: 'left', float: 'left'   ->  marginInlineStart, paddingInlineEnd,
 *                  borderInlineStartWidth, borderStartStartRadius, insetInlineStart, textAlign: 'start'
 *   Tailwind       ml-*, mr-*, pl-*, pr-*, left-*, right-*, border-l, border-r, rounded-l-*, rounded-r-*,
 *                  rounded-tl-*, rounded-tr-*, rounded-bl-*, rounded-br-*, text-left, text-right,
 *                  float-left, float-right   ->  ms-*, me-*, ps-*, pe-*, start-*, end-*, border-s,
 *                  border-e, rounded-s-*, rounded-e-*, rounded-ss-*, rounded-se-*, text-start, text-end
 *
 * WHAT DOES NOT COUNT, and why each one is decided rather than forgotten:
 *   logical forms  ms-/me-/ps-/pe-, margin-inline-start, text-start, start-0, border-s: the answer, not
 *                  the defect
 *   comments       the words "right-to-left" in a sentence are not a property. The gate's first run
 *                  reported two violations that were both prose, and a guard that reads prose is a guard
 *                  people switch off
 *   symmetric      inset-x-0, left-0 right-0 on a full-width overlay, `inset: 0`: a value that covers
 *                  both sides reads the same in either direction
 *   measured       a coordinate that comes from getBoundingClientRect is physical by definition: the DOM
 *                  reports a viewport x, and there is no logical reading of it. These are allowed BY NAME
 *                  in EXCEPTIONS below, with the reason, and an exception that stops matching anything
 *                  fails the run - an allowance nobody can re-justify is how a guard becomes decoration
 *   LTR islands    a deliberate left-to-right island (the date input, see packages/ui/src/bidi.md) is
 *                  left-aligned on purpose inside a right-to-left page. Also named in EXCEPTIONS
 *   RN textAlign   React Native has no logical textAlign: 'left' and 'right' are the only values it
 *                  accepts. The mobile app forces RTL at its root (I18nManager.forceRTL(true)), so
 *                  'right' is that app's correct value and does not count; 'left' is the finding, under
 *                  its own rule. THE CONDITION: if forceRTL ever becomes conditional - a bilingual
 *                  build, a per-locale setting - the exemption is wrong and 'right' counts again
 *
 * USAGE
 *   node tools/design-rules/check-logical-direction.mjs                 the rule: exit 1 on any hit
 *   node tools/design-rules/check-logical-direction.mjs --inventory     the survey, grouped by area
 *   node tools/design-rules/check-logical-direction.mjs --ratchet FILE  fail only above a recorded
 *                                                                      per-file count (may only fall)
 *   node tools/design-rules/check-logical-direction.mjs --write-ratchet FILE
 *   node tools/design-rules/check-logical-direction.mjs --self-test    prove the detector in both
 *                                                                      directions
 *   node tools/design-rules/check-logical-direction.mjs --only PATH    scan one file or subtree
 *
 * The rule this enforces, with the defect that motivated it: packages/ui/src/logical-direction.md
 */
/* this is a gate: its report is stdout. The path rule in eslint.config.mjs says this once for tools/**; a per-file directive
   here would be a second copy of it, and a directive that suppresses nothing is worse than none. */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

import { stripCommentsKeepingLines } from './patterns.mjs';
import { staleRatchetEntries } from './ratchet.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SELF = 'tools/design-rules/check-logical-direction.mjs';

// ---------------------------------------------------------------------------------------------
// The vocabulary
// ---------------------------------------------------------------------------------------------

/** A CSS property that names a physical side. */
const CSS_PROPERTY =
  /^(?:(?:margin|padding|scroll-margin|scroll-padding)-(?:left|right)(?:-(?:width|color|style))?|border-(?:left|right)(?:-(?:width|color|style))?|border-(?:top|bottom)-(?:left|right)-radius|left|right)$/;

/** A property whose VALUE can name a side: `text-align: left` is the same defect as `margin-left`. */
const VALUE_PROPERTY = /^(?:text-align|float|clear|background-position|transform-origin)$/;

/** The physical value inside such a property. `start` and `end` are the logical answer. */
const PHYSICAL_VALUE = /(?:^|[\s,])(?:left|right)(?:$|[\s,])/;

/** A React style-object property that names a physical side. */
const STYLE_PROPERTY =
  /\b(marginLeft|marginRight|paddingLeft|paddingRight|borderLeftWidth|borderLeftColor|borderLeftStyle|borderRightWidth|borderRightColor|borderRightStyle|borderTopLeftRadius|borderTopRightRadius|borderBottomLeftRadius|borderBottomRightRadius)\s*:/g;

/** `textAlign: 'left'`, `float: 'right'`: the same defect as a CSS value, in a style object. */
const STYLE_VALUE =
  /\b(textAlign|float|clear|backgroundPosition|transformOrigin)\s*:\s*(['"])(left|right)\2/g;

/**
 * A Tailwind utility that pins a side. Written out rather than built from the shared PHYSICAL pattern in
 * patterns.mjs, because that one is a COUNT for the design gate and this one has to be exact: a pattern
 * that also matches `ms-2` would report the logical form as the defect.
 */
const TAILWIND =
  /(?<![\w-])(?:ml|mr|pl|pr)-(?:\[[^\]]+\]|\d[\w./%-]*|auto|px|full)(?![\w-])|(?<![\w-])(?:left|right)-(?:\[[^\]]+\]|\d[\w./%-]*|auto|px|full|screen)(?![\w-])|(?<![\w-])border-[lr](?:-(?:\d+|\[[^\]]+\]))?(?![\w-])|(?<![\w-])rounded-[lr](?:-[a-z0-9[\].]+)?(?![\w-])|(?<![\w-])rounded-(?:tl|tr|bl|br)(?:-[a-z0-9[\].]+)?(?![\w-])|(?<![\w-])text-(?:left|right)(?![\w-])|(?<![\w-])float-(?:left|right)(?![\w-])/g;

// ---------------------------------------------------------------------------------------------
// Files: what is scanned, and what is allowed by name
// ---------------------------------------------------------------------------------------------

const IGNORED_DIRS = new Set([
  // A SCORING SKILL IS NOT A PRODUCT SURFACE: six of the seven hits this gate reported were in the
  // skill's eval fixtures - stylesheets written to be judged, not shipped. Those fixtures left for
  // the private holdout repository on 30 Dec 2026; `skills/` stays skipped for the skill's scripts
  // and the delegate skills.
  'skills',
  'node_modules',
  '.git',
  '.next',
  '.turbo',
  'dist',
  'build',
  'coverage',
  'out',
  '.venv',
  '__pycache__',
  '.pytest_cache',
  'evidence',
  // `.hillclimb/` is harness tooling, not app UI: sweep scripts that compute coordinates and
  // measure pages, where a physical direction property describes a measurement rather than a
  // layout that has to mirror. Excluded for that reason and not to silence a finding - if a
  // screen is ever built inside it, this exclusion is wrong and the directory comes out.
  '.hillclimb',
]);

const SOURCE = /\.(ts|tsx|js|jsx|mjs|cjs|css|html|svg)$/;

/**
 * Every allowance, by file and rule, with the reason that would have to be false for it to be wrong.
 * `max` is the count today: a file that gains one fails even though the allowance exists, because an
 * allowance covers the case it was written for and not the next one.
 */
const EXCEPTIONS = [
  {
    file: 'packages/ui/src/popover.tsx',
    rule: 'style-property',
    max: 1,
    why: 'the panel is placed at a coordinate measured from getBoundingClientRect: a measured viewport x is physical by definition, and there is no logical reading of it',
  },
  {
    file: 'apps/web/src/components/top-menus.tsx',
    rule: 'style-property',
    max: 1,
    why: 'same shape, ruled on 2026-12-20 in the file itself: the top-menu panel is a portal placed from the anchor button getBoundingClientRect().left, so the value is a measurement rather than a chosen side; inset-inline-start would resolve to right in RTL and put the panel on the opposite side of the button it belongs to',
  },
];

/** Where a file sits, for the inventory. First match wins; order is most specific first. */
const AREAS = [
  ['packages/ui (primitives, tokens)', /^packages\/ui\//],
  ['apps/web screens', /^apps\/web\/src\/app\//],
  ['apps/web components', /^apps\/web\/src\/components\//],
  ['apps/web lib', /^apps\/web\/src\/lib\//],
  ['apps/mobile', /^apps\/mobile\//],
  ['apps/desktop (electron pages)', /^apps\/desktop\//],
  ['harness', /^apps\/web\/harness\//],
  ['web scripts', /^apps\/web\/scripts\//],
  ['tooling', /^tools\//],
  ['installer', /^installer\//],
];

function areaOf(rel) {
  for (const [name, pattern] of AREAS) if (pattern.test(rel)) return name;
  return 'other';
}

/** A screen the product ships. Tests, harness, scripts and tooling are counted and never fail. */
function enforced(rel) {
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(rel)) return false;
  if (/^apps\/web\/harness\//.test(rel)) return false;
  if (/^apps\/web\/scripts\//.test(rel)) return false;
  if (/^tools\//.test(rel)) return false;
  if (/^installer\//.test(rel)) return false;
  if (/^apps\/api\//.test(rel)) return false;
  return true;
}

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    if (IGNORED_DIRS.has(entry)) continue;
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) walk(full, out);
    else if (SOURCE.test(entry)) out.push(relative(ROOT, full));
  }
  return out;
}

const lineAt = (text, index) => text.slice(0, index).split('\n').length;

// ---------------------------------------------------------------------------------------------
// The detector
// ---------------------------------------------------------------------------------------------

/** The body of the rule block a declaration sits in, or '' when it is not inside one. */
export function enclosingBlock(text, index) {
  let depth = 0;
  let start = -1;
  for (let i = index; i >= 0; i -= 1) {
    if (text[i] === '}') depth += 1;
    else if (text[i] === '{') {
      if (depth === 0) {
        start = i;
        break;
      }
      depth -= 1;
    }
  }
  if (start === -1) return '';
  depth = 0;
  for (let i = start; i < text.length; i += 1) {
    if (text[i] === '{') depth += 1;
    else if (text[i] === '}') {
      depth -= 1;
      if (depth === 0) return text.slice(start + 1, i);
    }
  }
  return '';
}

/**
 * CSS declarations: the property, and the value of a property whose value can name a side.
 *
 * The prefix class includes a quote so `style="margin-left:8px"` in an HTML page is read the same way as
 * the same declaration in a stylesheet - it is the same declaration, written somewhere else.
 */
export function cssDirection(text) {
  const found = [];
  for (const match of text.matchAll(/(^|[;{}"'])\s*([-a-zA-Z_][-a-zA-Z0-9_]*)\s*:\s*([^;{}]*)/g)) {
    const property = match[2].toLowerCase();
    const value = match[3];
    const index = match.index + match[0].indexOf(match[2]);
    if (CSS_PROPERTY.test(property))
      found.push({ index, literal: `${property}: ${value.trim()}`, category: 'css-property' });
    else if (VALUE_PROPERTY.test(property) && PHYSICAL_VALUE.test(value)) {
      // A block that declares `direction: ltr` is an island: inside it, left IS the start. That is the
      // same allowance the date input and the pre/code blocks need, and it is decided by the code
      // rather than by a list, so a new island is covered the day it is written.
      const island = /direction:\s*ltr/.test(enclosingBlock(text, index));
      found.push({
        index,
        literal: `${property}: ${value.trim()}`,
        category: 'css-value',
        island,
      });
    }
  }
  return found;
}

/**
 * Style objects in JS/TS. `marginLeft` and friends are unambiguous. `left:` / `right:` are not - they are
 * also a type literal (`{ top: number; left: number }`) and a destructure - so they count only where the
 * object is a positioned box: `style={{` or `position:` within the twenty lines above.
 */
export function styleDirection(text, rn = false) {
  const found = [];
  for (const match of text.matchAll(STYLE_PROPERTY))
    found.push({
      index: match.index,
      literal: match[1],
      category: 'style-property',
    });
  for (const match of text.matchAll(STYLE_VALUE)) {
    // REACT NATIVE HAS NO LOGICAL textAlign. 'left' and 'right' are the only physical values it
    // accepts, so there is no start/end to write instead. This app forces RTL at its root
    // (I18nManager.allowRTL/forceRTL(true) in apps/mobile/app/_layout.tsx:13-14), which makes 'right'
    // that app's correct value: eleven correct values counted as defects is a check that teaches
    // people to ignore the check, which is worse than no check. So 'right' does not count, and 'left'
    // is the finding, because it is the value the other direction uses.
    //
    // THE EXEMPTION RESTS ON forceRTL BEING UNCONDITIONAL. If that line ever becomes a condition - a
    // bilingual build, a per-locale setting - then 'right' is a finding again in every file where the
    // direction is not known at build time, and this branch is the thing to delete.
    if (rn && match[1] === 'textAlign') {
      if (match[3] === 'right') continue;
      found.push({
        index: match.index,
        literal: `${match[1]}: ${match[2]}${match[3]}${match[2]}`,
        category: 'rn-ltr-align',
      });
      continue;
    }
    found.push({
      index: match.index,
      literal: `${match[1]}: ${match[2]}${match[3]}${match[2]}`,
      category: 'style-value',
    });
  }
  for (const match of text.matchAll(/(?:^|[\s,{])(left|right)\s*:/gm)) {
    const before = text.slice(Math.max(0, match.index - 1200), match.index);
    const positioned = /style=\{\{|position\s*:\s*['"`]?(?:fixed|absolute)/.test(before);
    if (!positioned) continue;
    found.push({
      index: match.index + match[0].indexOf(match[1]),
      literal: `${match[1]}: …`,
      category: 'style-property',
    });
  }
  return found;
}

/** Tailwind direction utilities, in a class string or anywhere else a utility is written. */
export function tailwindDirection(text) {
  const found = [];
  for (const match of text.matchAll(TAILWIND))
    found.push({ index: match.index, literal: match[0], category: 'tailwind' });
  return found;
}

/** What to write instead, in the terms of the surface the hit was found on. */
function remedyFor(categories) {
  const parts = new Set(categories);
  const advice = [];
  if (parts.has('tailwind'))
    advice.push(
      'use the logical utility: ms-/me- (margin-inline-start/end), ps-/pe-, text-start/text-end, border-s/border-e, rounded-s-/rounded-e-, start-/end-',
    );
  if (parts.has('css-property') || parts.has('style-property'))
    advice.push(
      'use the logical property: margin-inline-start/end, padding-inline-start/end, inset-inline-start/end, border-inline-start/end, border-start-start-radius (marginInlineStart, insetInlineStart in a style object)',
    );
  if (parts.has('css-value') || parts.has('style-value'))
    advice.push(
      "text-align: start / end, float: inline-start / inline-end (textAlign: 'start' / 'end')",
    );
  if (parts.has('rn-ltr-align'))
    advice.push(
      "React Native has no logical textAlign: this app forces RTL at its root, so 'right' is its value and 'left' is the other direction's - a block that must read LTR declares writingDirection: 'ltr' and keeps its own alignment",
    );
  return advice.join('; ');
}

/** Scan one file's text. Returns hits with file, line, literal, category and what to do instead. */
export function scanFile(rel, raw) {
  const text = stripCommentsKeepingLines(raw);
  const hits = [];
  if (/\.css$/.test(rel)) {
    hits.push(...cssDirection(text));
  } else if (/\.(ts|tsx|js|jsx|mjs|cjs)$/.test(rel)) {
    // A React Native style object, by where it lives or by what it imports: the one surface whose
    // physical textAlign is not a defect. See styleDirection for the condition this rests on.
    const rn =
      /^apps\/mobile\//.test(rel) ||
      /from\s+['"]react-native['"]|require\(\s*['"]react-native['"]\s*\)/.test(text);
    hits.push(...styleDirection(text, rn));
    hits.push(...tailwindDirection(text));
    // A CSS-in-JS string or a styled block is CSS written in a TS file: read it as CSS too.
    if (/styled\.|css`|cssText/.test(text)) hits.push(...cssDirection(text));
  } else if (/\.(html|svg)$/.test(rel)) {
    for (const style of text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)) {
      const start = (style.index ?? 0) + style[0].indexOf('>') + 1;
      for (const hit of cssDirection(style[1])) hits.push({ ...hit, index: start + hit.index });
    }
    for (const attr of text.matchAll(/style\s*=\s*(['"])([\s\S]*?)\1/g)) {
      const start = (attr.index ?? 0) + attr[0].indexOf(attr[1]) + 1;
      for (const hit of cssDirection(attr[2])) hits.push({ ...hit, index: start + hit.index });
    }
  }
  return hits
    .map((hit) => ({ ...hit, file: rel, line: lineAt(text, hit.index) }))
    .sort((a, b) => a.index - b.index);
}

// ---------------------------------------------------------------------------------------------
// The run
// ---------------------------------------------------------------------------------------------

function main(argv) {
  const flag = (name) => argv.includes(`--${name}`);
  const option = (name) => {
    const i = argv.indexOf(`--${name}`);
    return i === -1 ? null : argv[i + 1];
  };

  if (flag('self-test')) return selfTest();

  const only = option('only');
  const files = walk(ROOT).filter(
    (rel) =>
      rel !== SELF && // the detector is not a subject of its own rule: its strings are the proof
      (only ? rel === only || rel.startsWith(only.replace(/\/$/, '') + '/') : true),
  );
  if (!files.length) {
    console.error('✖ scanned no files - the walk found nothing, so a pass would mean nothing');
    return 2;
  }

  const violations = [];
  const allowed = [];
  const used = new Set();
  for (const rel of files) {
    const scanned = scanFile(rel, readFileSync(join(ROOT, rel), 'utf8'));
    if (!scanned.length) continue;
    const islands = scanned.filter((hit) => hit.island);
    for (const hit of islands)
      allowed.push({
        rel,
        rule: 'css-value',
        count: 1,
        max: 1,
        why: `an LTR island: the block declares direction: ltr (${hit.literal})`,
      });
    const hits = scanned.filter((hit) => !hit.island);
    const byRule = new Map();
    for (const hit of hits) {
      if (!byRule.has(hit.category)) byRule.set(hit.category, []);
      byRule.get(hit.category).push(hit);
    }
    for (const [rule, ruleHits] of byRule) {
      const exception = EXCEPTIONS.find((entry) => entry.file === rel && entry.rule === rule);
      if (!exception) {
        for (const hit of ruleHits)
          violations.push({ ...hit, enforced: enforced(rel), area: areaOf(rel) });
        continue;
      }
      used.add(`${exception.file}|${exception.rule}`);
      if (ruleHits.length > exception.max) {
        // The allowance covers the sites it was written for. The extra one is the finding.
        for (const hit of ruleHits.slice(exception.max))
          violations.push({ ...hit, enforced: enforced(rel), area: areaOf(rel) });
        console.error(
          `✖ ${rel} now has ${ruleHits.length} ${rule} hit(s); the named exception allows ${exception.max}. ` +
            'The allowance covers the case it was written for, not the next one.',
        );
      }
      allowed.push({ rel, rule, count: ruleHits.length, max: exception.max, why: exception.why });
    }
  }

  const stale = EXCEPTIONS.filter((entry) => !used.has(`${entry.file}|${entry.rule}`));

  const inventory = flag('inventory');
  const ratchetPath = option('ratchet');
  const writePath = option('write-ratchet');
  const failing = violations.filter((v) => v.enforced);

  if (stale.length && !inventory && !only) {
    for (const entry of stale)
      console.error(
        `✖ the exception for ${entry.file} (${entry.rule}) matches nothing - delete it, or restore the case it was written for`,
      );
    return 1;
  }

  if (inventory) {
    printInventory(
      failing,
      violations.filter((v) => !v.enforced),
      allowed,
      files.length,
    );
    return 0;
  }

  if (writePath) {
    const counts = {};
    for (const v of failing) counts[v.file] = (counts[v.file] ?? 0) + 1;
    const sorted = Object.fromEntries(
      Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)),
    );
    writeFileSync(join(ROOT, writePath), `${JSON.stringify(sorted, null, 2)}\n`);
    console.log(
      `wrote ${writePath}: ${failing.length} physical direction hit(s) in ${Object.keys(sorted).length} file(s)`,
    );
    return 0;
  }

  if (ratchetPath) {
    const budget = JSON.parse(readFileSync(join(ROOT, ratchetPath), 'utf8'));
    const byFile = new Map();
    for (const v of failing) {
      if (!byFile.has(v.file)) byFile.set(v.file, []);
      byFile.get(v.file).push(v);
    }
    const gained = [];
    const problems = [];
    for (const [file, hits] of byFile) {
      const max = budget[file] ?? 0;
      if (hits.length > max) gained.push({ file, hits, max, added: hits.length - max });
      else if (hits.length < max)
        problems.push(
          `${file} declares ${hits.length}, ratchet ${max} - lower it to ${hits.length} with --write-ratchet`,
        );
    }
    problems.push(...staleRatchetEntries(budget, byFile));

    if (gained.length) {
      const total = [...byFile.values()].reduce((sum, hits) => sum + hits.length, 0);
      const ceiling = Object.values(budget).reduce((sum, n) => sum + n, 0);
      for (const entry of gained) {
        console.error(
          `\n✖ ${entry.file} gained ${entry.added} physical direction hit${entry.added === 1 ? '' : 's'}` +
            ` (now ${entry.hits.length}, ratchet ${entry.max})`,
        );
        for (const hit of entry.hits)
          console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
        console.error(`  → ${remedyFor(entry.hits.map((hit) => hit.category))}`);
      }
      console.error(
        `\n✖ the total is now ${total} hit(s) in ${byFile.size} file(s); ${ratchetPath} allows ${ceiling}. ` +
          'The ratchet may only fall - remove the property, or regenerate it in a commit that removes one.',
      );
      return 1;
    }
    for (const problem of problems) console.error(`  ${problem}`);
    if (problems.length) {
      console.error(`✖ ${problems.length} file(s) disagree with the ratchet in ${ratchetPath}`);
      return 1;
    }
    const total = Object.values(budget).reduce((sum, n) => sum + n, 0);
    console.log(
      `✓ no file is above its ratchet: ${total} physical direction hit(s) in ${Object.keys(budget).length} file(s), ${failing.length} measured`,
    );
    return 0;
  }

  if (!failing.length) {
    const counted = violations.length - failing.length;
    console.log(
      `✓ no physical direction property in shipped source (${files.length} files scanned; ` +
        `${counted} in tests and tooling, counted only; ${allowed.length} named exception(s))`,
    );
    return 0;
  }
  const byFile = new Map();
  for (const v of failing) {
    if (!byFile.has(v.file)) byFile.set(v.file, []);
    byFile.get(v.file).push(v);
  }
  for (const [file, hits] of byFile) {
    console.error(
      `\n${file}  (${hits.length} physical direction hit${hits.length === 1 ? '' : 's'})`,
    );
    for (const hit of hits)
      console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
    console.error(`  → ${remedyFor(hits.map((hit) => hit.category))}`);
  }
  console.error(
    `\n✖ ${failing.length} physical direction hit(s) in ${byFile.size} file(s). The page is right-to-left: ` +
      'a physical side is a margin on the wrong side of the screen, and it looks correct in an English preview.',
  );
  return 1;
}

function printInventory(enforcedHits, otherHits, allowed, scanned) {
  console.log(
    `scanned ${scanned} files; ${enforcedHits.length} physical direction hit(s) in shipped source, ${otherHits.length} in tests and tooling\n`,
  );
  const byArea = new Map();
  for (const hit of [...enforcedHits, ...otherHits]) {
    if (!byArea.has(hit.area)) byArea.set(hit.area, []);
    byArea.get(hit.area).push(hit);
  }
  for (const [area, hits] of [...byArea.entries()].sort((a, b) => b[1].length - a[1].length)) {
    const files = new Set(hits.map((h) => h.file));
    const kinds = [...new Set(hits.map((h) => h.category))].join(', ');
    const gate = hits[0].enforced ? 'gate' : 'counted only';
    console.log(
      `${area.padEnd(34)} ${String(hits.length).padStart(4)} in ${String(files.size).padStart(2)} files  (${kinds}; ${gate})`,
    );
    for (const hit of hits)
      console.log(`    ${hit.file}:${hit.line}  ${hit.literal}  [${hit.category}]`);
    console.log('');
  }
  if (allowed.length) {
    console.log('allowed by name, with a reason:');
    for (const entry of allowed)
      console.log(`    ${entry.rel}  ${entry.count}/${entry.max} ${entry.rule} - ${entry.why}`);
  }
}

// ---------------------------------------------------------------------------------------------
// The proof: every shape the detector must catch, and every shape it must not
// ---------------------------------------------------------------------------------------------

function selfTest() {
  // Each case is scanned through the same entry point the run uses, with the extension of the file it
  // would live in: a CSS declaration is read as CSS, and the same text in a TS file is not CSS at all.
  const cases = [
    // what counts
    ['a { margin-left: 8px; }', 'x.css', 'css-property', true],
    ['a { margin-right: var(--gap); }', 'x.css', 'css-property', true],
    ['a { padding-left: 1rem; }', 'x.css', 'css-property', true],
    ['a { border-left: 1px solid var(--line); }', 'x.css', 'css-property', true],
    ['a { border-left-width: 2px; }', 'x.css', 'css-property', true],
    ['a { border-top-left-radius: 8px; }', 'x.css', 'css-property', true],
    ['a { left: 0; }', 'x.css', 'css-property', true],
    ['a { right: 12px; }', 'x.css', 'css-property', true],
    ['a { text-align: left; }', 'x.css', 'css-value', true],
    ['a { text-align: right !important; }', 'x.css', 'css-value', true],
    ['a { float: left; }', 'x.css', 'css-value', true],
    ['<p style="margin-left:8px">x</p>', 'x.html', 'css-property', true],
    ['<style>a{right:0}</style>', 'x.html', 'css-property', true],
    ['style={{ marginLeft: 8 }}', 'x.tsx', 'style-property', true],
    ["style={{ paddingRight: '1rem' }}", 'x.tsx', 'style-property', true],
    ['style={{ borderTopLeftRadius: 4 }}', 'x.tsx', 'style-property', true],
    ["style={{ position: 'fixed', top: 0, left: 0 }}", 'x.tsx', 'style-property', true],
    ["style={{ textAlign: 'right' }}", 'x.tsx', 'style-value', true],
    // React Native: 'right' is the value an RTL-forced app must write, 'left' is the finding, and the
    // properties that DO have logical equivalents still count.
    [
      "import { Text } from 'react-native';\nconst s = { textAlign: 'left' };",
      'apps/mobile/app/x.tsx',
      'rn-ltr-align',
      true,
    ],
    [
      "import { Text } from 'react-native';\nconst s = { marginLeft: 4 };",
      'apps/mobile/app/x.tsx',
      'style-property',
      true,
    ],
    [
      "import { StyleSheet } from 'react-native';\nconst s = { paddingRight: 8 };",
      'apps/mobile/src/y.tsx',
      'style-property',
      true,
    ],
    ['className="ml-2"', 'x.tsx', 'tailwind', true],
    ['className="mr-4 pl-2 pr-2"', 'x.tsx', 'tailwind', true],
    ['className="text-left"', 'x.tsx', 'tailwind', true],
    ['className="float-right"', 'x.tsx', 'tailwind', true],
    ['className="border-l"', 'x.tsx', 'tailwind', true],
    ['className="rounded-l-md rounded-tr-lg"', 'x.tsx', 'tailwind', true],
    ['className="left-0 right-0"', 'x.tsx', 'tailwind', true],
    // what does not
    ['a { margin-inline-start: 8px; }', 'x.css', null, false],
    ['a { padding-inline-end: 1rem; }', 'x.css', null, false],
    ['a { border-inline-start: 1px solid var(--line); }', 'x.css', null, false],
    ['a { border-start-start-radius: 8px; }', 'x.css', null, false],
    ['a { inset-inline-start: 0; }', 'x.css', null, false],
    ['a { direction: ltr; text-align: left; }', 'x.css', null, false], // an LTR island: left is its start
    ['a { direction: ltr; } b { text-align: left; }', 'x.css', 'css-value', true], // the island is the block, not the file
    ['a { text-align: start; }', 'x.css', null, false],
    ['a { text-align: end; }', 'x.css', null, false],
    ['a { float: inline-start; }', 'x.css', null, false],
    ['// was margin-left: 8px, now logical', 'x.css', null, false],
    ['/* the old rule used text-align: left here */', 'x.css', null, false],
    ["t('a.note', 'right-to-left: the mark is on the left')", 'x.tsx', null, false],
    ['style={{ marginInlineStart: 8 }}', 'x.tsx', null, false],
    ["style={{ textAlign: 'start' }}", 'x.tsx', null, false],
    [
      "import { Text } from 'react-native';\nconst s = { textAlign: 'right' };",
      'apps/mobile/app/x.tsx',
      null,
      false,
    ],
    ["const s = { textAlign: 'right' };", 'apps/mobile/src/z.tsx', null, false], // the path alone is enough
    [
      "import { Text } from 'react-native';\nconst s = { marginStart: 4, paddingEnd: 8 };",
      'apps/mobile/app/x.tsx',
      null,
      false,
    ],
    ['className="ms-2 me-4 ps-2 pe-2"', 'x.tsx', null, false],
    ['className="text-start text-end"', 'x.tsx', null, false],
    ['className="border-s border-e"', 'x.tsx', null, false],
    ['className="rounded-s-md rounded-se-lg"', 'x.tsx', null, false],
    ['className="start-0 end-0"', 'x.tsx', null, false],
    ['className="inset-x-0"', 'x.tsx', null, false],
    ['const a = { top: 0, left: 0 };', 'x.tsx', null, false], // a plain object, not a positioned box
    ['type Box = { top: number; left: number };', 'x.tsx', null, false], // a type literal is not a style
    ['const { left, right } = rect;', 'x.tsx', null, false], // a destructure of a measurement
    ['a { transform: translateX(-50%); }', 'x.css', null, false], // one fixed axis, nothing to mirror
    ['a { box-shadow: 2px 0 0 var(--line); }', 'x.css', null, false], // a deliberate light direction
    ['a { margin: 0 8px 0 0; }', 'x.css', null, false], // shorthand order is not a side property we read
  ];
  let bad = 0;
  for (const [source, rel, expected, shouldCount] of cases) {
    // An island hit is an allowance the run makes, not a finding: the self-test compares what the run
    // would fail on, which is the same thing --ratchet counts.
    const hits = scanFile(rel, source).filter((hit) => !hit.island);
    const matched = expected ? hits.some((hit) => hit.category === expected) : false;
    const ok = shouldCount ? matched : hits.length === 0;
    if (!ok) {
      bad += 1;
      console.log(
        `FAIL ${shouldCount ? 'missed' : 'false positive'}: ${JSON.stringify(source)} -> ${JSON.stringify(hits.map((h) => h.literal))}`,
      );
    }
  }
  // A comment must not hide a hit on the next line, and must not move the line it is on.
  const mixed = scanFile(
    'x.tsx',
    '// margin-left: 8px in a comment\nconst a = { marginRight: 4 };\n',
  );
  if (mixed.length !== 1 || mixed[0].line !== 2) {
    bad += 1;
    console.log(`FAIL the comment stripper moved or hid a hit: ${JSON.stringify(mixed)}`);
  }
  console.log(`${bad === 0 ? '✓' : '✖'} self-test: ${cases.length + 1} cases, ${bad} failed`);
  return bad === 0 ? 0 : 1;
}

process.exit(main(process.argv.slice(2)));

#!/usr/bin/env node
/**
 * A colour written literally in source is a colour the themes cannot change.
 *
 * PharmaOS ships two themes and one direction. A hex that reads correctly on the light page is
 * wrong on the dark one, and nobody sees it until a pharmacy opens the app at night: the design
 * lane already paid for this once, with 413 fixed palette utilities that made three screens
 * unreadable in dark. The design-system gate counts a raw-colour backlog against a ceiling, which
 * is the right shape for a debt number and the wrong shape for a rule: a ceiling above zero lets
 * one more literal in without a word. This is the other shape - a check that fails.
 *
 * WHAT COUNTS (deliberately narrow, so the answer is never arguable):
 *   hex           #abc  #abcd  #aabbcc  #aabbccdd, with a boundary after the last digit so a
 *                 commit sha, a ULID or a 7-digit fragment is not a colour. The three- and
 *                 four-digit forms also have to sit in a colour slot, because in prose #108 is an
 *                 issue number and not a colour
 *   functions     rgb(…) rgba(…) hsl(…) hsla(…), in either the comma or the space syntax,
 *                 when the arguments are literal - rgb(var(--brand-rgb) / .4) is a token
 *                 reference, and rgb(${r}, ${g}, ${b}) is a value the screen computed, so neither
 *                 is a literal colour
 *   named         a CSS colour keyword (white, black, red, silver …) only where it is a VALUE:
 *                 a CSS declaration in a colour property, a style-object property, a fill /
 *                 stroke / color attribute, or a Tailwind arbitrary value. Never in prose, so
 *                 «أحمر» in an Arabic string and the word "white" in a comment are not colours
 *   Tailwind      a palette utility (bg-white, text-black, bg-slate-500), an arbitrary colour
 *                 (bg-[#fff], text-[rgb(0,0,0)], border-[1px_solid_red]), and @apply carrying
 *                 either into a stylesheet - all of them the same fixed value in both themes,
 *                 which is the defect this file exists to stop
 *
 * WHAT DOES NOT COUNT, and why each one is decided rather than forgotten:
 *   comments      a hex in a comment is a note about a colour, not a colour. The design lane's
 *                 files explain their decisions with the old values in prose ("was #0f172a"),
 *                 and a guard that reads those is a guard people switch off. Comments are
 *                 stripped before anything is measured - strings are respected while doing it,
 *                 so 'https://…' is not read as a comment
 *   ids and refs  url(#gradient), href="#main", &#8217;: a reference, not a colour
 *   currentColor  and transparent: the two keywords that already follow the theme
 *   token file    apps/web/src/app/globals.css: a custom-property DECLARATION (--x: …) is the
 *                 one place a literal belongs, and the only file where one is allowed. A hex
 *                 anywhere else in that file is a violation like any other
 *   brand art     brand/*.svg and apps/web/public/brand/*.svg: the logo's colours are the brand
 *                 mark, not theme values. The app draws the lockup with currentColor where it
 *                 has to follow the theme (apps/web/src/components/brand.tsx); these files are
 *                 the static artwork that leaves the app
 *   not shipped   *.md, tests, the render harness, scripts and tooling: they do not render a
 *                 screen. They are counted in the inventory and never fail the run, so the
 *                 inventory is complete without making the rule lie
 *
 * USAGE
 *   node tools/design-rules/check-hardcoded-colour.mjs                 gate: exit 1 on any literal
 *                                                                     (npm run check:colour in apps/web)
 *   node tools/design-rules/check-hardcoded-colour.mjs --inventory     the survey: grouped counts,
 *                                                                     every location, exit 0
 *   node tools/design-rules/check-hardcoded-colour.mjs --ratchet FILE  fail only above a recorded
 *                                                                     per-file count (may only fall)
 *   node tools/design-rules/check-hardcoded-colour.mjs --write-ratchet FILE
 *   node tools/design-rules/check-hardcoded-colour.mjs --self-test     prove the detector: true
 *                                                                     positives, and the false ones
 *   node tools/design-rules/check-hardcoded-colour.mjs --only PATH     scan one file or subtree
 *
 * The same detector is what --self-test exercises and what the run uses, so the proof is about
 * this file rather than about a copy of it.
 */
/* this is a gate: its report is stdout. The path rule in eslint.config.mjs says this once for tools/**; a per-file directive
   here would be a second copy of it, and a directive that suppresses nothing is worse than none. */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

import { PALETTE } from './patterns.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SELF = 'tools/design-rules/check-hardcoded-colour.mjs';

// ---------------------------------------------------------------------------------------------
// The vocabulary
// ---------------------------------------------------------------------------------------------

/** 3, 4, 6 or 8 hex digits, and nothing longer: a 40-character sha starts with 8 and continues. */
const HEX = /#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![0-9a-zA-Z_-])/g;

/** rgb()/rgba()/hsl()/hsla(), read with a paren scan so a nested var() cannot confuse it. */
const FN = /\b(rgba?|hsla?)\(/g;

/** The 148 CSS colour keywords. `transparent` and `currentColor` are deliberately absent. */
const NAMED = new Set(
  (
    'aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet ' +
    'brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan ' +
    'darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen ' +
    'darkorange darkorchid darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey ' +
    'darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite ' +
    'forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew ' +
    'hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue ' +
    'lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon ' +
    'lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime ' +
    'limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple ' +
    'mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue ' +
    'mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid ' +
    'palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum ' +
    'powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown seagreen ' +
    'seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan ' +
    'teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen'
  ).split(/\s+/),
);

/** Properties whose value can be a colour, so a keyword there is a colour and not a word. */
const COLOUR_PROPERTY =
  /^(?:color|background|background-color|background-image|border|border-(?:top|right|bottom|left|block|inline)(?:-(?:start|end|color|width|style))?|border-color|border-(?:top|right|bottom|left)-color|outline|outline-color|box-shadow|text-shadow|text-decoration-color|caret-color|accent-color|column-rule-color|fill|stroke|stop-color|flood-color|lighting-color|-webkit-text-fill-color|scrollbar-color)$/;

/** A style-object property in JS, or the same property in a CSS-in-JS object. */
const STYLE_PROPERTY =
  /\b(color|backgroundColor|borderColor|border(?:Top|Right|Bottom|Left|Block|Inline)(?:Start|End)?Color|outlineColor|textDecorationColor|caretColor|accentColor|fill|stroke|stopColor|floodColor|lightingColor|shadowColor|tintColor|placeholderTextColor|selectionColor|underlayColor|textShadowColor)\s*:\s*(['"])([A-Za-z]+)\2/g;

/** The same thing as an attribute: fill="white", stroke="black", bgcolor="…". */
const COLOUR_ATTRIBUTE =
  /\b(fill|stroke|color|stop-color|flood-color|lighting-color|bgcolor)\s*=\s*(['"])([A-Za-z]+)\2/g;

/** A Tailwind arbitrary value on a utility that paints, and what is inside the brackets. */
const ARBITRARY =
  /\b(?:bg|text|border|border-[xytrblse]|ring|ring-offset|divide|outline|fill|stroke|from|via|to|shadow|decoration|accent|caret|placeholder)-\[([^\]]+)\]/g;

// ---------------------------------------------------------------------------------------------
// Files: what is scanned, and what is counted but never failed
// ---------------------------------------------------------------------------------------------

const IGNORED_DIRS = new Set([
  // A SCORING SKILL IS NOT A PRODUCT SURFACE. When the skill's eval fixtures were in this tree, 40
  // of the 64 literals this gate reported were in their stylesheets and html, which made the
  // product's own debt unreadable. The fixtures left for the private holdout repository on 30 Dec
  // 2026 (docs/design-rounds/holdout.md); `skills/` is still skipped for the skill's own scripts and
  // the delegate skills. Same defect as a gate that reads a subset and calls it coverage, one layer
  // over: a population wider than the rule.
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
]);

const SOURCE = /\.(ts|tsx|js|jsx|mjs|cjs|css|html|svg|md)$/;

/**
 * The files that DEFINE a theme, and so are the one place a literal belongs. Each entry has a reason
 * that would have to be false for the allowance to be wrong.
 *
 * globals.css is the app's palette. The three Electron pages are separate documents that render
 * before the app (or when it will not start), so they cannot read it; each carries its own token
 * block with a dark value for every colour and reads var(--token) everywhere below it, which is the
 * same rule at a smaller scale rather than an exemption from it.
 */
const TOKEN_FILES = [
  { path: 'apps/web/src/app/globals.css', why: "the app's token and theme file" },
  {
    path: 'apps/desktop/resources/splash.html',
    why: 'renders before the app exists, so it carries its own token block',
  },
  {
    path: 'apps/desktop/resources/setup.html',
    why: 'renders before the app exists, so it carries its own token block',
  },
  {
    path: 'apps/desktop/resources/recovery.html',
    why: 'renders when the app will not start, so it carries its own token block',
  },
];
const isTokenFile = (rel) => TOKEN_FILES.some((entry) => entry.path === rel);

/**
 * The two files (patterns, not a growing list) where a literal is legitimate. Every entry has a
 * reason that would have to be false for the exemption to be wrong, and the run fails when an
 * exemption matches nothing - an exemption nobody can re-justify is how a guard becomes decoration.
 */
const EXEMPT_FILES = [
  {
    pattern: /^brand\/[^/]+\.svg$/,
    why: "brand artwork: the logo's colours are the brand mark, not a theme value",
  },
  {
    pattern: /^apps\/web\/public\/brand\/[^/]+\.svg$/,
    why: 'the same artwork, served to the browser',
  },
];

/** Where a file sits, for the inventory. First match wins; order is most specific first. */
const AREAS = [
  ['packages/ui (primitives, tokens)', /^packages\/ui\//],
  ['apps/web screens', /^apps\/web\/src\/app\//],
  ['apps/web components', /^apps\/web\/src\/components\//],
  ['apps/web lib', /^apps\/web\/src\/lib\//],
  ['apps/web styles', /^apps\/web\/src\/app\/globals\.css$/],
  ['apps/mobile', /^apps\/mobile\//],
  ['apps/desktop (electron pages)', /^apps\/desktop\//],
  ['brand artwork', /^(?:brand|apps\/web\/public\/brand)\//],
  ['apps/api', /^apps\/api\//],
  ['harness', /^apps\/web\/harness\//],
  ['web scripts', /^apps\/web\/scripts\//],
  ['tooling', /^tools\//],
  ['installer', /^installer\//],
  ['docs', /\.md$/],
];

function areaOf(rel) {
  for (const [name, pattern] of AREAS) if (pattern.test(rel)) return name;
  return 'other';
}

/**
 * Enforced means "this file renders a screen the product ships". Everything else is counted and
 * printed, because the inventory has to be complete, but it cannot break a theme.
 */
function enforced(rel) {
  if (/\.md$/.test(rel)) return false;
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(rel)) return false;
  if (/^apps\/web\/harness\//.test(rel)) return false;
  if (/^apps\/web\/scripts\//.test(rel)) return false;
  if (/^tools\//.test(rel)) return false;
  if (/^docs\//.test(rel)) return false;
  if (/^apps\/api\//.test(rel)) return false;
  if (/^installer\//.test(rel)) return false;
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

// ---------------------------------------------------------------------------------------------
// Reading a file without its comments, keeping every line where it was
// ---------------------------------------------------------------------------------------------

/**
 * Blank out comments, and only comments. Quotes are tracked, so the `//` in 'https://…' is part of
 * a string and the `#` in a comment never reaches the detector. Newlines are preserved, so the line
 * a violation is reported on is the line a person will find it on.
 *
 * A single or double quote only opens a string when it CLOSES on the same line: a JavaScript string
 * written with either of those cannot span a newline, and a regex literal that contains one of them
 * (`(['"])`, `/'/`) is not a string at all. Without that check, one such regex on line 106 of this
 * file put the reader inside a string for the remaining 500 lines and every comment after it read
 * as code - which is exactly how a guard reports a hex that only exists in a sentence.
 */
export function stripComments(text) {
  let out = '';
  let quote = null;
  let i = 0;
  const closesOnThisLine = (start, mark) => {
    for (let j = start; j < text.length && text[j] !== '\n'; j += 1) {
      if (text[j] === '\\') {
        j += 1;
        continue;
      }
      if (text[j] === mark) return true;
    }
    return false;
  };
  while (i < text.length) {
    const c = text[i];
    const next = text[i + 1];
    if (quote) {
      out += c;
      if (c === '\\') {
        out += next ?? '';
        i += 2;
        continue;
      }
      if (c === quote) quote = null;
      i += 1;
      continue;
    }
    if (c === '"' || c === "'") {
      if (closesOnThisLine(i + 1, c)) quote = c;
      out += c;
      i += 1;
      continue;
    }
    if (c === '`') {
      quote = c;
      out += c;
      i += 1;
      continue;
    }
    if (c === '/' && next === '/') {
      while (i < text.length && text[i] !== '\n') i += 1;
      continue;
    }
    if (c === '/' && next === '*') {
      i += 2;
      while (i < text.length && !(text[i] === '*' && text[i + 1] === '/')) {
        if (text[i] === '\n') out += '\n';
        i += 1;
      }
      i += 2;
      continue;
    }
    out += c;
    i += 1;
  }
  return out;
}

const lineAt = (text, index) => text.slice(0, index).split('\n').length;

// ---------------------------------------------------------------------------------------------
// The detector
// ---------------------------------------------------------------------------------------------

/**
 * A hex or a colour function, anywhere in a piece of source. These are unambiguous: no Arabic
 * sentence, no id and no sha contains one, and the two shapes that LOOK like one - a reference
 * (`url(#grad)`, `href="#main"`, `&#8217;`) and a long hash - are excluded by looking at what sits
 * immediately before the `#` and immediately after the last digit.
 */
/**
 * The quoted string a match sits in, if any: from the nearest quote before it to the next one after.
 * Used only to decide whether a short hex is a value or a reference.
 */
function enclosingString(text, index, literal) {
  let best = null;
  for (const mark of ['"', "'", '`']) {
    const start = text.lastIndexOf(mark, index - 1);
    const end = text.indexOf(mark, index + literal.length);
    if (start === -1 || end === -1) continue;
    if (!best || start > best.start) best = { start, end, body: text.slice(start + 1, end) };
  }
  return best;
}

/**
 * A three- or four-digit hex is ambiguous with a reference: `#108` is an issue, `#fff` is white.
 * It counts only where it is a colour slot - the whole of a quoted value, inside a CSS-in-JS string
 * that has a `:` in it, right after `:` or `=`, or anywhere the caller already knows the slot is a
 * colour (a CSS declaration value, a Tailwind bracket). Everywhere else it is read as a reference.
 */
function shortHexIsAColour(text, index, literal, mode) {
  if (mode === 'any') return true;
  if (mode === 'reject') return false;
  const quoted = enclosingString(text, index, literal);
  if (quoted) {
    if (quoted.body.trim() === literal) return true;
    return quoted.body.includes(':');
  }
  return /[:=([]/.test(text[index - 1] ?? '');
}

export function unambiguous(text, { short = 'context' } = {}) {
  const found = [];
  for (const match of text.matchAll(HEX)) {
    const before = text.slice(Math.max(0, match.index - 6), match.index);
    if (/(?:url\(\s*['"]?|href\s*=\s*['"]?|xlinkHref\s*=\s*['"]?|&)$/.test(before)) continue;
    if (match[0].length <= 5 && !shortHexIsAColour(text, match.index, match[0], short)) continue;
    found.push({ index: match.index, literal: match[0], category: 'hex' });
  }
  for (const match of text.matchAll(FN)) {
    const open = match.index + match[0].length - 1;
    let depth = 0;
    let close = open;
    for (let i = open; i < text.length; i += 1) {
      if (text[i] === '(') depth += 1;
      else if (text[i] === ')') {
        depth -= 1;
        if (depth === 0) {
          close = i;
          break;
        }
      }
    }
    const args = text.slice(open + 1, close);
    // A function whose arguments are a custom property is a token reference: rgb(var(--brand-rgb)).
    if (/var\(\s*--/.test(args)) continue;
    // The arguments have to BE numbers. `rgb(${r}, ${g}, ${b})` and `rgb(hex)` build a colour from
    // values the screen computed; they are not a literal, and reporting them is the cry-wolf that
    // gets a guard switched off. Only digits, units, separators and `none` pass.
    if (!/^(?:\s*(?:[-+]?\d*\.?\d+(?:deg|rad|grad|turn|%)?|,|\/|none)\s*)+$/.test(args)) continue;
    found.push({
      index: match.index,
      literal: `${match[1]}(${args})`,
      category: match[1].startsWith('rgb') ? 'rgb' : 'hsl',
    });
  }
  return found;
}

/** Named colours in the places a named colour is a value rather than a word. */
export function namedValues(text) {
  const found = [];
  for (const match of text.matchAll(STYLE_PROPERTY)) {
    if (NAMED.has(match[3].toLowerCase()))
      found.push({
        index: match.index,
        literal: `${match[1]}: ${match[2]}${match[3]}${match[2]}`,
        category: 'named',
      });
  }
  for (const match of text.matchAll(COLOUR_ATTRIBUTE)) {
    if (NAMED.has(match[3].toLowerCase()))
      found.push({ index: match.index, literal: `${match[1]}="${match[3]}"`, category: 'named' });
  }
  return found;
}

/**
 * Tailwind arbitrary values that carry a colour. Reported as `arbitrary` rather than as the hex
 * inside them, because the repair is the bracket's: bg-[#fff] becomes bg-surface, not "#fff becomes
 * a token" - and a hex inside a longer bracket (shadow-[0_1px_2px_#000]) is the same repair.
 */
export function arbitraryColours(text) {
  const found = [];
  for (const match of text.matchAll(ARBITRARY)) {
    const value = match[1].trim();
    if (/^var\(--/.test(value)) continue; // a token reference inside brackets is the intended way
    // A colour can be one word in a compound value: border-[1px_solid_red], shadow-[0_1px_2px_#000].
    const words = value.split(/[_\s]+/);
    if (
      unambiguous(value, { short: 'any' }).length ||
      words.some((word) => NAMED.has(word.toLowerCase()))
    )
      found.push({
        index: match.index,
        literal: match[0],
        category: 'arbitrary',
        end: match.index + match[0].length,
      });
  }
  return found;
}

/** Tailwind palette utilities: bg-white, text-black, bg-slate-500. Shared with the design gate. */
export function paletteUtilities(text) {
  const found = [];
  for (const match of text.matchAll(PALETTE)) {
    if (match[0].startsWith('#')) continue; // the hex alternative, counted by unambiguous()
    found.push({ index: match.index, literal: match[0], category: 'palette' });
  }
  return found;
}

/** A CSS declaration value: hex, function, or a keyword in a colour property. */
export function cssDeclarations(text, rel) {
  const found = [];
  for (const match of text.matchAll(/(^|[;{}])\s*([-a-zA-Z_][-a-zA-Z0-9_]*)\s*:\s*([^;{}]*)/g)) {
    const property = match[2].toLowerCase();
    const value = match[3];
    const index = match.index + match[0].indexOf(match[2]);
    if (isTokenFile(rel) && property.startsWith('--')) continue; // the token definition itself
    for (const hit of unambiguous(value, { short: 'any' }))
      found.push({ ...hit, index: index + value.indexOf(hit.literal) });
    if (COLOUR_PROPERTY.test(property)) {
      for (const word of value.match(/\b[a-zA-Z]{3,}\b/g) ?? []) {
        if (NAMED.has(word.toLowerCase()))
          found.push({
            index: index + value.indexOf(word),
            literal: `${property}: ${word}`,
            category: 'named',
          });
      }
    }
  }
  return found;
}

/**
 * What to do instead, in the terms of the surface the literal was found on. A web screen has a token
 * file and a utility scale; a React Native screen has neither; an Electron splash page loads before
 * the app exists. Advice that names the wrong one of those is advice a reader learns to skip.
 */
function remedyFor(file, categories) {
  const mobile = /^apps\/mobile\//.test(file);
  const staticPage = /\.(html|svg)$/.test(file);
  const css = /\.css$/.test(file);
  if (mobile)
    return "React Native has no CSS variables: put the value in the app's theme module and read it from there, so the dark palette changes it in one place";
  if (staticPage)
    return 'this page loads before the app and has no token file: declare the colour once as a custom property on this page and give the dark value under prefers-color-scheme, so the splash is not the only white screen at night';
  if (css)
    return `declare a --token in ${TOKEN_FILES[0].path} and read var(--token) here; a colour is the one value that has to differ between the light and dark blocks`;
  const parts = new Set(categories);
  const advice = [];
  if (parts.has('palette'))
    advice.push(
      'bg-white / text-black / bg-slate-500 are fixed palette values; the surface and text tokens carry the light and dark pair',
    );
  if (parts.has('arbitrary'))
    advice.push(
      'bg-[#fff] and text-[rgb(…)] bypass the scale; use bg-surface, or bg-[var(--surface)] if no utility exists',
    );
  if (parts.has('named'))
    advice.push(
      'a CSS colour name is the same fixed value in both themes; use the token (bg-surface, text-foreground)',
    );
  if (parts.has('hex') || parts.has('rgb') || parts.has('hsl'))
    advice.push(
      `use a token utility (bg-surface, text-foreground, border-line) or var(--token) from ${TOKEN_FILES[0].path}`,
    );
  return advice.join('; ');
}

/** Scan one file's text. Returns violations with file, line, literal and what to do instead. */
export function scanFile(rel, raw) {
  const text = stripComments(raw);
  const hits = [];
  if (/\.css$/.test(rel)) {
    hits.push(...cssDeclarations(text, rel));
    // @apply carries a utility into a stylesheet. It is the one place a palette utility can appear
    // in a .css file without being a selector that DEFINES that utility.
    for (const apply of text.matchAll(/@apply\s+([^;]+);/g)) {
      for (const hit of paletteUtilities(apply[1]))
        hits.push({ ...hit, index: (apply.index ?? 0) + hit.index });
      for (const hit of arbitraryColours(apply[1]))
        hits.push({ ...hit, index: (apply.index ?? 0) + hit.index });
    }
  } else if (/\.(ts|tsx|js|jsx|mjs|cjs)$/.test(rel)) {
    // The bracket wins: a colour inside bg-[…] is reported once, as the bracket, with the
    // bracket's repair. Everything else is reported where it was written.
    const brackets = arbitraryColours(text);
    const inside = (index) => brackets.some((b) => index >= b.index && index < b.end);
    hits.push(...brackets);
    hits.push(...unambiguous(text).filter((hit) => !inside(hit.index)));
    hits.push(...namedValues(text));
    hits.push(...paletteUtilities(text));
  } else if (/\.md$/.test(rel)) {
    // Prose, read as it is written: a hex in a document is an example or a note about the value a
    // screen used to carry. Never enforced, counted so the inventory is complete. The short form is
    // rejected here outright, because in a sentence `#108` is an issue number and never a colour.
    hits.push(...unambiguous(raw, { short: 'reject' }));
  } else if (/\.(html|svg)$/.test(rel)) {
    // A static page carries its stylesheet in a <style> element. That element is CSS and is read
    // as CSS; the rest of the file is markup. Reading both would report every hex in the sheet
    // twice - once as a hex in the file, once as a declaration - and a doubled count is how a
    // number stops being worth reading.
    let outside = text;
    for (const style of text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)) {
      const bodyStart = (style.index ?? 0) + style[0].indexOf('>') + 1;
      for (const hit of cssDeclarations(style[1], rel))
        hits.push({ ...hit, index: bodyStart + hit.index });
      outside =
        outside.slice(0, style.index) +
        ' '.repeat(style[0].length) +
        outside.slice((style.index ?? 0) + style[0].length);
    }
    hits.push(...unambiguous(outside));
    hits.push(...namedValues(outside));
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
  const exempted = [];
  const usedExemptions = new Set();
  let tokenDeclarations = 0;
  for (const rel of files) {
    const raw = readFileSync(join(ROOT, rel), 'utf8');
    if (isTokenFile(rel)) {
      // The literals a theme file holds are the point of it, not a finding. Counted, so the
      // inventory can say how much of the tree's colour lives where it belongs.
      for (const match of stripComments(raw).matchAll(/--[a-z0-9-]+\s*:\s*([^;{}]+)/g))
        if (unambiguous(match[1], { short: 'any' }).length) tokenDeclarations += 1;
    }
    const exemption = EXEMPT_FILES.find((entry) => entry.pattern.test(rel));
    const hits = scanFile(rel, raw);
    if (exemption) {
      usedExemptions.add(exemption.pattern.source);
      if (hits.length) exempted.push({ rel, why: exemption.why, count: hits.length });
      continue;
    }
    for (const hit of hits) violations.push({ ...hit, enforced: enforced(rel), area: areaOf(rel) });
  }
  // An exemption that matches nothing is an exemption nobody can re-justify: the artwork it was
  // written for is gone or now follows the theme, and the pattern sits there waving through the
  // next file that happens to match it. The design gate fails on the same shape for its attribute
  // exemptions, and this is the same rule for the same reason.
  const staleExemptions = EXEMPT_FILES.filter((entry) => !usedExemptions.has(entry.pattern.source));

  const inventory = flag('inventory');
  const ratchetPath = option('ratchet');
  const writePath = option('write-ratchet');

  const failing = violations.filter((v) => v.enforced);

  // A partial scan cannot judge an exemption: the files it covers are not all the files.
  if (staleExemptions.length && !inventory && !only) {
    for (const entry of staleExemptions)
      console.error(
        `✖ the exemption ${entry.pattern} matches no file - delete it, or restore the artwork it was written for`,
      );
    return 1;
  }

  if (inventory) {
    printInventory(
      failing,
      violations.filter((v) => !v.enforced),
      exempted,
      files.length,
      tokenDeclarations,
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
      `wrote ${writePath}: ${failing.length} literal colour(s) in ${Object.keys(sorted).length} file(s)`,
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
    const problems = [];
    const gained = [];
    for (const [file, hits] of byFile) {
      const allowed = budget[file] ?? 0;
      if (hits.length > allowed) gained.push({ file, hits, allowed, added: hits.length - allowed });
      else if (hits.length < allowed)
        problems.push(
          `${file} declares ${hits.length}, ratchet ${allowed} - lower it to ${hits.length} with --write-ratchet`,
        );
    }
    for (const file of Object.keys(budget))
      if (!byFile.has(file))
        problems.push(
          `${file} has a ratchet of ${budget[file]} and no literal left - delete the line`,
        );

    // The person who added a literal has to be able to see what they added, in which file, and
    // where that leaves the total. A count that only says "over budget" sends them looking.
    if (gained.length) {
      const total = [...byFile.values()].reduce((sum, hits) => sum + hits.length, 0);
      const ceiling = Object.values(budget).reduce((sum, n) => sum + n, 0);
      for (const entry of gained) {
        console.error(
          `\n✖ ${entry.file} gained ${entry.added} literal colour${entry.added === 1 ? '' : 's'}` +
            ` (now ${entry.hits.length}, ratchet ${entry.allowed})`,
        );
        for (const hit of entry.hits)
          console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
        console.error(
          `  → ${remedyFor(
            entry.file,
            entry.hits.map((hit) => hit.category),
          )}`,
        );
      }
      // The total is the SUM of the per-file numbers, not a second bound: a literal that leaves one
      // file does not pay for one that arrives in another, and the total stays 24 while the gate
      // fails. Say which case this is, or the number reads as the rule and looks arbitrary.
      console.error(
        total > ceiling
          ? `\n✖ the total is now ${total} literal colour(s) in ${byFile.size} file(s); ` +
              `${ratchetPath} allows ${ceiling}. The ratchet may only fall - remove the literal, ` +
              'or regenerate it in a commit that removes one.'
          : `\n✖ the total is still ${total}, which is within the ceiling of ${ceiling} - but the ` +
              'per-file number is the bound this rule enforces, so a literal that leaves one file ' +
              'does not pay for one that arrives in another.',
      );
      // A file that went UNDER its number in the same change is the other half of the same fact, and
      // leaving it unsaid is how the next run finds a stale line nobody was told to lower.
      for (const problem of problems) console.error(`  ${problem}`);
      return 1;
    }
    for (const problem of problems) console.error(`  ${problem}`);
    if (problems.length) {
      console.error(`✖ ${problems.length} file(s) disagree with the ratchet in ${ratchetPath}`);
      return 1;
    }
    const total = Object.values(budget).reduce((sum, n) => sum + n, 0);
    console.log(
      `✓ no file is above its ratchet: ${total} literal colour(s) in ${Object.keys(budget).length} file(s), ${failing.length} measured`,
    );
    return 0;
  }

  if (!failing.length) {
    const counted = violations.length - failing.length;
    console.log(
      `✓ no literal colour in shipped source (${files.length} files scanned; ` +
        `${counted} in tests, harness, tooling and docs, counted only; ` +
        `${exempted.length} exempt artwork file(s))`,
    );
    return 0;
  }
  // One block per file: the file, its lines, then one remedy for the file. A per-line remedy turns
  // a 119-line finding into a 240-line wall, and a wall is skimmed rather than fixed.
  const byFile = new Map();
  for (const v of failing) {
    if (!byFile.has(v.file)) byFile.set(v.file, []);
    byFile.get(v.file).push(v);
  }
  for (const [file, hits] of byFile) {
    console.error(`\n${file}  (${hits.length} literal colour${hits.length === 1 ? '' : 's'})`);
    for (const hit of hits)
      console.error(`  ${String(hit.line).padStart(5)}  ${hit.literal}  [${hit.category}]`);
    console.error(
      `  → ${remedyFor(
        file,
        hits.map((h) => h.category),
      )}`,
    );
  }
  console.error(
    `\n✖ ${failing.length} literal colour(s) in ${byFile.size} file(s). A literal is the same value in the ` +
      'light theme and the dark one, so it is a place a theme breaks without anyone noticing.',
  );
  return 1;
}

function printInventory(enforcedHits, otherHits, exempted, scanned, tokenDeclarations) {
  console.log(
    `scanned ${scanned} files; ${enforcedHits.length} literal colour(s) in shipped source, ${otherHits.length} in tests, tooling and docs; ${tokenDeclarations} token declarations in ${TOKEN_FILES.length} theme files, where a literal belongs\n`,
  );
  const byArea = new Map();
  for (const hit of [...enforcedHits, ...otherHits]) {
    const key = hit.area;
    if (!byArea.has(key)) byArea.set(key, []);
    byArea.get(key).push(hit);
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
  if (exempted.length) {
    console.log('exempt (named, with a reason):');
    for (const entry of exempted)
      console.log(`    ${entry.rel}  ${entry.count} literal(s) - ${entry.why}`);
  }
}

// ---------------------------------------------------------------------------------------------
// The proof: every shape the detector must catch, and every shape it must not
// ---------------------------------------------------------------------------------------------

function selfTest() {
  const cases = [
    // what counts
    ["const a = '#fff';", 'hex', true],
    ["const a = '#FFFFFF';", 'hex', true],
    ["const a = '#0f172a';", 'hex', true],
    ["const a = '#0f172a80';", 'hex', true],
    ['style={{ color: "red" }}', 'named', true],
    ['<path fill="white" />', 'named', true],
    ["const s = { backgroundColor: 'Black' };", 'named', true],
    ['className="bg-white"', 'palette', true],
    ['className="text-slate-500 border-emerald-200"', 'palette', true],
    ['className="bg-[#fff]"', 'arbitrary', true],
    ['className="text-[rgb(0,0,0)]"', 'arbitrary', true],
    ['className="border-[white]"', 'arbitrary', true],
    ['background: rgb(15 23 42 / 0.16);', 'rgb', true],
    ['color: rgba(0, 0, 0, 0.5);', 'rgb', true],
    ['color: hsl(210 40% 98%);', 'hsl', true],
    ['box-shadow: 0 1px 2px black;', 'named', true],
    // what does not
    ['// was #0f172a before the token', null, false],
    ['/* the lockup was #0F172A on a dark sidebar */', null, false],
    ['const sha = "a2d9d30fd9bfff7ef0d84";', null, false],
    ['const id = "01MA526XNQ88GRYGF1ZPS35C0A";', null, false],
    ['const inv = "INV-20260713-0001";', null, false],
    ["t('pos.printer_missing', 'مفيش طابعة، اللون أبيض')", null, false],
    ['<use href="#mark" />', null, false],
    ['fill="url(#gradient)"', null, false],
    ['fill="currentColor"', null, false],
    ['background: transparent;', null, false],
    ['className="bg-[var(--surface)]"', null, false],
    ['color: rgb(var(--brand-rgb) / 0.4);', null, false],
    ['const KEY = 0x0A000000;', null, false],
    ['const part = "512-345-678";', null, false],
    ['const url = "https://example.test/#top";', null, false],
    ['const frag = "#1234567890abc";', null, false], // 13 hex digits: not a colour
    ["const ref = 'see #108 for the fix';", null, false], // a three-digit hex in prose is an issue
    ["const c = '#fff';", 'hex', true], // the whole of a quoted value is a colour slot
    ["el.style.cssText = 'background:#fff;color:#000';", 'hex', true], // a CSS-in-JS string
    ['<style>body{background:#eee}</style>', 'hex', true],
  ];
  let bad = 0;
  for (const [source, expected, shouldCount] of cases) {
    // The same order the scan uses: comments out first, then the bracket, then the rest.
    const text = stripComments(source);
    const hits = [
      ...arbitraryColours(text),
      ...unambiguous(text),
      ...namedValues(text),
      ...paletteUtilities(text),
      ...cssDeclarations(text, 'x.css'),
    ];
    const matched = hits.some((hit) => (expected ? hit.category === expected : false));
    const any = hits.length > 0;
    const ok = shouldCount ? matched : !any;
    if (!ok) {
      bad += 1;
      console.log(
        `FAIL ${shouldCount ? 'missed' : 'false positive'}: ${JSON.stringify(source)} -> ${JSON.stringify(hits)}`,
      );
    }
  }
  // The token file's own declarations are allowed; the same line in any other css is not.
  const tokenCase = cssDeclarations('  --page-bg: #ffffff;', TOKEN_FILES[0].path);
  const cssCase = cssDeclarations('  --page-bg: #ffffff;', 'apps/web/src/app/other.css');
  if (tokenCase.length !== 0) {
    bad += 1;
    console.log(
      `FAIL a token declaration in ${TOKEN_FILES[0].path} was reported: ${JSON.stringify(tokenCase)}`,
    );
  }
  if (cssCase.length !== 1) {
    bad += 1;
    console.log(
      `FAIL a token declaration outside ${TOKEN_FILES[0].path} was not reported: ${JSON.stringify(cssCase)}`,
    );
  }
  // A document is prose: the short form is never a colour there.
  if (unambiguous('#abc', { short: 'reject' }).length !== 0) {
    bad += 1;
    console.log('FAIL a three-digit hex in prose was read as a colour');
  }
  // Comments must not hide a violation on the next line, and must not move the line it is on.
  const mixed = stripComments('// #fff in a comment\nconst a = "#000";\n');
  if (lineAt(mixed, mixed.indexOf('#000')) !== 2) {
    bad += 1;
    console.log('FAIL a comment moved the line number of the violation under it');
  }
  if (unambiguous(mixed).length !== 1) {
    bad += 1;
    console.log(
      `FAIL the comment stripper let a comment through: ${JSON.stringify(unambiguous(mixed))}`,
    );
  }
  console.log(`${bad === 0 ? '✓' : '✖'} self-test: ${cases.length + 4} cases, ${bad} failed`);
  return bad === 0 ? 0 : 1;
}

process.exit(main(process.argv.slice(2)));

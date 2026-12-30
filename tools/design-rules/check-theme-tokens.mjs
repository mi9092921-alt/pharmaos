#!/usr/bin/env node
/**
 * A theme block must never restate a token a breakpoint query overrides.
 *
 * Why this exists: --content-max was set in :root, set again inside
 * [data-theme='light'], and overridden at min-width 80rem. A [data-theme]
 * selector outranks :root, so the light block won and the page cap stayed
 * 1024px in light while dark got 1280px. Nothing in the file looked wrong -
 * the value in the light block was correct - and it stayed invisible until a
 * value wide enough to overflow landed in the narrower theme.
 *
 * The rule: for every custom property set by a media query with a breakpoint
 * condition (min-width / max-width), that property must NOT also be declared
 * inside a [data-theme] block. A print query is a different surface and is
 * allowed, because it is ordered to win where it should.
 *
 * Run: node tools/design-rules/check-theme-tokens.mjs [path/to/globals.css]
 * Exit 1 and print every offending token, or exit 0 and print what it compared.
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

// RESOLVED FROM THE REPO ROOT, NOT THE CWD. This gate was wired into the runner tonight and immediately
// crashed with ENOENT: it defaulted to 'apps/web/src/app/globals.css', which only exists when the process
// starts at the repo root, and the runner starts in apps/web. A path that depends on where you stand is a
// path that works for the person who wrote it.
const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const file = process.argv[2] ?? resolve(REPO_ROOT, 'apps/web/src/app/globals.css');
const css = readFileSync(file, 'utf8');

/** The body of a brace block that starts at `open` (the index of its `{`). */
function body(open) {
  let depth = 0;
  for (let i = open; i < css.length; i++) {
    if (css[i] === '{') depth++;
    else if (css[i] === '}') {
      depth--;
      if (depth === 0) return css.slice(open + 1, i);
    }
  }
  return '';
}

function tokens(text) {
  const out = [];
  for (const m of text.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/g)) out.push([m[1], m[2].trim()]);
  return out;
}

const breakpoint = new Map(); // token -> [query, value]
for (const m of css.matchAll(/@media[^{]*\{/g)) {
  const head = m[0];
  if (!/(min|max)-(width|inline-size)/.test(head)) continue; // print and the rest are not this bug
  for (const [token, value] of tokens(body(m.index + m[0].length - 1))) {
    if (!breakpoint.has(token)) breakpoint.set(token, []);
    breakpoint.get(token).push([head.replace(/\s+/g, ' ').slice(0, 40), value]);
  }
}

const themed = new Map(); // token -> [theme, value]
for (const m of css.matchAll(/\[data-theme=['"]?([a-z]+)['"]?\]\s*\{/g)) {
  for (const [token, value] of tokens(body(m.index + m[0].length - 1))) {
    if (!themed.has(token)) themed.set(token, []);
    themed.get(token).push([m[1], value]);
  }
}

const offenders = [...breakpoint.keys()].filter((token) => themed.has(token));
console.log(
  `check-theme-tokens: compared ${breakpoint.size} breakpoint tokens against ${themed.size} theme tokens in ${file}`,
);
if (offenders.length) {
  for (const token of offenders) {
    console.log(
      `  SHADOWED ${token}: set by ${JSON.stringify(breakpoint.get(token))} and restated in ${JSON.stringify(themed.get(token))}`,
    );
  }
  console.log(
    `${offenders.length} token(s) a theme block would win over a breakpoint. Remove them from the theme block.`,
  );
  process.exit(1);
}
console.log('no token set by a breakpoint query is restated in a theme block');

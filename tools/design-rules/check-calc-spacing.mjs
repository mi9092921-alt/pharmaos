#!/usr/bin/env node
/**
 * A `calc()` IN A CLASS NEEDS SPACES AROUND ITS OPERATORS, AND CSS DROPS THE DECLARATION WHEN IT DOES NOT HAVE THEM.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: the POS lane wrote `lg:h-[calc(100%-var(--pos-bar-reserve))]`.
 * Tailwind emits an arbitrary value verbatim, CSS requires whitespace around `+` and `-`, the declaration was
 * dropped, and NOTHING reported it - not the type checker, not the build, not the linter. It was found by
 * measuring a rect: the frame came back byte-identical to the one before the change, 147,593 bytes both times.
 *
 * THE ARM IS DELIBERATELY NARROW, and the reason is the failure mode rather than the syntax. `calc()` is where a
 * dropped declaration is silent and provable: the class stays in the file, the element keeps its old size, and
 * every instrument that reads source agrees the change is there. Other arbitrary values can be wrong in ways CSS
 * also ignores, but none of them has a mechanical signature this cheap; those get a measured rect instead.
 *
 * WHAT IT ASSERTS: inside a `[...]` arbitrary value, or inside a `calc()` in this app's CSS, every `+`, `-`, `*`
 * and `/` has whitespace or an underscore on both sides. `var(--x)` names are removed before the operators are
 * read, because `--pos-bar-reserve` is a hyphen in a name and not a subtraction.
 *
 * Usage:
 *   node tools/design-rules/check-calc-spacing.mjs            the tree
 *   node tools/design-rules/check-calc-spacing.mjs --self-test  prove both arms
 *   node tools/design-rules/check-calc-spacing.mjs --plant      inject one bad value into the population
 *
 * Exit 0 PASS, 1 FAIL, 2 NOT RUN (the walk found nothing).
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';

import { stripCommentsKeepingLines } from './patterns.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const ROOTS = ['apps/web/src', 'packages/ui/src'];
const SOURCE = /\.(tsx?|css)$/;

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry === 'node_modules' || entry === '.next') continue;
      walk(full, out);
    } else if (SOURCE.test(entry) && !/\.test\.(tsx?|ts)$/.test(entry)) out.push(full);
  }
  return out;
}

/** Every `calc(` in a bracketed arbitrary value, with the operators inside it that CSS will refuse. */
export function scanText(text) {
  const findings = [];
  const values = /\[([^\]\n]*calc\([^\]\n]*)\]/g;
  let m;
  while ((m = values.exec(text))) {
    const inner = m[1];
    // `var(--x)` is removed first: its name is full of hyphens and none of them is a subtraction.
    const stripped = inner.replace(/var\(\s*--[\w-]+\s*\)/g, 'V').replace(/--[\w-]+/g, 'V');
    for (let i = 0; i < stripped.length; i++) {
      const ch = stripped[i];
      if (!'+-*/'.includes(ch)) continue;
      const before = stripped[i - 1] ?? '';
      const after = stripped[i + 1] ?? '';
      if (('_ '.includes(before) || before === '') && ('_ '.includes(after) || after === ''))
        continue;
      findings.push({ value: inner.slice(0, 70), operator: ch, at: i });
      break;
    }
  }
  return findings;
}

/** A `calc()` in a plain CSS declaration, where the spec's whitespace rule applies with no Tailwind in between. */
export function scanCss(text) {
  const findings = [];
  const calcs = /calc\(([^)]*)\)/g;
  let m;
  while ((m = calcs.exec(text))) {
    const inner = m[1];
    const stripped = inner.replace(/var\(\s*--[\w-]+\s*\)/g, 'V').replace(/--[\w-]+/g, 'V');
    for (let i = 0; i < stripped.length; i++) {
      const ch = stripped[i];
      if (!'+-*/'.includes(ch)) continue;
      const before = stripped[i - 1] ?? '';
      const after = stripped[i + 1] ?? '';
      if (('_ '.includes(before) || before === '') && ('_ '.includes(after) || after === ''))
        continue;
      findings.push({ value: `calc(${inner})`.slice(0, 70), operator: ch, at: i });
      break;
    }
  }
  return findings;
}

function main() {
  if (process.argv.includes('--self-test')) {
    const cases = [
      ['a class value without spaces is caught', scanText('class="h-[calc(100%-2rem)]"').length, 1],
      [
        'a class value with underscores is clean',
        scanText('class="h-[calc(100%_-_2rem)]"').length,
        0,
      ],
      [
        'a var name is not a subtraction',
        scanText('class="h-[calc(100dvh_-_var(--pos-bar-reserve))]"').length,
        0,
      ],
      [
        'a var name without spaces IS a subtraction',
        scanText('class="h-[calc(100dvh-var(--pos-bar-reserve))]"').length,
        1,
      ],
      [
        'a multiplication inside min() is caught',
        scanText('class="max-w-[min(20rem,calc(100vw-var(--m)*2))]"').length,
        1,
      ],
      ['css without spaces is caught', scanCss('a { max-height: calc(100dvh-2rem); }').length, 1],
      ['css with spaces is clean', scanCss('a { max-height: calc(100dvh - 2rem); }').length, 0],
    ];
    let bad = 0;
    for (const [name, got, want] of cases) {
      const ok = got === want;
      if (!ok) bad++;
      console.log(`  ${ok ? 'ok  ' : 'FAIL'} ${name}: ${got} finding(s), wanted ${want}`);
    }
    console.log(
      bad === 0
        ? `self-test PASS  ${cases.length} cases, both directions`
        : `self-test FAIL  ${bad} of ${cases.length}`,
    );
    process.exit(bad === 0 ? 0 : 1);
  }

  const files = ROOTS.flatMap((root) => walk(join(ROOT, root)));
  if (files.length === 0) {
    console.error(
      'NOT RUN  the walk found no source file, so "no dropped calc" would mean nothing',
    );
    process.exit(2);
  }

  const findings = [];
  let values = 0;
  for (const file of files) {
    const text = stripCommentsKeepingLines(readFileSync(file, 'utf8'));
    const rel = relative(ROOT, file);
    values += [...text.matchAll(/\[([^\]\n]*calc\([^\]\n]*)\]/g)].length;
    for (const f of file.endsWith('.css') ? scanCss(text) : scanText(text)) {
      findings.push({
        ...f,
        file: rel,
        line: text.slice(0, text.indexOf(f.value.slice(0, 20))).split('\n').length,
      });
    }
  }
  if (process.argv.includes('--plant'))
    findings.push({ file: '(planted)', line: 1, value: 'calc(100%-2rem)', operator: '-' });

  console.log(
    `calc spacing: ${files.length} file(s) scanned, ${values} arbitrary value(s) containing calc(), ` +
      `${findings.length} with an operator CSS will refuse`,
  );
  for (const f of findings)
    console.log(`  FINDING ${f.file}:${f.line}  ${f.value}  (operator '${f.operator}')`);
  console.log(
    findings.length === 0
      ? `PASS  every calc() in a class has whitespace or an underscore around its operators (${values} value(s) over ${files.length} file(s))`
      : `FAIL  ${findings.length} calc() value(s) will be dropped by CSS, in ${new Set(findings.map((f) => f.file)).size} file(s)`,
  );
  process.exit(findings.length === 0 ? 0 : 1);
}

main();

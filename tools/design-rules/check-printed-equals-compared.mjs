#!/usr/bin/env node
/**
 * THE NUMBER YOU PRINT IS THE NUMBER YOU COMPARED.
 *
 * THE INSTANCE, twice in one night, in two different gates. The target-size gate compared a control's raw rect
 * against the floor and printed Math.round(rect), so a 43.5px control was reported as "UNDER 44x44" - a row
 * whose own numbers say it passed. The contrast gate compared the raw ratio against 4.5 and printed it to two
 * decimals, so a pair at 4.496 failed and printed "4.5:1". Both findings are unactionable for the same reason:
 * the two numbers on the line cannot both be true, and the reader has no way to tell which half is wrong.
 *
 * THE RULE: where a measurement is both compared against a threshold and printed, the printed value and the
 * compared value must be the same value. The usual fix is to round once, at the declaration, and use that
 * number for both.
 *
 * WHAT IT LOOKS FOR, syntactically and on purpose:
 *   - an identifier that is PRINTED through a rounding call - Math.round(x), Math.round(x * 100) / 100,
 *     x.toFixed(n) - and
 *   - the same identifier COMPARED against something - x < need, x >= 4.5, threshold < x - and
 *   - whose own declaration does not round it.
 * A rounded value that is stored in a row and compared later through the row (r.over > 1) is not this defect:
 * the comparison sees the same number the print shows.
 *
 * WHAT IT CANNOT SEE. It reads text, so it cannot follow a value through a helper or a property chain, and it
 * does not judge whether the rounding is the right precision - only that the print and the verdict agree. A
 * gate that compares raw and prints raw, and is wrong about the threshold, passes this and is a different bug.
 *
 * Usage: node tools/design-rules/check-printed-equals-compared.mjs [--list] [--plant]
 */

import { readdirSync, readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const argv = process.argv.slice(2);
const LIST = argv.includes('--list');
const PLANT = argv.includes('--plant');
const SELF = 'check-printed-equals-compared.mjs';

const DIRS = ['tools/design-rules', 'apps/web/harness'];

function gateFiles() {
  const out = [];
  for (const dir of DIRS) {
    let names = [];
    try {
      names = readdirSync(join(ROOT, dir));
    } catch {
      continue;
    }
    for (const name of names) {
      if (!/^check-.*\.mjs$/.test(name) || name === SELF) continue;
      out.push(`${dir}/${name}`);
    }
  }
  return out;
}

// A DECLARATION THAT ROUNDS IS THE FIX, so it is the exemption: `const r = Math.round(ratio(...) * 100) / 100`.
// BOUNDED AT THE STATEMENT, not at the file: `[\s\S]*?` ran to the next Math.round anywhere below, so a plain
// `const r = ratio(a, b);` was read as a rounding declaration because a print three lines later called
// r.toFixed(2). The plant caught it, which is why the plant exists.
const ROUNDED_DECL =
  /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=[^;]{0,240}?(?:Math\.round|Math\.floor|Math\.ceil|\.toFixed\()/;
// A REASSIGNMENT ROUNDS IT TOO. `chainOpacity = Math.round(chainOpacity * 100) / 100` is the same fix written on
// an accumulator instead of a declaration, and a check that only recognised `const` would call the fixed line
// broken and leave the reader to argue with it.
const ROUNDED_ASSIGN =
  /(?<![.\w$])([A-Za-z_$][\w$]*)\s*=[^=;][^;]{0,240}?(?:Math\.round|Math\.floor|Math\.ceil|\.toFixed\()/;
// NOT A PROPERTY. `r.over > 1` compares the value stored on the row, which is the value the print shows; the
// identifier the print rounded is `over`, and matching it here was this check's own first false positive.
const CMP = /(?<![.\w$])([A-Za-z_$][\w$]*)\s*(?:>=|<=|>|<)\s*(?:[A-Za-z_$][\w$.]*|-?\d)/;
const CMP_REV = /(?:[A-Za-z_$][\w$.]*|-?\d)\s*(?:>=|<=|>|<)\s*(?<![.\w$])([A-Za-z_$][\w$]*)/;
const PRINT_ROUND = /(?:Math\.round|Math\.floor|Math\.ceil)\s*\(\s*([A-Za-z_$][\w$]*)\s*[*)\s]/;
const PRINT_FIXED = /([A-Za-z_$][\w$]*)\.toFixed\(/;

export function scan(source) {
  const lines = source.split('\n');
  const rounded = new Set();
  const compared = new Map(); // ident -> first line number
  const printed = new Map(); // ident -> [line numbers]
  // A DECLARATION CAN SPAN LINES: `const arabicRatio =\n  x === 0 ? 0\n  : Math.round(...)`. Reading line by
  // line missed that one and reported a fixed file as broken, which is the second false positive this check
  // produced on its own first run.
  const whole = lines.map((l) => l.replace(/\/\/.*$/, '')).join('\n');
  for (const m of whole.matchAll(new RegExp(ROUNDED_DECL.source, 'g'))) rounded.add(m[1]);
  for (const m of whole.matchAll(new RegExp(ROUNDED_ASSIGN.source, 'g'))) rounded.add(m[1]);
  // A FIXTURE IS NOT A MEASUREMENT. A check that carries sample source in its own test table (`['{delta > 0}
  // {delta.toFixed(2)}', 'signed', true]`) prints and compares inside a quoted string; reading that as code is
  // how this check reported check-bidi-isolation for a line that only describes a bug.
  const inQuotes = (line, at) => {
    const before = line.slice(0, at).replace(/\\'/g, '');
    return (before.match(/'/g) ?? []).length % 2 === 1;
  };
  for (let i = 0; i < lines.length; i += 1) {
    const code = lines[i].replace(/\/\/.*$/, '').replace(/^\s*\*.*$/, '');
    for (const m of [code.match(CMP), code.match(CMP_REV)]) {
      if (m && !compared.has(m[1]) && !inQuotes(code, m.index ?? 0)) compared.set(m[1], i + 1);
    }
    for (const m of [code.match(PRINT_ROUND), code.match(PRINT_FIXED)]) {
      if (!m || inQuotes(code, m.index ?? 0)) continue;
      const at = printed.get(m[1]) ?? [];
      at.push(i + 1);
      printed.set(m[1], at);
    }
  }
  const findings = [];
  for (const [ident, printLines] of printed) {
    if (!compared.has(ident) || rounded.has(ident)) continue;
    findings.push({ ident, comparedAt: compared.get(ident), printedAt: printLines });
  }
  return { findings, rounded: rounded.size, compared: compared.size, printed: printed.size };
}

function report(files) {
  let total = 0;
  let scanned = 0;
  const all = [];
  for (const rel of files) {
    const source = readFileSync(join(ROOT, rel), 'utf8');
    scanned += 1;
    const { findings } = scan(source);
    for (const f of findings) {
      total += 1;
      all.push({ rel, ...f });
    }
  }
  console.log(
    `printed-equals-compared: ${scanned} gate file(s) scanned, ${total} measurement(s) printed rounded but ` +
      'compared raw',
  );
  if (all.length) {
    console.error(
      '\nFAIL: these numbers are compared one way and printed another, so a row can contradict itself:',
    );
    for (const f of all) {
      console.error(
        `  ${f.rel}  ${f.ident} - compared at line ${f.comparedAt}, printed rounded at line ${f.printedAt.join(', ')}`,
      );
    }
    console.error(
      '\n  Fix: round once, at the declaration, and compare and print that value ' +
        '(const r = Math.round(x * 100) / 100; if (r < need) ... print r).',
    );
  } else {
    console.log(
      'printed-equals-compared gate OK: every rounded print is the value that was compared',
    );
  }
  return total;
}

if (PLANT) {
  const dir = mkdtempSync(join(tmpdir(), 'printcmp-'));
  const bad = [
    'const r = ratio(a, b);',
    'if (r < 4.5) {',
    '  console.log(`ratio ${r.toFixed(2)}`);',
    '}',
  ].join('\n');
  const good = [
    'const r = Math.round(ratio(a, b) * 100) / 100;',
    'if (r < 4.5) {',
    '  console.log(`ratio ${r.toFixed(2)}`);',
    '}',
  ].join('\n');
  const stored = [
    'const over = el.scrollWidth - el.clientWidth;',
    'const row = { over: Math.round(over) };',
    'if (row.over > 1) console.log(`over by ${row.over}px`);',
  ].join('\n');
  writeFileSync(join(dir, 'bad.mjs'), bad);
  writeFileSync(join(dir, 'good.mjs'), good);
  writeFileSync(join(dir, 'stored.mjs'), stored);
  const badHits = scan(bad).findings.length;
  const goodHits = scan(good).findings.length;
  const storedHits = scan(stored).findings.length;
  const ok = badHits === 1 && goodHits === 0 && storedHits === 0;
  console.log(
    `  plant raw-vs-rounded: wanted 1 finding, got ${badHits} - ${badHits === 1 ? 'caught' : 'MISSED'}`,
  );
  console.log(
    `  plant rounded-once: wanted 0 findings, got ${goodHits} - ${goodHits === 0 ? 'caught' : 'MISSED'}`,
  );
  console.log(
    `  plant rounded-then-stored: wanted 0 findings, got ${storedHits} - ${storedHits === 0 ? 'caught' : 'MISSED'}`,
  );
  rmSync(dir, { recursive: true, force: true });
  console.log(ok ? '\nPLANT CAUGHT: every plant landed on its verdict' : '\nPLANT NOT CAUGHT');
  process.exit(ok ? 0 : 2);
}

const files = gateFiles();
// NOT RUN RATHER THAN A CLEAN SWEEP OF NOTHING. gateFiles() walks DIRS and returns what
// it found; if a directory moved or a rename stopped the pattern matching, an empty list
// would print a pass over zero files. A walk that can be empty has to say so.
if (!files.length) {
  console.error(`NOT RUN: no check-*.mjs under ${DIRS.join(', ')} - nothing was compared`);
  process.exit(2);
}
if (LIST) {
  console.log(
    `  population: ${files.length} check file(s) under ${DIRS.length} director(ies): ${DIRS.join(', ')}`,
  );
  for (const f of files) console.log(`    ${f}`);
}
const total = report(files);
process.exit(total ? 1 : 0);

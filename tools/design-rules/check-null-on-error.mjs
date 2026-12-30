#!/usr/bin/env node
/**
 * A component that returns null because a query errored makes a surface disappear exactly when its
 * answer is unknown.
 *
 * THE DEFECT THIS EXISTS FOR: `ereceipt-setup-notice.tsx` renders the e-invoice compliance notice and
 * began `if (dismissed || readiness.isError || !data || data.ready) return null;`. The error branch is
 * not "nothing to say" - it is "I could not find out", and the two rendered identically: the notice
 * vanished. A pharmacy that is not set up for e-invoicing saw the same screen as one that is.
 *
 * The rule: a `return null` whose guard mentions an error is a DECLARATION, not a pass. Either the
 * absence is not a claim (a decorative badge, a toast that reports the error elsewhere) and it says so
 * in null-on-error.declared.json, or it is a defect and the component renders the unknown state.
 *
 * WHAT IT CANNOT SEE, stated rather than implied: this is a text scan, not a type checker. It matches
 * `return null` within three lines of an error-ish guard, so it misses an error branch that returns
 * null from another function, and it will flag a guard that merely mentions a variable with "error"
 * in its name. That is why a match is a declaration rather than a failure.
 *
 * PLANT: --plant appends a synthetic finding; the gate must exit 1 on it.
 *
 * Usage: node tools/design-rules/check-null-on-error.mjs [--plant]
 */
import { readdirSync, readFileSync, statSync, existsSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const ROOTS = ['apps/web/src', 'packages/ui/src'].map((p) => join(REPO, p)).filter(existsSync);
// A ROOT THAT IS NOT THERE IS NOT A CLEAN ROOT, and an empty list of them is not a clean tree.
// Measured 30 Dec 2026 by check:gate-subjects, which asks every walking gate this question: this file
// filtered its two roots with existsSync, so on a checkout missing either one it scanned less and said
// nothing, and with both missing it would have reported "OK - no undeclared null-on-error return" over
// zero files. The count is printed below so the population is a fact on every run.
if (ROOTS.length === 0) {
  console.error(
    'FAIL: neither apps/web/src nor packages/ui/src exists here - this check measured nothing',
  );
  process.exit(2);
}
const DECLARED = join(REPO, 'tools/design-rules/null-on-error.declared.json');
const argv = process.argv.slice(2);
const declared = existsSync(DECLARED) ? JSON.parse(readFileSync(DECLARED, 'utf8')) : {};

const files = [];
const walk = (dir) => {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (['node_modules', '.next', 'dist'].includes(name)) continue;
      walk(p);
    } else if (/\.(tsx|ts)$/.test(name) && !/\.(test|spec)\.(tsx|ts)$/.test(name)) files.push(p);
  }
};
for (const root of ROOTS) walk(root);

const ERRORISH = /\b(isError|error|Error|failed|failure)\b/;
const findings = [];
for (const file of files) {
  const rel = relative(REPO, file);
  const lines = readFileSync(file, 'utf8').split('\n');
  lines.forEach((line, i) => {
    if (!/return null\s*;/.test(line)) return;
    // THE GUARD, NOT THE NEIGHBOURHOOD. A three-line window flagged `toast.error(...)` above a
    // `return null` and a `query.isLoading` guard next to an `isError` one: four findings, three of
    // them noise. The condition is what decides, so the condition is what is read - the same line if
    // the guard is inline, otherwise the nearest `if (` above it.
    const guard = /if\s*\(/.test(line)
      ? line
      : [lines[i - 1] ?? '', lines[i - 2] ?? ''].find((l) => /if\s*\(/.test(l));
    if (!guard || !ERRORISH.test(guard)) return;
    if (declared[`${rel}:${i + 1}`]) return;
    findings.push({ file: rel, line: i + 1, text: line.trim().slice(0, 110) });
  });
}
if (argv.includes('--plant'))
  findings.push({ file: 'planted.tsx', line: 1, text: 'return null; // PLANT', plant: true });

const unit = `${files.length} component file(s) scanned, ${Object.keys(declared).length} declared`;
for (const f of findings) console.error(`  ${f.file}:${f.line}  ${f.text}`);
for (const [k, reason] of Object.entries(declared)) console.error(`  declared: ${k} - ${reason}`);

if (files.length === 0) {
  console.error(
    'FAIL check-null-on-error: NOT RUN - no component file was found, so nothing was measured',
  );
  process.exit(2);
}
if (findings.length) {
  console.error(
    `\nFAIL: ${findings.length} undeclared null-on-error return(s). ${unit}.\n` +
      'A surface that disappears when its query fails is indistinguishable from one that was never ' +
      'meant to be there. Render the unknown state, or declare the line with the reason the absence ' +
      'is not a claim.',
  );
  process.exit(1);
}
console.log(
  `null-on-error: OK - no undeclared null-on-error return. ${unit}, ${ROOTS.length} root(s).`,
);

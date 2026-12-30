/**
 * Escape-hatch gate: no explicit `any` and no blind TypeScript suppression, in every
 * product source root this monorepo has.
 *
 * WHY IT EXISTS WHEN ESLINT ALREADY SAYS IT. eslint.config.mjs spreads
 * tseslint.configs.recommended, and in the pinned typescript-eslint that set carries
 * `@typescript-eslint/no-explicit-any` and `@typescript-eslint/ban-ts-comment` at error.
 * The rule is live. What is not live is the population: apps/web's `lint` script is
 * `eslint apps/web packages/ui/src packages/db packages/shared tools`, and apps/mobile
 * and apps/desktop have no lint script at all - so the rule that protects the product
 * has never looked at the two apps that ship to a phone and a desktop. A rule whose
 * scope is a command line in a package.json is a rule with a hole that no failure
 * reports. This walks the roots themselves, so a new app is covered the day it exists.
 *
 * The escape hatch is written, not implied: `// allow-any: <reason>` on the line, with
 * a reason after the colon. A bare `// allow-any` is refused, because "I meant to" is
 * the defect the rule exists for.
 *
 * Run: node apps/web/scripts/check-no-explicit-any.mjs
 *      node apps/web/scripts/check-no-explicit-any.mjs --self-test
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');

/** `: any`, `as any`, `<any>`, `any[]` - the four shapes an escape is written in. */
const ANY = /(?::\s*any\b|\bas\s+any\b|<any>|\bany\s*\[\s*\])/;
/** A suppression that silences the file rather than the line. */
const SUPPRESS = /@ts-(?:ignore|nocheck)\b/;
const HATCH = /allow-any:\s*\S/;

/** Comments are prose, and prose says "any" constantly. Blank them, keep the columns. */
function stripComments(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');
}

const isTest = (file) => /\.(test|spec)\.[tj]sx?$/.test(file) || /__tests__/.test(file);

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === '.next' || entry === 'dist' || entry === 'build')
      continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (/\.tsx?$/.test(entry) && !entry.endsWith('.d.ts') && !isTest(full)) out.push(full);
  }
  return out;
}

/** Every root the product's source lives in, discovered rather than listed. */
function roots() {
  const found = [];
  const apps = join(ROOT, 'apps');
  for (const app of existsSync(apps) ? readdirSync(apps) : []) {
    for (const dir of ['src', 'app']) {
      const full = join(apps, app, dir);
      if (existsSync(full)) found.push(full);
    }
  }
  const packages = join(ROOT, 'packages');
  for (const pkg of existsSync(packages) ? readdirSync(packages) : []) {
    const full = join(packages, pkg, 'src');
    if (existsSync(full)) found.push(full);
  }
  return found;
}

function scan(files) {
  const findings = [];
  for (const file of files) {
    // TWO VIEWS OF ONE LINE, AND THE DIFFERENCE IS THE POINT. `any` in a comment is prose
    // and must not be refused, so the matcher reads the comment-stripped line. A
    // suppression is ALWAYS a comment (`// @ts-ignore`), and so is the hatch that excuses
    // it - reading those off the stripped line meant neither could ever match, which is a
    // rule that cannot fire. Measured on this guard's first self-test run, 30 Dec 2026.
    const raw = readFileSync(file, 'utf8').split('\n');
    const lines = stripComments(readFileSync(file, 'utf8')).split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      if (HATCH.test(raw[i])) continue;
      const rel = relative(ROOT, file).split('\\').join('/');
      if (SUPPRESS.test(raw[i])) {
        findings.push(
          `${rel}:${i + 1}: @ts-ignore/@ts-nocheck silences the file - fix the type or use @ts-expect-error with the failing line named`,
        );
      } else if (ANY.test(lines[i])) {
        findings.push(
          `${rel}:${i + 1}: explicit \`any\` - use a concrete type, a generic, or \`unknown\``,
        );
      }
    }
  }
  return findings;
}

if (process.argv.includes('--self-test')) {
  // BOTH ARMS, IN MEMORY. A guard that has never refused anything is a script, not a guard.
  const arms = [
    ['const a: any = 1;', true],
    ['const b = x as any;', true],
    ['const c = <any>y;', true],
    ['const d: any[] = [];', true],
    ['// @ts-ignore', true],
    ['const e: unknown = 1;', false],
    ['const f: string = "any";', false],
    ['// any value works here', false],
    ['const g: any = 1; // allow-any: the DOM lib types this handler as EventListener', false],
  ];
  let bad = 0;
  for (const [line, shouldCatch] of arms) {
    const caught = scanText(line);
    if (caught !== shouldCatch) {
      console.error(
        `SELF-TEST FAILED: ${JSON.stringify(line)} should ${shouldCatch ? '' : 'not '}be refused`,
      );
      bad += 1;
    }
  }
  if (bad > 0) process.exit(1);
  console.log(`[check-no-explicit-any] self-test OK - ${arms.length} arms, both directions.`);
  process.exit(0);
}

function scanText(text) {
  const raw = text.split('\n');
  const stripped = stripComments(text).split('\n');
  for (let i = 0; i < raw.length; i += 1) {
    if (HATCH.test(raw[i])) continue;
    if (SUPPRESS.test(raw[i]) || ANY.test(stripped[i])) return true;
  }
  return false;
}

const dirs = roots();
if (dirs.length < 4) {
  console.error(
    `REFUSING: found ${dirs.length} product source root(s) - a walk over nothing passes over nothing`,
  );
  process.exit(2);
}
const files = dirs.flatMap((dir) => walk(dir));
if (files.length < 100) {
  console.error(
    `REFUSING: ${files.length} file(s) across ${dirs.length} root(s) is too few to be this product`,
  );
  process.exit(2);
}
const findings = scan(files);
if (findings.length > 0) {
  console.error(`[check-no-explicit-any] ${findings.length} finding(s):`);
  for (const f of findings) console.error(`  - ${f}`);
  process.exit(1);
}
console.log(
  `[check-no-explicit-any] OK - ${files.length} file(s) in ${dirs.length} root(s), no explicit any, no @ts-ignore/@ts-nocheck.`,
);

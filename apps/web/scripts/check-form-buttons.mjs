/**
 * Automated Form Button Type Guard (check:form-buttons).
 *
 * Ensures every `<button>` inside a `<form>` explicitly specifies `type="button"`,
 * `type="submit"`, or `type="reset"` so secondary action buttons never trigger
 * accidental form submissions in fast POS / dashboard workflows.
 *
 * Run via: `pnpm check:form-buttons` or `pnpm --filter @pharmaos/web check:form-buttons`.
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

function stripComments(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');
}

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.tsx'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const cleaned = stripComments(readFileSync(file, 'utf8'));

    // Find <form ...> ... </form> blocks
    const formBlockRe = /<form\b[\s\S]*?<\/form>/g;
    let formMatch;
    while ((formMatch = formBlockRe.exec(cleaned)) !== null) {
      const formStartOffset = formMatch.index;
      const formBody = formMatch[0];
      const buttonTagRe = /<button\b([^>]*)>/g;
      let btnMatch;
      while ((btnMatch = buttonTagRe.exec(formBody)) !== null) {
        const attrs = btnMatch[1];
        if (!/\btype\s*=/.test(attrs)) {
          const line = cleaned.slice(0, formStartOffset + btnMatch.index).split('\n').length;
          problems.push(
            `${r}:${line}: <button> inside <form> must specify type="button" | "submit" | "reset"`,
          );
        }
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`[check-form-buttons] Found ${problems.length} issue(s):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('[check-form-buttons] OK — all form buttons specify an explicit type.');

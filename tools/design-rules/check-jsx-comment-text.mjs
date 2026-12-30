#!/usr/bin/env node
/**
 * A COMMENT IN A JSX CHILDREN POSITION IS PAINTED TEXT, NOT A COMMENT.
 *
 * THE INSTANCE, 2026-12-20. `packages/ui/src/query-state.tsx` held four `//` lines between a
 * `{/* *\/}` comment and the retry `<Button>`. JSX reads children-position text literally, so every
 * failed list in the product printed "// THE FLOOR FOLLOWS THE FINGER, NOT // THE VIEWPORT'S NAME..."
 * as body copy above the retry control - in English, about CSS breakpoints, on the state that exists
 * to get a pharmacist unstuck. At 390 it was longer than the Arabic failure sentence, and on /reports
 * it pushed the retry's bottom edge to 875 against an 844 viewport with `document.scrollHeight` 844:
 * the recovery control was off the screen and there was nothing to scroll to.
 *
 * Two lanes found it on two screens and neither had looked for the class, which is why this is a gate
 * and not a fix. A `//` inside `{}` is a comment; the same two characters directly between tags are
 * text a user reads.
 *
 * WHAT IT DOES. Parses every `.tsx` and `.jsx` file in the tree with the TypeScript compiler and
 * reports each `JsxText` node that contains a line starting `//` or `/*`. A `JsxText` node is raw text
 * between tags: nothing that is a real comment ever becomes one, so this cannot flag a comment that
 * is written correctly.
 *
 * WHAT IT DELIBERATELY EXCLUDES, and names rather than hides: a line that is only `*`. Four such nodes
 * exist today and every one is the required-field asterisk inside a `<label>` (`ddi-confirm-modal.tsx`,
 * `tamper-recovery.tsx`), which is meant to be visible. An exclusion nobody can see is a filter that
 * grows in the dark.
 *
 * A GATE THAT FINDS N OF A KIND PRINTS ALL N, with the count on the first line. A sample with a count
 * is a report; a sample without one is a rumour, and the next lane fixes the reported one and re-runs
 * into a "moving" defect that never moved.
 *
 * `--self-test` proves the reader both ways in memory: a fixture with a `//` in children must be
 * found, a fixture with the same words inside `{/* *\/}` must not. A gate that has only ever said
 * "clean" cannot be told from one that is broken.
 *
 * Usage: node tools/design-rules/check-jsx-comment-text.mjs [--self-test] [--root <dir>]
 */
import { mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const value = (flag, fallback) => {
  const at = argv.indexOf(flag);
  return at === -1 ? fallback : argv[at + 1];
};
const ROOT = resolve(value('--root', join(HERE, '../..')));
const SKIP = new Set(['node_modules', '.git', '.next', 'dist', 'build', 'coverage', '.turbo']);

let ts;
try {
  ts = (await import('typescript')).default;
} catch {
  console.error(
    'NOT RUN  typescript is not installed where this script can see it - run pnpm install at the repo root',
  );
  process.exit(2);
}

/** Every finding in one file: the node's line, how many comment lines it holds, and its first words. */
function scanText(file, text) {
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const findings = [];
  const visit = (node) => {
    if (node.kind === ts.SyntaxKind.JsxText) {
      const raw = node.getText(sf);
      const commentLines = raw.split('\n').filter((line) => /^\s*(\/\/|\/\*)/.test(line));
      if (commentLines.length) {
        const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
        findings.push({
          file,
          line: line + 1,
          lines: commentLines.length,
          sample: raw.replace(/\s+/g, ' ').trim().slice(0, 96),
        });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return findings;
}

function scanTree(root) {
  const files = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      if (SKIP.has(name)) continue;
      const p = join(dir, name);
      const st = statSync(p);
      if (st.isDirectory()) walk(p);
      else if (/\.(tsx|jsx)$/.test(name)) files.push(p);
    }
  };
  walk(root);
  const findings = [];
  for (const file of files)
    findings.push(...scanText(relative(root, file), readFileSync(file, 'utf8')));
  return { files, findings };
}

if (argv.includes('--self-test')) {
  // TWO FIXTURES, THE SAME WORDS. Only the position differs, which is the whole defect.
  const dir = mkdtempSync(join(tmpdir(), 'jsx-comment-text-'));
  writeFileSync(
    join(dir, 'bad.tsx'),
    'export const A = () => (\n  <div>\n    // THE FLOOR FOLLOWS THE FINGER.\n    <button>retry</button>\n  </div>\n);\n',
  );
  writeFileSync(
    join(dir, 'good.tsx'),
    'export const B = () => (\n  <div>\n    {/* THE FLOOR FOLLOWS THE FINGER. */}\n    <button>retry</button>\n  </div>\n);\n',
  );
  const bad = scanText('bad.tsx', readFileSync(join(dir, 'bad.tsx'), 'utf8'));
  const good = scanText('good.tsx', readFileSync(join(dir, 'good.tsx'), 'utf8'));
  rmSync(dir, { recursive: true, force: true });
  const caught = bad.length === 1 && bad[0].lines === 1;
  const cleared = good.length === 0;
  console.log(
    `  painted comment: wanted 1 finding, got ${bad.length} - ${caught ? 'caught' : 'MISSED'}`,
  );
  console.log(
    `  jsx comment:     wanted 0 findings, got ${good.length} - ${cleared ? 'cleared' : 'FLAGGED A CORRECT COMMENT'}`,
  );
  console.log(
    caught && cleared
      ? '\nSELF-TEST OK: the reader tells a painted comment from a jsx one'
      : '\nSELF-TEST FAILED',
  );
  process.exit(caught && cleared ? 0 : 2);
}

const { files, findings } = scanTree(ROOT);
console.log(`jsx-comment-text: ${findings.length} finding(s) in ${files.length} file(s)`);
for (const f of findings) {
  console.log(`  ${f.file}:${f.line}  ${f.lines} painted line(s)  ${f.sample}`);
}
if (findings.length) {
  console.error(
    `\nFAIL: ${findings.length} comment(s) sit in a JSX children position, so the browser paints them as body text. ` +
      'Wrap each in {/* */}, or move it into the function body above the return.',
  );
  process.exit(1);
}
console.log('jsx-comment-text OK: no comment is painted as text');
process.exit(0);

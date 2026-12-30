#!/usr/bin/env node
// An enum value must not reach the DOM raw.
//
// WHY THIS EXISTS. Three screens independently rendered a database value into the Arabic UI - an
// invoice badge reading `completed`, a payments table headed `cash`/`card`, a tender line reading
// `cash: 90.00`. Each was fixed on its own page by whoever noticed. The mapping now lives in
// apps/web/src/lib/enums.ts; this check is what makes the next page use it, because a rule nobody
// can fail is a comment.
//
// A RATCHET, NOT A WALL. Thirty-one sites on other screens already render an enum raw. A check that
// starts red teaches everyone to ignore it, so those sites are named in a baseline file, any NEW site
// fails, and the baseline may only shrink - the same shape as the lint ratchet.
//
// WHAT IT FLAGS: a JSX expression that renders a field whose name is an enum column straight from a
// row or a detail object, i.e. `{row.payment_method}`. A call through enumLabel() is a different
// shape, so the mapped form passes without being named here - one right way, and it looks different
// from the wrong way.
//
// USAGE
//   node tools/design-rules/check-enum-in-dom.mjs apps/web/src
//   node tools/design-rules/check-enum-in-dom.mjs apps/web/src --write-baseline
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

// A PATH IS RESOLVED FROM THIS FILE, NOT FROM WHERE IT WAS CALLED. The runner runs its gates from
// apps/web, and this check defaulted to a cwd-relative 'apps/web/src' - so inside the runner it walked
// apps/web/apps/web/src, threw ENOENT, and exited non-zero. Wired into the runner it was red from the
// first run, and the gate that reads the rendered enum was the one place the mistake was invisible until
// the runner ran it. Resolved from the script, the same command answers the same question from any cwd.
const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, '../..');

const args = process.argv.slice(2);
const flag = (name) => args.includes(`--${name}`);
const valueOf = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i === -1 ? fallback : args[i + 1];
};
const ROOT = resolve(
  REPO,
  args.find((a) => !a.startsWith('--') && !/^\d+$/.test(a)) ?? 'apps/web/src',
);
const BASELINE = resolve(REPO, valueOf('baseline', 'tools/design-rules/enum-in-dom-baseline.txt'));
// A GUARD THAT WALKS A MISSING DIRECTORY FINDS NOTHING AND REPORTS IT AS CLEAN. That is the defect this
// repository keeps finding in its instruments, so it is refused here by name rather than left to ENOENT.
if (!existsSync(ROOT)) {
  console.error(
    `check-enum-in-dom: FAIL - the walk root ${ROOT} does not exist, so this run measured no screen at all`,
  );
  process.exit(2);
}

const FIELDS = [
  'status',
  'method',
  'payment_method',
  'refund_method',
  'entry_type',
  'account_status',
  'effect',
];
const PATTERN = new RegExp(
  `(?<![=\\w$])\\{\\s*[A-Za-z_$][\\w$]*\\.(${FIELDS.join('|')})\\s*\\}`,
  'g',
);

const files = [];
const walk = (dir) => {
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) walk(path);
    else if (/\.tsx$/.test(path) && !/\.test\.tsx$/.test(path)) files.push(path);
  }
};
walk(ROOT);
// AN EMPTY WALK IS NOT A CLEAN TREE. The root check above catches a missing directory; this catches a
// directory that exists and holds no screen file, which reads as "0 findings" and is the same lie one step
// along. check:gate-subjects names exactly this shape - "walks a directory and never fails when it is empty"
// - and it named this script the first time the register ran it.
if (files.length === 0) {
  console.error(
    `check-enum-in-dom: FAIL - ${ROOT} holds no screen file, so this run measured nothing and cannot pass`,
  );
  process.exit(2);
}

const findings = [];
for (const file of files) {
  const source = readFileSync(file, 'utf8');
  for (const match of source.matchAll(PATTERN)) {
    const line = source.slice(0, match.index).split('\n').length;
    findings.push({ file, line, expr: match[0].replace(/\s+/g, '') });
  }
}

const key = (f) => `${f.file}:${f.expr}`;
const known = existsSync(BASELINE)
  ? new Set(
      readFileSync(BASELINE, 'utf8')
        .split('\n')
        .map((l) => l.trim())
        .filter(Boolean),
    )
  : new Set();
const fresh = findings.filter((f) => !known.has(key(f)));

if (flag('write-baseline')) {
  const lines = [...new Set(findings.map(key))].sort();
  writeFileSync(BASELINE, `${lines.join('\n')}\n`);
  console.log(`check-enum-in-dom: wrote ${lines.length} baseline site(s) to ${BASELINE}`);
  process.exit(0);
}

if (fresh.length > 0) {
  console.error('check-enum-in-dom: an enum value reaches the DOM without a word:');
  for (const f of fresh) console.error(`  ${f.file}:${f.line}  ${f.expr}`);
  console.error(
    `\n${fresh.length} new site(s); ${findings.length - fresh.length} already baselined.`,
  );
  console.error("Map it through enumLabel() from '@/lib/enums'.");
  process.exit(1);
}

console.log(
  `check-enum-in-dom: ${files.length} screen file(s), ${findings.length} baselined site(s), no new raw enum`,
);

#!/usr/bin/env node
/**
 * THE REGISTER'S HEADER, GENERATED FROM THE REGISTER AND FROM A MEASURED RUN.
 *
 * The header at the top of scripts/gate.mjs is the first thing a reader trusts about the register, and it was
 * written by hand. On 2026-12-20 it was wrong by three in three directions at once: it said 100 gates where the
 * array held 97, 16 wired where a workflow named 17, and 6 red where 9 of them were red on the tree - and it
 * described check:states as having left the red list on the day it went back onto it. A header that has to be
 * re-derived by running the register is not a header; it is a claim with a date.
 *
 * So the numbers are generated:
 *
 *   - the gate count and the wired count come from the array in gate.mjs and from .github/workflows/*.yml;
 *   - the red set comes from tools/design-rules/register-measurement.json, which only `--measure` writes, and
 *     which carries the commit it was measured on;
 *   - `--check` compares the file against what would be generated and exits 1 when they differ, so the header
 *     cannot drift from the register without a red gate. check-gate-manifest calls it.
 *
 * Usage:
 *   node scripts/register-header.mjs --measure     run every wired gate, write the measurement file
 *   node scripts/register-header.mjs --write       regenerate the header block in gate.mjs
 *   node scripts/register-header.mjs --check       exit 1 if the header disagrees with the register
 */
import { spawnSync, execSync } from 'node:child_process';
import { readFileSync, writeFileSync, existsSync, readdirSync, rmSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = resolve(HERE, '..');
const ROOT = resolve(WEB, '../..');
const RUNNER = join(WEB, 'scripts/gate.mjs');
const WORKFLOWS = join(ROOT, '.github/workflows');
const MEASUREMENT = join(ROOT, 'tools/design-rules/register-measurement.json');
const BEGIN = ' * register-header:begin';
const END = ' * register-header:end';

const pkg = JSON.parse(readFileSync(join(WEB, 'package.json'), 'utf8'));
const scripts = pkg.scripts ?? {};

/** The gates the runner knows about, read from the array rather than from a second list. */
export function runnerGates(source = readFileSync(RUNNER, 'utf8')) {
  const match = /const GATES = \[([\s\S]*?)\n\];/.exec(source);
  if (!match) throw new Error('gate.mjs has no GATES array - nothing to describe');
  return [...new Set([...match[1].matchAll(/'(check:[a-z0-9-]+)'/g)].map((m) => m[1]))];
}

/**
 * The gates a machine actually invokes. Read from the workflow files, not from memory: every `check:*` a
 * workflow names, plus lint, typecheck and test when a workflow runs them under any of their usual spellings.
 *
 * COMMENTS ARE NOT WIRING. Until 28 Dec 2026 this matched the raw file, so a gate named in prose counted as a
 * gate a step runs: a comment added in e2a3e0bc - "the quarter that paid every time was quarter d - the only
 * job that carries check:app-serves" - moved the header from 73 to 74 without a single step changing, and
 * check:app-serves entered the header's wired list because a sentence mentioned it. That is the third
 * instrument in one day to measure the words it was written in rather than the thing it was pointed at (the
 * gates page recomputing from substrings, a grep matching check:bidi-isolation, and this). Text is easy to
 * match and the tree gives no signal when a text match is wrong, so the counter strips comments first.
 */
export function withoutComments(text) {
  return text
    .split('\n')
    .map((line) => {
      const at = /(^|\s)#/.exec(line);
      return at ? line.slice(0, at.index) : line;
    })
    .join('\n');
}

export function wiredGates(dir = WORKFLOWS) {
  const wired = new Set();
  if (!existsSync(dir)) return wired;
  for (const file of readdirSync(dir).filter((f) => f.endsWith('.yml') || f.endsWith('.yaml'))) {
    const text = withoutComments(readFileSync(join(dir, file), 'utf8'));
    for (const m of text.matchAll(/\b(check:[a-z0-9-]+)\b/g)) {
      if (m[1] !== 'check:all') wired.add(m[1]);
    }
    for (const [name, pattern] of [
      ['lint', /\b(?:npm|pnpm)(?: run)?\s+lint\b/],
      ['typecheck', /\b(?:npm|pnpm)(?: run)?\s+typecheck\b/],
      ['test', /\b(?:npm|pnpm)(?: run)?\s+test\b/],
    ]) {
      if (pattern.test(text)) wired.add(name);
    }
  }
  return wired;
}

function measure(argv = []) {
  // A GATE A RUN DELIBERATELY LEFT OUT IS RECORDED AS SKIPPED, NOT OMITTED. The full suite outlives a single
  // command window on a slow box, and a measurement that never finishes produces no header at all; naming the
  // two gates it left out keeps the header's numbers measured while saying exactly what they exclude.
  const skipAt = argv.indexOf('--skip');
  const skipped =
    skipAt === -1
      ? new Set()
      : new Set(
          (argv[skipAt + 1] ?? '')
            .split(',')
            .map((g) => g.trim())
            .filter(Boolean),
        );
  const sha = execSync('git rev-parse --short HEAD', { cwd: WEB, encoding: 'utf8' }).trim();
  const wired = [...wiredGates()].sort();
  // A MEASUREMENT THAT CANNOT FINISH IS NOT A MEASUREMENT. This runs the full test suite, so on a slow box it
  // outlives one command window; each gate's result is written as it lands, keyed to the commit it ran on, and
  // a later `--measure` on the same commit resumes instead of starting over. A partial file is never read by
  // `--write`: only a complete run writes register-measurement.json.
  const PARTIAL = `${MEASUREMENT}.partial.json`;
  let results = {};
  if (existsSync(PARTIAL)) {
    const prev = JSON.parse(readFileSync(PARTIAL, 'utf8'));
    if (prev.measured_at_commit === sha) {
      results = prev.results ?? {};
      console.log(
        `register measurement: resuming on ${sha}, ${Object.keys(results).length} of ${wired.length} already measured`,
      );
    }
  }
  const save = () =>
    writeFileSync(
      PARTIAL,
      JSON.stringify({ measured_at_commit: sha, results }, null, 2) + '\n',
      'utf8',
    );
  for (const gate of wired) {
    if (results[gate]) continue;
    if (skipped.has(gate)) {
      results[gate] = {
        status: 'skipped',
        reason: 'left out by --skip; the suite outlives one command window on this box',
      };
      save();
      continue;
    }
    if (!scripts[gate] && !['lint', 'typecheck', 'test'].includes(gate)) {
      results[gate] = { status: 'not-a-script' };
      continue;
    }
    const run = spawnSync('npm', ['run', '-s', gate], {
      cwd: WEB,
      encoding: 'utf8',
      timeout: 15 * 60 * 1000,
    });
    // 78 is the abstain code the browser gates use when there is no bundle: not red, not green, and the
    // header has to be able to say so rather than counting it either way.
    results[gate] = {
      status: run.status === 0 ? 'green' : run.status === 78 ? 'abstained' : 'red',
      code: run.status,
    };
    save();
  }
  const body = {
    measured_at_commit: sha,
    measured_at_utc: new Date().toISOString(),
    generated_by: 'node scripts/register-header.mjs --measure',
    results,
  };
  writeFileSync(MEASUREMENT, JSON.stringify(body, null, 2) + '\n', 'utf8');
  rmSync(PARTIAL, { force: true });
  const red = Object.entries(results)
    .filter(([, r]) => r.status === 'red')
    .map(([g]) => g);
  console.log(
    `register measurement: ${wired.length} wired gate(s) on ${sha}, ${red.length} red${red.length ? ` (${red.join(', ')})` : ''}`,
  );
}

function headerLines() {
  const gates = runnerGates();
  const wired = wiredGates();
  const inRunner = new Set(gates);
  const wiredInRunner = [...wired].filter((g) => inRunner.has(g)).sort();
  const lines = [];
  const measurement = existsSync(MEASUREMENT)
    ? JSON.parse(readFileSync(MEASUREMENT, 'utf8'))
    : null;
  const wiredNotInArray = [...wired].filter((g) => !inRunner.has(g)).sort();
  lines.push(
    `${gates.length} gates in this array, ${wiredInRunner.length} of them named by a workflow step, ` +
      `${gates.length - wiredInRunner.length} named by no workflow at all` +
      (wiredNotInArray.length
        ? `; and ${wiredNotInArray.length} more a workflow runs that this array does not describe (${wiredNotInArray.join(', ')}).`
        : '.'),
  );
  lines.push('');
  lines.push(`  - wired from this array: ${wiredInRunner.join(', ') || '(none)'}.`);
  if (!measurement) {
    lines.push(
      '  - NOT MEASURED: no register-measurement.json. Run `node scripts/register-header.mjs --measure` on the tree you want described.',
    );
    return lines;
  }
  const red = Object.entries(measurement.results)
    .filter(([, r]) => r.status === 'red')
    .map(([g]) => g)
    .sort();
  const green = Object.entries(measurement.results)
    .filter(([, r]) => r.status === 'green')
    .map(([g]) => g)
    .sort();
  const abstained = Object.entries(measurement.results)
    .filter(([, r]) => r.status === 'abstained')
    .map(([g]) => g)
    .sort();
  const unmeasured = Object.entries(measurement.results)
    .filter(([, r]) => r.status === 'not-a-script')
    .map(([g]) => g)
    .sort();
  lines.push(
    `  - measured on ${measurement.measured_at_commit}: ${red.length} of ${Object.keys(measurement.results).length} wired gates RED${red.length ? ` - ${red.join(', ')}` : ''}.`,
  );
  if (green.length) lines.push(`  - green: ${green.join(', ')}.`);
  const skipped = Object.entries(measurement.results)
    .filter(([, r]) => r.status === 'skipped')
    .map(([g]) => g)
    .sort();
  const absent = [...wired].filter((g) => !(g in measurement.results)).sort();
  if (abstained.length)
    lines.push(
      `  - abstained (exit 78, its designed answer when there is no bundle): ${abstained.join(', ')}.`,
    );
  if (skipped.length)
    lines.push(
      `  - NOT MEASURED, left out by --skip and counted as neither red nor green: ${skipped.join(', ')}.`,
    );
  if (absent.length) lines.push(`  - NOT IN THIS MEASUREMENT AT ALL: ${absent.join(', ')}.`);
  if (unmeasured.length) lines.push(`  - not measurable here: ${unmeasured.join(', ')}.`);
  return lines;
}

function render(source, lines) {
  const begin = source.indexOf(BEGIN);
  const end = source.indexOf(END);
  if (begin === -1 || end === -1) throw new Error('gate.mjs has no register-header markers');
  const body = lines.map((l) => (l ? ` * ${l}` : ' *')).join('\n');
  return source.slice(0, begin) + `${BEGIN}\n${body}\n${END}` + source.slice(end + END.length);
}

const mode = process.argv[2];
if (mode === '--self-test') {
  // THE ARM THAT PROVES THE COUNTER IGNORES PROSE. Two workflow files in a temporary directory: one that
  // runs a gate, one that only mentions a gate in a comment. The comment's gate must not be wired, AND the
  // raw text must still contain it - otherwise this arm would pass on a file that never named it and would
  // prove nothing about comments.
  const dir = mkdtempSync(join(tmpdir(), 'regheader-'));
  writeFileSync(
    join(dir, 'a.yml'),
    'jobs:\n  t:\n    steps:\n      - run: pnpm check:alpha\n',
    'utf8',
  );
  writeFileSync(
    join(dir, 'b.yml'),
    'jobs:\n  t:\n    steps:\n      # this comment mentions check:beta and runs nothing\n      - run: echo hi\n',
    'utf8',
  );
  const wired = wiredGates(dir);
  const rawMentionsBeta = /\bcheck:beta\b/.test(readFileSync(join(dir, 'b.yml'), 'utf8'));
  rmSync(dir, { recursive: true, force: true });
  const ok = wired.has('check:alpha') && !wired.has('check:beta') && rawMentionsBeta;
  console.log(
    ok
      ? 'register-header self-test PASS  a comment naming check:beta is not wiring, a run step naming check:alpha is'
      : `register-header self-test FAIL  wired=${[...wired].join(',')} rawMentionsBeta=${rawMentionsBeta}`,
  );
  process.exit(ok ? 0 : 1);
} else if (mode === '--measure') {
  measure(process.argv.slice(2));
} else if (mode === '--check') {
  const source = readFileSync(RUNNER, 'utf8');
  const expected = render(source, headerLines());
  if (expected !== source) {
    console.error(
      'register header: the header in scripts/gate.mjs does not match the register and the last measurement.\n' +
        '  Run `node scripts/register-header.mjs --write` and commit it, or re-measure with --measure if the tree moved.',
    );
    process.exit(1);
  }
  console.log('register header: matches the array and the measurement');
} else {
  const source = readFileSync(RUNNER, 'utf8');
  writeFileSync(RUNNER, render(source, headerLines()), 'utf8');
  console.log('register header: rewritten from the array and the measurement');
}

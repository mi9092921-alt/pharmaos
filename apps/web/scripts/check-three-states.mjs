#!/usr/bin/env node
// A DATA SURFACE HAS THREE STATES, NOT TWO: loading, FAILED, and empty.
//
// Two defects on 2026-12-19 are the same defect. The home screen rendered a failed read as its normal
// healthy state, and the reports branch lookup renders a 500 as «لا يوجد فرع، أنشئ واحداً» - it tells a
// pharmacy it has no branches and offers to create one, over a database that did not answer. That is how a
// duplicate branch gets created. A failed read is a fact about the REQUEST; "there is nothing" is a claim
// about the DATA, and a surface that says the second when the first happened is lying about the network.
//
// WHAT THIS ASSERTS, and it is deliberately static: a file that fetches and shows an empty state must also
// have a failed state, and the two must not be the same expression. A surface with no failed state fails
// here. Where the copy is a t() key, the keys are compared; where it is a literal, the literals are.
//
// WHAT IT CANNOT SEE, named so nobody reads more into a green than it earned: a failed state that exists in
// the component but is never reached (an `isError` branch behind a condition that is always false), a
// surface that fetches in a hook and renders in a child this file does not connect, and a surface that
// catches the error itself and shows the empty copy with different words. It is a static sweep: it can say
// the branch is written, not that it renders.
//
// THE RATCHET IS A LIST OF IDENTITIES, NOT A TOTAL. Until 2026-12-20 it recorded `max: 98` and the gate
// compared a count, which could say "99 > 98" and could not say which query arrived - so one newcomer and
// one fix cancelled and the number stayed put. The file now carries `identities` (`<file>: <query>`, one per
// binding, duplicates kept) and the comparison is per identity: a newcomer is named in the failure, and a
// query that gains its failure branch must have its row deleted in the same commit, so a fix can never be
// absorbed by a regression. The total is printed, but it is derived from the list and is not the contract.
//
// AN ALLOWANCE IS NOT A FIX. Some bindings have nothing useful to say to a pharmacist when they fail - a
// nudge that cannot compute its own action, a notice that can only claim a mismatch it could read. Those are
// listed in `allowances` with a reason in the pharmacist's terms, they are excluded from the population
// before the comparison, and they are printed on every run so the exclusion is visible rather than implied.
// An allowance whose binding stops appearing is a failure: it must be deleted, not left to sit.
//
// Usage: node scripts/check-three-states.mjs [--ratchet <file>] [--root <dir>] [--dict <file>]
//                                            [--update] [--worklist <file>] [--self-test]
import {
  readFileSync,
  readdirSync,
  statSync,
  writeFileSync,
  mkdtempSync,
  mkdirSync,
} from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import { tmpdir } from 'node:os';

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = join(HERE, '..');
const argv = process.argv.slice(2);
const at = (flag, fallback) => {
  const i = argv.indexOf(flag);
  return i === -1 ? fallback : argv[i + 1];
};
const has = (flag) => argv.includes(flag);

const ROOT = at('--root', join(APP, 'src'));
const DICT_FILE = at('--dict', join(APP, 'src', 'lib', 'i18n.ts'));
const RATCHET = at('--ratchet', join(APP, 'harness', 'three-states.ratchet.json'));
const UPDATE = has('--update');
const WORKLIST = at('--worklist', '');

// A GATE NOBODY HAS SEEN FAIL IS A GATE NOBODY SHOULD TRUST, so the arms are exercised on fixtures before the
// real tree is read: a binding with no failure branch must be caught and named, the same binding allowed must
// clear, a row the tree no longer justifies must be caught as stale, an allowance must need a reason, a
// useQueries binding that reads its failure off the entries must NOT be reported, and two states sharing a
// sentence must be caught. Each case is a real run of this file against a fixture tree, not a unit test of a
// helper: what is proved is the exit code a person sees.
if (has('--self-test')) {
  const base = mkdtempSync(join(tmpdir(), 'three-states-'));
  const write = (path, text) => {
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, text);
  };
  const dict = `export const ar = {\n  'k.empty': 'لا يوجد شيء',\n  'k.same': 'لا يوجد شيء',\n  'k.err': 'تعذر التحميل',\n};\n`;
  const clean = join(base, 'clean');
  write(join(clean, 'src/lib/i18n.ts'), dict);
  // A binding with no failure branch of its own: the empty copy is all this surface can say.
  write(
    join(clean, 'src/e.tsx'),
    "const q3 = useQuery({ queryKey: ['x'] });\nreturn isEmpty ? <p>{t('k.empty')}</p> : <p>ok</p>;\n// errorText is mentioned nowhere, so the file-level test does not cover q3.\n",
  );
  // A binding that does have one.
  write(
    join(clean, 'src/b.tsx'),
    "const q2 = useQuery({ queryKey: ['y'] });\nif (q2.isError) return <p role=\"alert\">{t('k.err')}</p>;\n",
  );
  // A useQueries binding whose failure is read off the entries, not off the binding.
  write(
    join(clean, 'src/d.tsx'),
    "const results = useQueries({ queries: [] });\nif (!results.some((r) => r.status === 'error')) return null;\nreturn <p>{t('k.empty')}</p>;\n",
  );
  const dirty = join(base, 'dirty');
  write(join(dirty, 'src/lib/i18n.ts'), dict);
  write(
    join(dirty, 'src/c.tsx'),
    "const cq = useQuery({ queryKey: ['c'] });\nif (cq.isError) return null;\nreturn <QueryState isEmpty emptyText={t('k.empty')} errorText={t('k.same')} onRetry={go} />;\n",
  );
  const ratchetFor = (name, body) => {
    const file = join(base, name);
    writeFileSync(file, JSON.stringify(body));
    return file;
  };
  const run = (root, ratchet) => {
    try {
      const out = execFileSync(
        process.execPath,
        [
          fileURLToPath(import.meta.url),
          '--root',
          join(root, 'src'),
          '--dict',
          join(root, 'src/lib/i18n.ts'),
          '--ratchet',
          ratchet,
        ],
        { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
      );
      if (out.trim() === '') {
        // NOT RUN: the child exited 0 and printed nothing. A self-test that treats an
        // empty report as a clean one is the defect this file exists to catch, applied
        // to itself - so it abstains instead of passing.
        return { code: 2, out: 'NOT RUN: the child produced no output, so no case was measured' };
      }
      return { code: 0, out };
    } catch (error) {
      return { code: error.status ?? 1, out: `${error.stdout ?? ''}${error.stderr ?? ''}` };
    }
  };
  const cases = [];
  const expect = (label, got, want) => {
    const ok =
      got.code === want.code &&
      (want.names ?? []).every((n) => got.out.includes(n)) &&
      (want.silent ?? []).every((n) => !got.out.includes(n));
    cases.push({ label, ok, code: got.code, out: got.out });
  };
  const empty = ratchetFor('r-empty.json', {
    measured_at_commit: 'fixture',
    identities: [],
    allowances: [],
  });
  const allowsQ3 = ratchetFor('r-q3.json', {
    measured_at_commit: 'fixture',
    identities: ['src/e.tsx: q3'],
    allowances: [],
  });
  const allowsTooMuch = ratchetFor('r-extra.json', {
    measured_at_commit: 'fixture',
    identities: ['src/e.tsx: q3', 'src/b.tsx: q2'],
    allowances: [],
  });
  const noReason = ratchetFor('r-noreason.json', {
    measured_at_commit: 'fixture',
    identities: [],
    allowances: [{ identity: 'src/e.tsx: q3', reason: 'chrome' }],
  });
  const withReason = ratchetFor('r-reason.json', {
    measured_at_commit: 'fixture',
    identities: [],
    allowances: [
      {
        identity: 'src/e.tsx: q3',
        reason:
          'A nudge that cannot compute its own action has nothing to say to the person in front of it.',
      },
    ],
  });
  expect('a binding with no failure branch is caught and named', run(clean, empty), {
    code: 1,
    names: ['src/e.tsx: q3'],
    silent: ['src/b.tsx', 'src/d.tsx'],
  });
  expect('the same binding, allowed, clears', run(clean, allowsQ3), {
    code: 0,
    silent: ['src/d.tsx'],
  });
  expect('a row the tree no longer justifies is stale', run(clean, allowsTooMuch), {
    code: 1,
    names: ['src/b.tsx: q2'],
  });
  expect('an allowance needs a reason in words', run(clean, noReason), {
    code: 1,
    names: ['no reason in a pharmacist'],
  });
  expect('an allowance with a reason is excluded and printed', run(clean, withReason), {
    code: 0,
    names: ['nothing useful to say'],
  });
  expect('two states sharing a sentence are caught', run(dirty, empty), {
    code: 1,
    names: ['which is the empty copy'],
  });
  const failed = cases.filter((c) => !c.ok);
  for (const c of cases) console.log(`  ${c.ok ? 'ok  ' : 'FAIL'}  ${c.label} (exit ${c.code})`);
  if (failed.length) {
    console.error(
      `\nthree-states: SELF-TEST FAILED - ${failed.length} of ${cases.length} arm(s) did not behave as its name says.`,
    );
    for (const c of failed) console.error(`\n--- ${c.label}\n${c.out}`);
    process.exit(2);
  }
  console.log(`three-states: self-test passed - ${cases.length} arms, both directions.`);
  process.exit(0);
}

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });

const FETCHES = /useQuery\(|useInfiniteQuery\(|apiFetch/;
const ERROR_BRANCH = /\bisError\b|\berrorText\b|\bonError\b|\berror\s*&&|\bcatch\s*\(|\.isError\b/;
// THE EMPTY STATE IS A RENDERED SENTENCE, not any `.length ?` in the file. The first version of this
// sweep counted every ternary on a length and flagged the API client and an icon rail - an instrument
// reading a property the product does not use, which is the class this programme has spent the night
// finding. What a reader sees is a copy string, so that is what is looked for.
// AND NOT `\bnone\b`, which matched `fill="none"` and `outline-none` and flagged three components that
// have no data surface at all. The second version of this sweep produced three false findings from one
// regex, which is the same defect it exists to catch, one level up.
const EMPTY_BRANCH = /\bisEmpty\b|\bemptyText\b|\bempty[A-Z]\w*|\bnothing_missing\b|لا يوجد/;
const PAIRS = /emptyText=\{([^}]+)\}[\s\S]{0,400}?errorText=\{([^}]+)\}/g;

/**
 * The sentence, not the key. Two different keys can carry the same words - «لا يوجد فرع» as the empty copy
 * and as the error copy is the reports defect exactly - so the comparison is made on the Arabic string the
 * dictionary resolves the key to, not on the key name.
 */
function dictionary(file) {
  const source = readFileSync(file, 'utf8');
  const arabic = new Map();
  for (const m of source.matchAll(/'([a-zA-Z0-9_.]+)':\s*'([^']*)'/g)) {
    if (!arabic.has(m[1])) arabic.set(m[1], m[2]);
  }
  return (expression) => {
    const key = /t\(\s*'([^']+)'/.exec(expression)?.[1];
    if (key) return (arabic.get(key) ?? key).replace(/\s+/g, ' ').trim();
    const literal = /^['"]([^'"]+)['"]$/.exec(expression.trim())?.[1];
    return (literal ?? expression).replace(/\s+/g, ' ').trim();
  };
}

function scan(root, dictFile) {
  const resolveCopy = dictionary(dictFile);
  const problems = [];
  const noFailed = [];
  const unhandled = [];
  const noEmpty = [];
  let fetching = 0;

  // SURFACES RENDER, so the population is .tsx that is not a test. A hook in a .ts file fetches, but the
  // failed and empty copies are written where they are shown; the API client is not a surface at all.
  const scanned = walk(root).filter((p) => p.endsWith('.tsx') && !p.includes('.test.'));
  if (scanned.length === 0) {
    return {
      refused: `the walk found no .tsx page under ${root} - a glob that stopped matching is not a clean tree`,
    };
  }
  for (const file of scanned) {
    const text = readFileSync(file, 'utf8');
    if (!FETCHES.test(text)) continue;
    fetching += 1;
    const rel = relative(join(root, '..'), file);
    const hasError = ERROR_BRANCH.test(text);
    const hasEmpty = EMPTY_BRANCH.test(text);

    // 1. An empty state with no failed state is the defect: the surface can only say "nothing here".
    if (hasEmpty && !hasError) noFailed.push(rel);
    // 2. Neither branch: reported separately, because a badge or a count legitimately shows nothing.
    if (!hasEmpty && !hasError) noEmpty.push(rel);

    // 3. PER QUERY: every query the file binds must have its own failure branch. A file-level `isError`
    // somewhere does not cover the query whose failure falls through to the empty copy - that is the reports
    // branch lookup exactly: `return <p>{t('inventory.no_branch')}</p>` when the list is empty, with the
    // branch query's failure indistinguishable from an empty list.
    for (const q of text.matchAll(/const\s+(\w+)\s*=\s*use(Query|Queries|InfiniteQuery)\s*\(/g)) {
      const name = q[1];
      const kind = q[2];
      let handled = new RegExp(`\\b${name}\\.(isError|error)\\b`).test(text);
      // A useQueries BINDING IS AN ARRAY, so its failure is read off the entries and not off the binding:
      // `results.some((r) => r.status === 'error')` is a failure branch, and the shape-blind matcher above
      // counted it as missing. Found on counter-badge.tsx, which has carried the branch since it was written.
      if (!handled && kind === 'Queries') {
        handled = new RegExp(
          `\\b${name}\\.(?:some|filter|find)\\([\\s\\S]{0,160}?(?:status\\s*===\\s*['"]error['"]|\\.isError\\b)`,
        ).test(text);
      }
      if (!handled) unhandled.push({ identity: `${rel}: ${name}`, file: rel, query: name });
    }

    // 4. The two states must not share their primary sentence.
    for (const m of text.matchAll(PAIRS)) {
      const empty = resolveCopy(m[1]);
      const error = resolveCopy(m[2]);
      if (empty && empty === error) {
        problems.push(`${rel}: the failed state says «${error}», which is the empty copy`);
      }
    }
  }
  return { fetching, problems, noFailed, noEmpty, unhandled, files: scanned.length };
}

const count = (items) => {
  const m = new Map();
  for (const item of items) m.set(item, (m.get(item) ?? 0) + 1);
  return m;
};

const result = scan(ROOT, DICT_FILE);
if (result.refused) {
  console.log(`FAIL: ${result.refused}`);
  process.exit(1);
}

let ratchet;
try {
  ratchet = JSON.parse(readFileSync(RATCHET, 'utf8'));
} catch (error) {
  console.error(
    `\nthree-states: no ratchet at ${RATCHET} (${error.message}). A count with nothing to compare it against is a number, not a gate.`,
  );
  process.exit(2);
}
if (!ratchet.measured_at_commit) {
  console.error(
    '\nthree-states: the ratchet names no measured_at_commit, so the baseline cannot be re-measured.',
  );
  process.exit(2);
}
if (!Array.isArray(ratchet.identities)) {
  console.error(
    '\nthree-states: the ratchet carries no `identities` list. It records a count, which cannot name a newcomer and cannot subtract a fix; re-measure with --update.',
  );
  process.exit(2);
}
const allowances = ratchet.allowances ?? [];
for (const a of allowances) {
  if (!a.identity || !a.reason || a.reason.trim().length < 20) {
    console.error(
      `\nthree-states: an allowance has no reason in a pharmacist's words: ${JSON.stringify(a)}. An allowance without a reason is a fix that was quietly dropped.`,
    );
    process.exit(1);
  }
}

// The population the ratchet governs: what the sweep found, minus the bindings already ruled out.
const allowed = new Set(allowances.map((a) => a.identity));
const governed = result.unhandled.filter((u) => !allowed.has(u.identity));
const governedCount = count(governed.map((u) => u.identity));
const ratchetCount = count(ratchet.identities);

if (UPDATE) {
  const dirty = (() => {
    try {
      return execFileSync('git', ['status', '--porcelain'], {
        cwd: join(APP, '..', '..'),
        encoding: 'utf8',
      }).trim();
    } catch {
      return '';
    }
  })();
  const head = (() => {
    try {
      return execFileSync('git', ['rev-parse', 'HEAD'], {
        cwd: join(APP, '..', '..'),
        encoding: 'utf8',
      }).trim();
    } catch {
      return 'unknown';
    }
  })();
  const next = {
    measured_at_commit: head,
    measured_at_utc: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
    command: 'node scripts/check-three-states.mjs',
    // ONE ROW PER BINDING, duplicates kept: two bindings named detailQuery in one file are two surfaces,
    // and a list that collapsed them could lose one without the number moving.
    identities: governed.map((u) => u.identity).sort(),
    allowances,
    note: ratchet.note,
  };
  writeFileSync(RATCHET, `${JSON.stringify(next, null, 2)}\n`);
  console.log(
    `three-states: ratchet re-measured at ${head.slice(0, 8)}${dirty ? ' (WORKING TREE DIRTY - re-measure on a commit)' : ''}: ${next.identities.length} identit(ies), ${allowances.length} allowance(s).`,
  );
}

console.log(`three-states: ${result.fetching} file(s) fetch data of ${result.files} scanned`);

if (result.problems.length) {
  console.error(`\n${result.problems.length} surface(s) show the empty copy for a failed read:`);
  for (const p of result.problems) console.error(`  ${p}`);
}
if (result.noFailed.length) {
  console.error(
    `\n${result.noFailed.length} surface(s) have an empty state and NO failed state - the empty copy is all they can say:`,
  );
  for (const p of result.noFailed) console.error(`  ${p}`);
}
if (result.noEmpty.length) {
  console.log(
    `\n${result.noEmpty.length} file(s) fetch and show neither an empty nor a failed state (named, not counted as a pass):`,
  );
  for (const p of result.noEmpty) console.log(`  ${p}`);
}

if (allowances.length) {
  console.log(
    `\n${allowances.length} allowance(s) - a failure here has nothing useful to say on this surface, and that is the reason:`,
  );
  for (const a of allowances) console.log(`  ${a.identity}\n    ${a.reason}`);
}

// Identity by identity. A newcomer is named; a row that has been fixed is named too, because the only way
// the list shrinks is somebody deleting it in the commit that fixed it.
const newcomers = [];
const stale = [];
for (const [identity, n] of governedCount) {
  const was = ratchetCount.get(identity) ?? 0;
  if (n > was) newcomers.push(`${identity}${was ? ` (${n} in the scan, ${was} allowed)` : ''}`);
}
for (const [identity, n] of ratchetCount) {
  const now = governedCount.get(identity) ?? 0;
  if (n > now) stale.push(`${identity}${now ? ` (${n} allowed, ${now} in the scan)` : ''}`);
}
for (const a of allowances) {
  if (!result.unhandled.some((u) => u.identity === a.identity)) {
    stale.push(`${a.identity} (an allowance, and the sweep no longer finds it - delete the row)`);
  }
}

console.log(
  `\nthree-states: ${governedCount.size} identit(ies) with no failure branch of their own, the ratchet carries ${ratchetCount.size} (measured at ${String(ratchet.measured_at_commit).slice(0, 8)})`,
);

if (WORKLIST) {
  const byQuery = new Map();
  for (const u of governed) {
    if (!byQuery.has(u.query)) byQuery.set(u.query, []);
    byQuery.get(u.query).push(u.file);
  }
  const rows = [...byQuery.entries()].sort(
    (a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]),
  );
  const lines = [
    '# Three-states worklist',
    '',
    'Every query binding below renders a failure as whatever its empty case does. Generated, not hand-written:',
    '`node scripts/check-three-states.mjs --worklist docs/three-states-worklist.md`. The ratchet in',
    '`apps/web/harness/three-states.ratchet.json` carries the same identities, so a row disappears from here',
    'only when the binding gains a failure branch and its row is deleted in the same commit.',
    '',
    `Measured at \`${String(ratchet.measured_at_commit)}\` on ${new Date().toISOString().slice(0, 10)}: ${governedCount.size} identit(ies) across ${new Set(governed.map((u) => u.file)).size} file(s), ${allowances.length} allowance(s) excluded.`,
    '',
    '| query | bindings | files |',
    '| --- | --- | --- |',
    ...rows.map(
      ([q, files]) =>
        `| \`${q}\` | ${files.length} | ${files.map((f) => `\`${f}\``).join('<br>')} |`,
    ),
    '',
  ];
  if (allowances.length) {
    lines.push(
      '## Allowances',
      '',
      'A failure here has nothing useful to say to a pharmacist on this surface:',
      '',
    );
    for (const a of allowances) lines.push(`- \`${a.identity}\` - ${a.reason}`);
    lines.push('');
  }
  writeFileSync(WORKLIST, `${lines.join('\n')}\n`);
  console.log(`three-states: worklist written to ${WORKLIST}`);
}

// The two file-level arms are not ratcheted. They are zero on the tree this baseline was measured on, so
// there is no long tail to hold: a surface that shows the empty copy for a failed read, or that has an empty
// state and no failed state at all, fails outright.
if (result.problems.length || result.noFailed.length) {
  console.error(
    `\nthree-states: ${result.problems.length + result.noFailed.length} surface(s) fail outright - a failed read wearing the empty copy is not a debt to hold, it is the defect this gate exists for.`,
  );
  process.exit(1);
}

if (newcomers.length || stale.length) {
  if (newcomers.length) {
    console.error(
      `\n${newcomers.length} binding(s) the ratchet does not allow - a failure here renders as the empty case, and it is not in the baseline:`,
    );
    for (const n of newcomers) console.error(`  ${n}`);
  }
  if (stale.length) {
    console.error(
      `\n${stale.length} row(s) in the ratchet that the tree no longer justifies - delete each one in this commit, a ratchet may only shrink by hand:`,
    );
    for (const s of stale) console.error(`  ${s}`);
  }
  process.exit(1);
}

console.log(
  `\nthree-states: every one of the ${governedCount.size} identit(ies) is in the baseline measured at ${String(ratchet.measured_at_commit).slice(0, 8)} - it may only go down.`,
);

#!/usr/bin/env node
/**
 * A DECLARATION AND AN EMISSION ARE TWO DIFFERENT FACTS.
 *
 * gate.mjs lists the gates in GATES, holds a POPULATION regex for the 21 that must say how much they measured,
 * and fails a row whose sentence never appears. What nothing checked was that the sentence appears AT ALL:
 * `check:x-scroll` was wired with a regex for 'population: N of M declared state(s) swept' while that line only
 * printed when `--state` was passed, so the row would have failed with NO POPULATION SENTENCE the first time
 * anyone ran it - and nobody had. Three times on 2026-12-20 a declared measurement was never emitted, and the
 * first two were in packs. The register had only ever been checked for the declaration.
 *
 * IT READS THE REGISTER'S RECORD INSTEAD OF RUNNING THE GATES AGAIN. It used to re-run every declared row - 21
 * rows, eight of them browser sweeps - immediately after check:register had run 15 of the same rows. Measured
 * 25 Dec 2026 on run 51688362856: the register reached its verdict in 17m02s and this gate then spent 12+
 * minutes running the same sweeps a second time, printing nothing while it did (its rows are printed after its
 * loop), which read as a hang and made the most expensive part of the workflow run twice. check:register now
 * matches each declared row's sentence from the output it already captured and writes it into its progress
 * record; this gate compares the declaration against that record. One pass, one artifact.
 *
 * WHAT THE RECORD CANNOT ANSWER FOR, IT STILL RUNS. Six of the 21 declared rows - check:icons,
 * check:frame-pairs, check:pack-provenance, check:rawkeys, check:contrast-rendered, check:target-size - are not
 * steps of check:all, so no register run can say anything about them. This gate runs those itself and names
 * them. Reading the record for them would be a green about rows nothing ran, and that list is derived from
 * check:all's own chain rather than typed here, so a row that joins or leaves the chain moves by itself.
 *
 * WHAT IT REFUSES RATHER THAN GUESSES: no record, a record for another commit, a record written by a register
 * that did not record populations, a record from a bounded or interrupted run. Each says NOT MEASURED, names
 * what is missing and exits 78. `--run-the-gates` measures every declared row directly, for a lane with no
 * register behind it; that is the old behaviour, kept and named rather than the default.
 *
 * WHAT IS EXEMPT, AND WHY: a gate that exits 69 (NOT APPLICABLE - no pack on this machine, no database) or 78
 * (COULD NOT RUN - a precondition is absent) measured nothing by definition and its own sentence says why. Those
 * are counted and named, not passed. A gate that hits its ceiling (124) is named as HUNG: the register already
 * reports it, and calling it a missing sentence would send the reader to the wrong file.
 *
 * IT IS NOT A ROW IN THE RUNNER: it reads the runner's record, and runs the six rows the runner cannot.
 * `check:manifest --populations` is the arm that invokes it, and check-gate-manifest declares the reason in
 * NOT_IN_RUNNER so the absence is written down rather than inferred.
 *
 * Usage: node scripts/check-populations.mjs [--record <file>] [--only a,b] [--run-the-gates] [--timeout <s>]
 *        node scripts/check-populations.mjs --self-test
 */
import { spawnSync, execSync } from 'node:child_process';
import { readFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB_DIR = resolve(HERE, '..');
const GATE = join(WEB_DIR, 'scripts/gate.mjs');
const argv = process.argv.slice(2);
const value = (flag, fallback) => {
  const at = argv.indexOf(flag);
  return at === -1 ? fallback : argv[at + 1];
};

const source = readFileSync(GATE, 'utf8');
const gateBlock = source.match(/const GATES = \[([\s\S]*?)\n\];/);
const popBlock = source.match(/const POPULATION = \{([\s\S]*?)\n\};/);
if (!gateBlock) {
  console.error('check-populations: cannot find the GATES list in scripts/gate.mjs');
  process.exit(2);
}
if (!popBlock) {
  console.error('check-populations: cannot find the POPULATION map in scripts/gate.mjs');
  process.exit(2);
}
const gated = [...gateBlock[1].matchAll(/^\s*'([^']+)',/gm)].map((m) => m[1]);
const patterns = new Map();
for (const line of popBlock[1].split('\n')) {
  const m = line.match(/^\s*'([^']+)':\s*\/(.+)\/,\s*$/);
  if (m) patterns.set(m[1], new RegExp(m[2]));
}
if (patterns.size === 0) {
  console.error(
    'check-populations: parsed no POPULATION entry - a map that reads as empty would pass every row',
  );
  process.exit(2);
}
// A SENTENCE DECLARED FOR A ROW THAT DOES NOT EXIST PROTECTS NOTHING. On 2026-12-20 the map carried
// `check:null-on-error` and `check:compliance-adapters`: no script of either name in package.json, no row in
// GATES, and no file printing either sentence. Two declarations that had never measured anything, sitting in
// the map that is supposed to say which gates speak. They are removed, and this refuses the next one.
const orphans = [...patterns.keys()].filter((gate) => !gated.includes(gate));
if (orphans.length) {
  console.error(
    `FAIL: ${orphans.join(', ')} declare a population sentence and are not in GATES - a regex for a row that does not exist measures nothing and reads as coverage`,
  );
  process.exit(1);
}

// WHICH DECLARED ROWS THE REGISTER CAN ANSWER FOR, DERIVED FROM ITS OWN CHAIN. check:all is read with the same
// parse check:register uses, so the split cannot drift from the runner by someone forgetting to edit a list.
const chain =
  JSON.parse(readFileSync(join(WEB_DIR, 'package.json'), 'utf8')).scripts?.['check:all'] ?? '';
const stepName = (piece) => {
  const m = /^npm\s+(?:run\s+(?:-s\s+)?)?(\S.*)$/.exec(piece.trim());
  return m ? m[1].trim() : piece.trim();
};
const chainSteps = chain.split('&&').map(stepName).filter(Boolean);
const declaredRows = [...patterns.keys()];
const fromRecord = declaredRows.filter((g) => chainSteps.includes(g));
const measuredHere = declaredRows.filter((g) => !chainSteps.includes(g));

// ONE ROW'S VERDICT FROM ONE RECORD ENTRY, IN ONE PLACE, SO THE TWO MODES CANNOT DISAGREE. `code: null` is the
// finished register having no row for a declared gate: nothing ran it, which is not the same as it staying
// silent, and the fix is to wire it rather than to make it speak.
const classify = (entry) => {
  if (entry.code === null) return 'not-recorded';
  if (entry.population) return 'emitted';
  if (entry.code === 69) return 'not-applicable';
  if (entry.code === 78) return 'could-not-run';
  if (entry.code === 124) return 'hung';
  if (entry.crashed) return 'crashed';
  if (entry.code !== 0) return 'exited-nonzero';
  return 'said-nothing';
};

if (argv.includes('--self-test')) {
  // BOTH DIRECTIONS, ON THE MATCHER AND ON THE CLASSIFIER. A matcher that reports every row present is the
  // defect this file exists for; a matcher that reports every row missing is a file nobody can use. A classifier
  // is only worth having if a row with a sentence and a row without one land in different buckets, from a
  // record, without the gate being run.
  const hit = patterns.get('check:x-scroll');
  const cases = [
    [
      'a page sweep sentence is a population',
      'population: 22 page(s) swept, 0 of 169 declared state(s) rendered',
      true,
    ],
    [
      'a state sweep sentence is a population',
      'population: 4 of 169 declared state(s) swept, 165 never rendered by this run',
      true,
    ],
    ['silence is not a population', 'all good', false],
    ['a count with no sentence is not a population', '22', false],
  ];
  let bad = 0;
  for (const [name, text, want] of cases) {
    const got = hit ? hit.test(text) : false;
    if (got !== want) bad += 1;
    console.log(`  ${got === want ? 'ok  ' : 'FAIL'}  ${name} -> ${got}`);
  }
  const buckets = [
    [
      'a recorded sentence is emitted',
      { population: 'population: 22 page(s) swept', code: 0 },
      'emitted',
    ],
    [
      'a clean exit with no sentence is said-nothing',
      { population: null, code: 0 },
      'said-nothing',
    ],
    [
      'a non-zero exit with no sentence is exited-nonzero',
      { population: null, code: 1 },
      'exited-nonzero',
    ],
    ['a crash signature is crashed', { population: null, code: 1, crashed: true }, 'crashed'],
    ['69 is not applicable, not missing', { population: null, code: 69 }, 'not-applicable'],
    ['78 is could-not-run, not missing', { population: null, code: 78 }, 'could-not-run'],
    ['124 is a hang, not a missing sentence', { population: null, code: 124 }, 'hung'],
    [
      'no row in the record is not-recorded, not silent',
      { population: null, code: null },
      'not-recorded',
    ],
  ];
  for (const [name, entry, want] of buckets) {
    const got = classify(entry);
    if (got !== want) bad += 1;
    console.log(`  ${got === want ? 'ok  ' : 'FAIL'}  ${name} -> ${got}`);
  }
  // AND THE TWO MODES MUST SPLIT THE DECLARED ROWS BETWEEN THEM, with nothing in neither and nothing in both:
  // a row answered twice is work done twice, a row answered by neither is a population nobody measures.
  const both = fromRecord.filter((g) => measuredHere.includes(g));
  const neither = declaredRows.filter((g) => !fromRecord.includes(g) && !measuredHere.includes(g));
  const splitOk = both.length === 0 && neither.length === 0;
  if (!splitOk) bad += 1;
  console.log(
    `  ${splitOk ? 'ok  ' : 'FAIL'}  every declared row is answered by exactly one mode -> ` +
      `${fromRecord.length} from the record, ${measuredHere.length} measured here` +
      (both.length ? `, ${both.length} in both` : '') +
      (neither.length ? `, ${neither.length} in neither` : ''),
  );
  console.log(
    `self-test ${bad === 0 ? 'PASS' : 'FAIL'}: ${cases.length + buckets.length + 1} cases, ${bad} failed`,
  );
  process.exit(bad === 0 ? 0 : 1);
}

const only = value('--only', null);
const onlyList = only
  ? only
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
  : null;
if (onlyList) {
  const unknown = onlyList.filter((g) => !gated.includes(g));
  if (unknown.length) {
    console.error(`REFUSING: --only named ${unknown.join(', ')}, which is not in GATES`);
    process.exit(2);
  }
}
const wanted = (g) => !onlyList || onlyList.includes(g);
const perGateMs = Number(value('--timeout', '300')) * 1000;

const shortSha = () => {
  try {
    return execSync('git rev-parse --short HEAD', { cwd: WEB_DIR, encoding: 'utf8' }).trim();
  } catch {
    return null;
  }
};

// THE MEASUREMENT WITH NO RECORD BEHIND IT. Same spawn as before, one row at a time, same three-way split on
// the exit code: it is the six rows the register does not run, or every row under --run-the-gates.
const measureDirect = (gates) =>
  gates.filter(wanted).map((gate) => {
    const command = JSON.parse(readFileSync(join(WEB_DIR, 'package.json'), 'utf8')).scripts?.[gate];
    if (!command) {
      return {
        step: gate,
        code: 127,
        population: null,
        tail: '(no such script in package.json)',
        crashed: false,
      };
    }
    const started = Date.now();
    const result = spawnSync('npm', ['run', gate, '--silent'], {
      cwd: WEB_DIR,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      timeout: perGateMs,
    });
    const output = `${result.stdout ?? ''}\n${result.stderr ?? ''}`;
    const matched = patterns.get(gate).exec(output);
    // spawnSync reports its own timeout as an error and a null status; 124 is this repository's HUNG code.
    const code = result.signal || result.status === null ? 124 : (result.status ?? 1);
    return {
      step: gate,
      code,
      population: matched ? matched[0].trim() : null,
      tail: (output.trim().split('\n').filter(Boolean).pop() ?? '').slice(0, 300),
      crashed: /(^|\n)\s+at .*node:internal|MODULE_NOT_FOUND|Node\.js v\d+\.\d+\.\d+/m.test(output),
      seconds: ((Date.now() - started) / 1000).toFixed(1),
    };
  });

// THE RECORD, OR A REFUSAL THAT NAMES WHAT IS MISSING. Every branch is a different reason a record cannot be
// read as a measurement, and each exits 78 rather than reporting a pass over rows nobody ran.
const loadRecord = () => {
  const here = shortSha();
  const path =
    value('--record', null) ??
    (here ? join(tmpdir(), 'pharmaos-register', `progress-${here}.json`) : null);
  if (!path)
    return { error: 'cannot read the commit from git, so there is no record path to look for' };
  if (!existsSync(path)) {
    return { error: `no register record at ${path} - check:register writes one after every step` };
  }
  let data;
  try {
    data = JSON.parse(readFileSync(path, 'utf8'));
  } catch (error) {
    return {
      error: `the register record at ${path} is not JSON (${String(error.message).split('\n')[0]})`,
    };
  }
  if (here && data.commit && data.commit !== here) {
    return {
      error: `the record at ${path} is for ${data.commit} and this tree is ${here} - a record from another commit is not a measurement of this one`,
    };
  }
  if (!Array.isArray(data.steps)) return { error: `the record at ${path} has no steps array` };
  if (data.records_populations !== true) {
    return {
      error: `the record at ${path} was written by a register that did not record population sentences - re-run check:register, or measure every row directly with --run-the-gates`,
    };
  }
  if (!data.finished_at) {
    return {
      error: `the register that wrote ${path} never finished (${data.steps.length} step(s) recorded) - the rows after its last step were never run, so this gate cannot judge them`,
    };
  }
  if (data.bounded === true) {
    return {
      error: `the record at ${path} came from a bounded run that started at "${data.started_at_step}" - the steps before it never ran, so it is not a measurement of the whole chain`,
    };
  }
  return { data, path };
};

let entries;
let recordPath = null;
if (argv.includes('--run-the-gates')) {
  console.log(
    'check-populations: --run-the-gates - measuring every declared row directly, no record read',
  );
  entries = measureDirect(declaredRows);
} else {
  const loaded = loadRecord();
  if (loaded.error) {
    console.error(`check-populations: NOT MEASURED - ${loaded.error}`);
    console.error(
      `  a declaration checked against nothing reads as coverage, so this gate makes no verdict on the tree: ` +
        `${fromRecord.length} declared row(s) can only be answered from a register record (${fromRecord.join(', ')})`,
    );
    console.error(
      '  run `npm run check:register` first, or measure every row directly with `--run-the-gates`',
    );
    process.exit(78);
  }
  recordPath = loaded.path;
  // THIS RUN'S RECORDS ONLY, when the record says which run wrote it. The file accumulates every run on
  // the same sha, so a step that ran in an earlier run and not in this one would otherwise contribute a
  // stale row count - and a stale count is a ratchet comparing against a number nobody measured today.
  // A record written before run ids existed is used whole, and says so.
  const recordRun = loaded.data.run ?? null;
  const runSteps = recordRun
    ? loaded.data.steps.filter((s) => s.run === recordRun)
    : loaded.data.steps;
  if (!recordRun) {
    console.log(
      '  NOTE: this record predates run ids, so its numbers may include earlier runs on the same commit - re-run check:register to get a record scoped to one run',
    );
  }
  const byStep = new Map(runSteps.map((s) => [s.step, s]));
  entries = [];
  for (const gate of fromRecord) {
    const entry = byStep.get(gate);
    entries.push(
      entry
        ? { ...entry, step: gate, source: 'record' }
        : {
            step: gate,
            code: null,
            population: null,
            tail: '(no row in the register record)',
            source: 'record',
          },
    );
  }
  entries.push(...measureDirect(measuredHere).map((e) => ({ ...e, source: 'direct' })));
}

const rows = entries
  .filter((e) => wanted(e.step))
  .map((entry) => ({ ...entry, kind: classify(entry) }));
const crashed = rows.filter((r) => r.kind === 'crashed');
const nonzero = rows.filter((r) => r.kind === 'exited-nonzero');
const saidNothing = rows.filter((r) => r.kind === 'said-nothing');
const hung = rows.filter((r) => r.kind === 'hung');
const exempt = rows.filter((r) => r.kind === 'not-applicable' || r.kind === 'could-not-run');
const unrun = rows.filter((r) => r.kind === 'not-recorded');
const emitted = rows.filter((r) => r.kind === 'emitted');
const missing = rows.filter(
  (r) => r.kind === 'crashed' || r.kind === 'exited-nonzero' || r.kind === 'said-nothing',
);

const LABELS = {
  emitted: 'EMITTED',
  'not-recorded': 'NOT RECORDED',
  'not-applicable': 'NOT APPLICABLE',
  'could-not-run': 'COULD NOT RUN',
  hung: 'HUNG',
  crashed: 'CRASHED',
  'exited-nonzero': 'MISSING',
  'said-nothing': 'MISSING',
};
for (const row of rows) {
  const detail = row.population ? `«${row.population}»` : row.tail || '(no output)';
  console.log(
    `  ${LABELS[row.kind].padEnd(14)} ${row.step.padEnd(24)} ${detail}` +
      (row.source === 'direct' ? '   [measured here: no register step runs it]' : ''),
  );
}

// A GATE THAT MEASURES FEWER ROWS THAN IT RECORDED HAS QUIETLY NARROWED ITS POPULATION.
//
// check:target-size was green in this register while its own output said it had covered 2 widths of a baseline
// recorded over 4 - the sentence was right, the exit code was not, and nothing compared the NUMBER against the
// number it used to be. The declaration above asks whether a row printed its sentence; this asks whether the
// numbers inside that sentence still describe the population they used to.
//
// PER GATE AND PER POPULATION, NEVER ONE TOTAL. A gate that gains rows on one page and loses them on another
// must not net to zero, so every captured number is its own entry: `check:pack-verifier|1` is its pack count and
// `check:pack-verifier|2` is its frame count, and each may only fall.
const ROW_COUNTS = join(WEB_DIR, 'harness/row-counts.ratchet.json');

// The comparison is one pure function so the rule can be proved on a sample every run, the way a rule that
// cannot fail is a rule nobody has seen work.
const compareRowCounts = (recorded, measured) => {
  const problems = [];
  const notes = [];
  for (const [gate, numbers] of Object.entries(measured)) {
    numbers.forEach((now, i) => {
      const key = `${gate}|${i + 1}`;
      const was = recorded[key];
      if (was === undefined) {
        problems.push(
          `${gate} reports count ${i + 1} as ${now} and the ratchet does not record it - a number cannot appear on its own`,
        );
      } else if (now < was) {
        problems.push(
          `${gate} count ${i + 1} fell from ${was} to ${now} (${was - now} row(s) no longer measured) - a gate that measures fewer rows than it recorded has narrowed its population without saying so`,
        );
      } else if (now > was) {
        notes.push(
          `${gate} count ${i + 1} rose from ${was} to ${now} - re-take the ratchet in the same commit`,
        );
      }
    });
  }
  for (const [key, value] of Object.entries(recorded)) {
    const gate = key.split('|')[0];
    if (!measured[gate])
      notes.push(`${key} recorded ${value} and this run measured no number for it`);
  }
  return { problems, notes };
};

const rowCountProblems = [];
const rowCountNotes = [];
let rowCountsRead = 0;
{
  const measured = {};
  for (const row of rows) {
    if (row.kind !== 'emitted' || !row.population) continue;
    const re = patterns.get(row.step);
    const matched = re ? re.exec(row.population) : null;
    if (!matched) continue;
    const numbers = matched
      .slice(1)
      .map((v) => Number(v))
      .filter((n) => Number.isFinite(n));
    if (numbers.length) {
      measured[row.step] = numbers;
      rowCountsRead += numbers.length;
    }
  }
  let ratchet = null;
  try {
    ratchet = JSON.parse(readFileSync(ROW_COUNTS, 'utf8'));
  } catch {
    ratchet = null;
  }
  if (!ratchet || !ratchet.rows) {
    rowCountProblems.push(
      'no row-count ratchet at apps/web/harness/row-counts.ratchet.json - how many rows each declared gate measures is a number someone recorded, not one that appears on its own',
    );
  } else {
    const compared = compareRowCounts(ratchet.rows, measured);
    rowCountProblems.push(...compared.problems);
    rowCountNotes.push(...compared.notes);
  }
  // THE RULE IS PROVEN ON A SAMPLE, EVERY RUN. One sample it must refuse, one it must only note, one it must
  // pass - and if it stops telling them apart the gate fails rather than reporting on the tree.
  const sampleFail = compareRowCounts({ 'g|1': 34 }, { g: [2] }).problems.length === 1;
  const sampleNote = compareRowCounts({ 'g|1': 2 }, { g: [34] }).problems.length === 0;
  const sampleClean = compareRowCounts({ 'g|1': 34 }, { g: [34] }).problems.length === 0;
  const sampleNew = compareRowCounts({}, { g: [1] }).problems.length === 1;
  if (!sampleFail || !sampleNote || !sampleClean || !sampleNew) {
    rowCountProblems.push(
      `the row-count rule cannot tell a fall from a rise (fall caught: ${sampleFail}, rise spared: ${sampleNote}, ` +
        `equal spared: ${sampleClean}, new number caught: ${sampleNew}) - a rule that cannot fail is not a rule`,
    );
  }
}
if (rowCountNotes.length) for (const note of rowCountNotes) console.log(`  row counts: ${note}`);
if (rowCountProblems.length) {
  console.log('\nFAIL  a declared row no longer measures the rows it recorded:');
  for (const problem of rowCountProblems) console.log(`  ${problem}`);
}

const directCount = rows.filter((r) => r.source === 'direct').length;
console.log(
  `populations: ${emitted.length} of ${rows.length} gate(s) emitted their declared sentence ` +
    `(${rows.length - directCount} read from the register's record${recordPath ? ` at ${recordPath}` : ''}, ` +
    `${directCount} measured here because no register step runs them); not emitted: ` +
    `${crashed.length} crashed, ${nonzero.length} exited non-zero without a sentence, ` +
    `${saidNothing.length} printed nothing and exited zero, ${hung.length} hung, ${unrun.length} not in the record, ` +
    `${exempt.length} exempt (not applicable or could not run)`,
);
if (missing.length || unrun.length) {
  const name = (list, why) => list.map((r) => `${r.step} (${why}, exit ${r.code})`).join(', ');
  const parts = [
    crashed.length ? `CRASHED: ${name(crashed, 'a stack or a Node banner')}` : '',
    nonzero.length
      ? `EXITED NON-ZERO WITHOUT A SENTENCE: ${name(nonzero, 'a status and no count')}`
      : '',
    saidNothing.length
      ? `PRINTED NOTHING AND EXITED ZERO: ${name(saidNothing, 'a clean exit over no population')}`
      : '',
    unrun.length ? `NOT IN THE REGISTER RECORD: ${name(unrun, 'no row, so nothing ran it')}` : '',
  ].filter(Boolean);
  console.log(
    `\nFAIL: ${parts.join('; ')}. Each declares a population sentence in gate.mjs and never printed it, and ` +
      'the four are different failures: a crash is a broken gate, a non-zero exit is a gate that decided ' +
      'nothing, a clean exit with no sentence is a gate that measured an empty set and called it a day, and a ' +
      'row the register does not run is a declaration with no machine behind it.',
  );
  process.exit(1);
}
if (rowCountProblems.length) {
  console.log(
    `
row counts: ${rowCountsRead} number(s) compared against apps/web/harness/row-counts.ratchet.json; ` +
      `${rowCountProblems.length} problem(s). A ratchet only falls, and a gate that measures fewer rows than it ` +
      'recorded has narrowed its population.',
  );
  process.exit(1);
}
console.log(
  `row counts: ${rowCountsRead} number(s) compared against apps/web/harness/row-counts.ratchet.json, every gate measuring the rows it recorded`,
);
process.exit(0);

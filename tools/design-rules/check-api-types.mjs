// The API is type-checked, and the debt it carries is a number that only goes down.
//
// WHY THIS EXISTS: mypy strict has been configured in apps/api/pyproject.toml for months and invoked by
// nothing. Tonight three Python tests were committed that had never run, and one of them asserted
// `vendor_accepted_kids() == ()` against a function returning frozenset[str] - False in Python, in every
// environment, on every product. `--strict` includes --strict-equality, which flags exactly that comparison.
// A checker that nobody runs is the same species as the nine gates that nothing invoked: the programme counts
// it as coverage and it measures nothing.
//
// WHY A BUDGET AND NOT A CLEAN RUN: the tree carries 83 errors in 24 files today. A gate that demands zero
// would be red for reasons nobody is working on, and a red gate teaches people to ignore it. So the budget is
// a debt: each file's count is recorded, the gate fails if any count RISES or a new file appears, and the way
// down is a commit that lowers a number. Lowering is always allowed; raising needs the budget regenerated in
// the same commit and the reason in the message.
//
// SCOPE: src/pharmaos_api. The test tree is not analysable yet (2,294 errors), so it is not in the budget -
// and that is stated here rather than implied, because the bug this gate was built for was in a test.
//
// Usage: node tools/design-rules/check-api-types.mjs [--update] [--plant] [--python PATH]
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const API = resolve(REPO_ROOT, 'apps/api');
const BUDGET = resolve(REPO_ROOT, 'tools/design-rules/api-types-budget.json');
const argv = process.argv.slice(2);
const opt = (name) => {
  const i = argv.indexOf(`--${name}`);
  return i === -1 ? null : argv[i + 1];
};
const update = argv.includes('--update');
const plant = argv.includes('--plant');

const candidates = [opt('python'), process.env.PHARMAOS_API_PYTHON, 'python3.12', 'python3'].filter(
  Boolean,
);
const hasMypy = (python) => {
  try {
    execFileSync(python, ['-m', 'mypy', '--version'], { stdio: ['ignore', 'pipe', 'pipe'] });
    return true;
  } catch {
    return false;
  }
};
const python = candidates.find(hasMypy);

if (!python) {
  // NOT RUN IS NOT GREEN. A type gate that silently passes where mypy is absent is the defect this file is
  // about, so the absence is a failure with the fix in the message.
  console.error(
    `FAIL check-api-types: NOT RUN - no interpreter with mypy among ${candidates.join(', ')}. ` +
      'Set PHARMAOS_API_PYTHON to the 3.12 interpreter that has mypy installed (apps/api requires >=3.12).',
  );
  // 78 is EX_CONFIG: the runner reports this as COULD NOT RUN and counts it as neither a pass nor a
  // failure. The precondition is named above; a missing interpreter is not a type error in the code.
  process.exit(78);
}

// WHAT TOOL ANSWERED, RECORDED SO THE NEXT RUN CAN REFUSE A COMPARISON ACROSS A CHANGE. The budget
// was recorded on 18 Dec and re-measured on 24 Dec: mypy 2.2.0 reports 76 errors in 27 files at the
// very commit that recorded 98 in 25, so every comparison between those two numbers was between two
// instruments. check_ruff.py already refuses that comparison for ruff; this gate was the odd one out.
const toolVersion = (args) => {
  try {
    return execFileSync(python, args, { encoding: 'utf8' }).trim();
  } catch {
    return 'unknown';
  }
};
const mypyVersion = (toolVersion(['-m', 'mypy', '--version']).match(/\d+\.\d+\.\d+/) ?? [
  'unknown',
])[0];
const pythonVersion = toolVersion(['-c', 'import sys; print("%d.%d.%d" % sys.version_info[:3])']);

let output = '';
try {
  output = execFileSync(python, ['-m', 'mypy', 'src/pharmaos_api'], {
    cwd: API,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
} catch (error) {
  output = `${String(error.stdout ?? '')}${String(error.stderr ?? '')}`;
}

// SEPARATORS NORMALISED BEFORE ANYTHING IS COUNTED. mypy prints the path it was given, and on
// Windows that is src\pharmaos_api\cli.py - the pattern below asks for a forward slash, so on the
// Windows runner this gate counted 0 errors in 0 files and passed while the tree carried ~129.
// Measured 24 Dec 2026 on the suite run 51462126360:
//   mypy strict (...): 0 error(s) in 0 file(s), budget 98
//   check-api-types: OK - no file above its recorded type debt
// on the same tree where the plain `mypy src` step in the same venv reported "Found 130 errors in
// 43 files". A gate that cannot see a finding is worse than a gate that is red: it reports the one
// number nobody can argue with - zero.
const parseErrors = (text) => {
  const normalised = text.replaceAll('\\', '/');
  // IDENTITIES, NOT ONLY COUNTS. A count says the debt went up by two and cannot say which two, so
  // "which errors rose" needed a checkout of the old tree and a second mypy run to answer. Each error
  // is recorded as its code and its message - the line is kept for the report, but it is not the
  // identity, because a line number changes whenever anything above it moves.
  const byFile = {};
  for (const line of normalised.split('\n')) {
    const m = line.match(/^(src\/[^\s:]+\.py):(\d+): error: (.*)$/);
    if (!m) continue;
    const coded = m[3].match(/^(.*?)\s+\[([a-z-]+)\]$/);
    const entry = {
      line: Number(m[2]),
      code: coded ? coded[2] : 'unknown',
      message: coded ? coded[1] : m[3],
    };
    (byFile[m[1]] ??= []).push(entry);
  }
  for (const list of Object.values(byFile)) list.sort((a, b) => a.line - b.line);
  return byFile;
};

const errorsByFile = parseErrors(output);
const counts = Object.fromEntries(
  Object.entries(errorsByFile).map(([file, list]) => [file, list.length]),
);
const total = Object.values(counts).reduce((a, b) => a + b, 0);

// BOTH PLATFORMS, MEASURED ON EVERY RUN, BECAUSE THE DELTA IS THE THING THAT MATTERS. mypy resolves
// platform-conditional code against the host's stubs, so the two counts can differ - today they do
// not (124 in 42 either way). A note in _meta that nobody reads is not a measurement, so the other
// platform is measured here, printed beside this one, and any difference is a FAIL naming the file
// and the error. Soft on which platform recorded the budget, hard on the platforms disagreeing.
const PLATFORMS = ['linux', 'win32'];
const otherPlatform = PLATFORMS.find((p) => p !== process.platform);
let cross = null;
if (otherPlatform && !argv.includes('--no-cross-platform')) {
  let crossOutput = '';
  try {
    crossOutput = execFileSync(
      python,
      ['-m', 'mypy', '--platform', otherPlatform, 'src/pharmaos_api'],
      {
        cwd: API,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    );
  } catch (error) {
    crossOutput = `${String(error.stdout ?? '')}${String(error.stderr ?? '')}`;
  }
  cross = { platform: otherPlatform, errors: parseErrors(crossOutput) };
}

if (update) {
  const budget = {
    measured_at: new Date().toISOString().slice(0, 10),
    command: 'mypy src/pharmaos_api (apps/api/pyproject.toml, strict)',
    scope: 'src/pharmaos_api only; the test tree is not yet analysable (see the gate header)',
    _meta: {
      mypy: mypyVersion,
      python: pythonVersion,
      platform: process.platform,
      recorded_by: 'node tools/design-rules/check-api-types.mjs --update',
    },
    total,
    files: Object.fromEntries(
      Object.entries(errorsByFile)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([file, list]) => [file, { count: list.length, errors: list }]),
    ),
  };
  writeFileSync(BUDGET, `${JSON.stringify(budget, null, 2)}\n`);
  console.log(
    `check-api-types: budget regenerated - ${total} error(s) in ${Object.keys(counts).length} file(s)`,
  );
  process.exit(0);
}

if (!existsSync(BUDGET)) {
  console.error(
    `FAIL check-api-types: no budget at ${BUDGET} - run with --update and commit the result`,
  );
  process.exit(1);
}
const budget = JSON.parse(readFileSync(BUDGET, 'utf8'));
const meta = budget._meta ?? {};

// THE SAME INSTRUMENT, OR NO VERDICT. A budget recorded by one mypy and compared against another is
// the defect this guard exists for: the 18 Dec file says 98 in 25 files, and mypy 2.2.0 reports 76
// in 27 at that very commit. Refusing is EX_CONFIG - the step is saying it cannot answer here, not
// that the code is bad, and --update is how the answer is re-recorded by the tool that will check it.
if (meta.mypy && meta.mypy !== mypyVersion) {
  console.error(
    `FAIL check-api-types: NOT RUN - the budget was recorded by mypy ${meta.mypy} and this interpreter has mypy ${mypyVersion}.`,
  );
  console.error(
    '  A count from one mypy is not comparable with a count from another. Re-record with --update in the commit that changes the toolchain, and say in the message which tool the old numbers came from.',
  );
  process.exit(78);
}
// THE PLATFORM IS NAMED RATHER THAN REFUSED, and that is a deliberate half. mypy resolves
// platform-conditional code against the stubs of the host, so the counts can differ: measured 24 Dec
// 2026, the one difference between win32 and linux on this tree was os.getuid in
// support_diagnostics, one error. Refusing on the platform would leave this gate NOT RUN on the
// runner that runs it, because the budget can only be re-recorded on the machine that runs the gate
// and nobody can run node on that Windows box from here. So it says which platform recorded it and
// compares, and --strict-platform turns the warning into the refusal.
if (meta.platform && meta.platform !== process.platform) {
  const line = `the budget was recorded on ${meta.platform} and this run is ${process.platform}`;
  if (argv.includes('--strict-platform')) {
    console.error(`FAIL check-api-types: NOT RUN - ${line}.`);
    process.exit(78);
  }
  console.log(`  PLATFORM: ${line}. The counts may differ by a platform-only name; see _meta.`);
}

const recordedErrors = (file) => {
  const entry = budget.files[file];
  if (!entry || typeof entry === 'number') return [];
  return entry.errors ?? [];
};
const recordedCount = (file) => {
  const entry = budget.files[file];
  if (entry === undefined) return 0;
  if (typeof entry === 'number') return entry;
  return entry.count ?? (entry.errors ?? []).length;
};
const identity = (e) => `${e.code}|${e.message}`;

const measured = Object.fromEntries(
  Object.entries(errorsByFile).map(([file, list]) => [file, [...list]]),
);
if (plant) {
  const file = 'src/pharmaos_api/licensing/vendor_key.py';
  (measured[file] ??= []).push({
    line: 1,
    code: 'plant',
    message: 'a fabricated rise, planted by --plant',
  });
}
const measuredTotal = Object.values(measured).reduce((a, list) => a + list.length, 0);

// WHICH N ROSE, NAMED. This is what a count cannot do and what cost a checkout of 742ec987 and a
// second mypy run: "the count went from 3 to 5" is a question, "these two lines appeared" is either
// a fix or a reason.
const added = [];
const gone = [];
for (const [file, list] of Object.entries(measured)) {
  const recorded = new Set(recordedErrors(file).map(identity));
  for (const e of list) if (!recorded.has(identity(e))) added.push({ file, ...e });
}
for (const [file, entry] of Object.entries(budget.files)) {
  const seen = new Set((measured[file] ?? []).map(identity));
  for (const e of entry?.errors ?? []) if (!seen.has(identity(e))) gone.push({ file, ...e });
}

// THE TABLE, ON EVERY RUN. The summary prints a total and the FAIL lines name only what rose, so
// "which files are below budget" and "does this count agree with the other platform" could not be
// answered from a run: on 24 Dec 2026 the gate said "8 file(s) are below budget" and named none.
const table = [...new Set([...Object.keys(measured), ...Object.keys(budget.files)])]
  .sort()
  .map((f) => {
    const got = (measured[f] ?? []).length;
    const allowed = recordedCount(f);
    const state = got > allowed ? 'ABOVE' : got < allowed ? 'below' : 'equal';
    return `  ${state.padEnd(5)} ${String(got).padStart(3)} / ${String(allowed).padStart(3)}  ${f}`;
  });

if (plant) {
  // Both arms are diagnostics, so the plant exercises both: the fabricated rise must be NAMED and
  // must appear in the table.
  const named = added.some((e) => e.file.endsWith('licensing/vendor_key.py'));
  const shown = table.some((l) => l.startsWith('  ABOVE') && l.includes('licensing/vendor_key.py'));
  console.log(
    `self-test: a fabricated rise ${named ? 'CAUGHT and named' : 'NOT CAUGHT'}${shown ? ', and shown in the per-file table' : ', but the per-file table did not show it'}`,
  );
  process.exit(named && shown ? 0 : 1);
}

console.log(
  `  mypy strict (${python}, mypy ${mypyVersion}): ${measuredTotal} error(s) in ${Object.keys(measured).length} file(s), budget ${budget.total}`,
);
console.log(`  per-file, measured / recorded (${table.length} file(s)):`);
for (const line of table) console.log(line);
if (gone.length > 0) {
  console.log(
    `  gone: ${gone.length} recorded error(s) are not reported any more - lower the budget in the commit that fixed them`,
  );
  for (const e of gone.slice(0, 12))
    console.log(`    ${e.file}:${e.line} [${e.code}] ${e.message}`);
}
const deltas = [];
if (cross) {
  const otherTotal = Object.values(cross.errors).reduce((a, list) => a + list.length, 0);
  console.log(
    `  PLATFORM: ${process.platform} ${measuredTotal} error(s) in ${Object.keys(measured).length} file(s) / ` +
      `${cross.platform} ${otherTotal} error(s) in ${Object.keys(cross.errors).length} file(s) - both measured in this run`,
  );
  for (const [file, list] of Object.entries(measured)) {
    const there = new Set((cross.errors[file] ?? []).map(identity));
    for (const e of list)
      if (!there.has(identity(e))) deltas.push({ file, ...e, side: process.platform });
  }
  for (const [file, list] of Object.entries(cross.errors)) {
    const here = new Set((measured[file] ?? []).map(identity));
    for (const e of list)
      if (!here.has(identity(e))) deltas.push({ file, ...e, side: cross.platform });
  }
  for (const d of deltas) {
    console.error(
      `FAIL platform delta: ${d.file}:${d.line} [${d.code}] ${d.message} - reported on ${d.side} only`,
    );
  }
}
for (const e of added) {
  console.error(`FAIL ${e.file}:${e.line} [${e.code}] ${e.message} - not in the recorded debt`);
}
if (measuredTotal > budget.total) {
  console.error(`FAIL total ${measuredTotal}, budget ${budget.total} - the debt went up`);
}
if (added.length > 0 || deltas.length > 0 || measuredTotal > budget.total) process.exit(1);
console.log(
  'check-api-types: OK - no error outside the recorded debt, and the total is not above the budget',
);

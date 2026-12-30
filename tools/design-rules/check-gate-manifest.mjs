#!/usr/bin/env node
/**
 * A check is not the script. It is the script, the list that runs it, and the question it answers.
 *
 * Any one of the three missing and the number is worthless. Four times on 2026-12-18 an instrument
 * existed, was trusted, and measured nothing or something else:
 *
 *   - the money gate was written, put in `check:all`, and never added to the runner's GATES list, so
 *     nineteen gates meant eighteen and no push had ever run it;
 *   - the suite manifest was missing seven files, so "122 of 151" was 122 of what it knew about;
 *   - the bidi sweep scored zero while two file names in the same frames were unreadable, because it
 *     was answering a different question;
 *   - the raw-value budget resolved files against the wrong key space, so every key missed.
 *
 * Every one of them reported a number. None of them reported a falsehood - they reported a truth
 * about a smaller thing than the reader assumed. That is the failure mode this file guards.
 *
 * WHAT IT ASSERTS
 *   1. Every entry in GATES names a script that exists in apps/web/package.json. A typo in the list
 *      is a gate that never ran.
 *   2. Every `check:*` script in package.json is either in GATES or declared below with a reason.
 *      Not every check belongs in the runner - an update mode, a plant mode and the aggregator do not
 *      - but the omission has to be a decision somebody wrote down, not an oversight.
 *
 *
 * A PLANT IS READ AS EVIDENCE, AND A STRING IS NOT A PLANT. plant-audit counts an entry as proven when its
 * `plant` field is a non-empty string, whatever the string says - measured 2026-12-20, when an entry that
 * began "NOT YET PLANTED ... UNPROVEN" counted as proven and the audit printed 101 of 101 with 0 UNPROVEN.
 * The field is a claim; the plant is the evidence. Until the audit runs the plant, an entry proves only that
 * somebody wrote a sentence.
 * WHAT IT DOES NOT DO: run the gates. It cannot tell you a gate passed; it can only tell you the list
 * and the scripts agree, which is the half nobody was checking.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const PKG = join(ROOT, 'apps/web/package.json');
const GATE = join(ROOT, 'apps/web/scripts/gate.mjs');

/**
 * Checks that are deliberately outside the runner, and why. Each is a debt with a name, not a
 * decision that the check does not matter.
 */
const NOT_IN_RUNNER = {
  // TWO PYTHON GUARDS THAT NEED AN INTERPRETER THIS RUNNER DOES NOT HAVE. apps/web/scripts/gate.mjs runs
  // the web toolchain; these two parse the API's own source and tests with `ast`, and the API tree uses
  // PEP 695 generics (apps/api/src/pharmaos_api/utils_async.py: `def run_coro_sync[T]`), which only Python
  // 3.12 parses. They run in the CI lint job, which sets up 3.12, as `npm run check:duplicate-definitions`
  // and `npm run check:test-isolation`. Neither measured anything until 30 Dec 2026: no script, no
  // workflow, no wrapper, and run from the repository root each walked a directory that does not exist
  // there and printed a pass about zero files. Both exit 2 now when their population is empty.
  'check:duplicate-definitions':
    'python3 apps/api/scripts/check_duplicate_definitions.py apps/api/src - needs Python 3.12 (PEP 695 ' +
    'generics in the API source); runs in the CI lint job, which installs 3.12. Not a row of check:all, ' +
    'whose runner is the web toolchain and has no Python 3.12. Exit 2 means it measured nothing.',
  'check:test-isolation':
    'python3 apps/api/scripts/check-test-isolation.py --tests apps/api/tests - source-only, but it walks ' +
    'the API test tree with `ast`; runs in the CI lint job beside the duplicate-definition guard. Not a ' +
    'row of check:all for the same reason. Exit 2 means it measured nothing.',
  // THREE MORE SOURCE-ONLY API GUARDS, wired on 30 Dec 2026 after running them on the tree: migration
  // numbers (256 numbers over 262 migrations, 3 collisions pinned), sale sessions (116 test files ring a
  // sale, every one opens a session first) and seed helpers that create a user (46 helpers, 0 without a
  // required branch, 3 declared branch-free). All three were green and invoked by nothing.
  'check:migration-ids':
    'python3 apps/api/scripts/check-migration-ids.py - source-only; runs in the CI lint job as ' +
    '`npm run check:migration-ids`. Not a row of check:all: the web runner has no Python.',
  'check:sale-session':
    'python3 apps/api/scripts/check-sale-session.py - source-only; runs in the CI lint job as ' +
    '`npm run check:sale-session`. Not a row of check:all for the same reason.',
  'check:money-rounding':
    'python3 apps/api/scripts/check-money-rounding.py - a static scan that needs Python 3.12 to parse ' +
    'the API source (PEP 695 generics); runs in the CI lint job as `npm run check:money-rounding`. It ' +
    'also runs inside gate-api.sh and pre-push.sh --stage tree. Not a row of check:all: the web runner ' +
    'has no Python.',
  'check:test-seeds':
    'python3 apps/api/scripts/check-test-seeds-grant-a-branch.py - source-only; runs in the CI lint ' +
    'job as `npm run check:test-seeds`. Not a row of check:all for the same reason.',
  // These four have an npm script and a declaredManual entry keyed by FILE, because what they need is a
  // rendered bundle rather than a source tree; this map is keyed by script and is the other half of the
  // same declaration, so the script arm does not read them as orphans.
  'check:numerals':
    'declared manual at apps/web/harness/check-numerals.mjs - needs a rendered bundle (exit 78 on a stale one)',
  'check:table-columns':
    'declared manual at apps/web/harness/check-table-columns.mjs - needs a rendered bundle (exit 78 on a stale one)',
  'check:all': 'the aggregator itself, which the runner replaces',
  'check:icons:update': 'an update mode for check:icons, not a check',
  'check:text:plant': 'a plant mode that proves check:text can fail, not a check',
  'check:populations':
    'node scripts/check-populations.mjs [--record <file>] [--only a,b] [--run-the-gates] [--timeout 300] - IT READS ' +
    "THE REGISTER'S RECORD, so it cannot be a row in the runner: it consumes what check:register wrote, and a row " +
    'in the runner would either run beside the register with nothing to read or run the register again. It exists ' +
    'because a declaration and an emission are two different facts - check:x-scroll carried a regex for a sentence ' +
    'it only printed with --state, and would have failed NO POPULATION SENTENCE the first time anyone ran it, ' +
    'which nobody had. It used to RE-RUN every declared row (21 rows, eight browser sweeps) immediately after the ' +
    'register had run 15 of the same rows: measured 25 Dec 2026 on run 51688362856, the register reached its ' +
    'verdict in 17m02s and the workflow then spent 12+ minutes running the same sweeps a second time while ' +
    'printing nothing. It now compares the declaration against the record, and runs only the six declared rows ' +
    'that are not steps of check:all. Invoked as `npm run check:manifest -- --populations` at push time; its own ' +
    '--self-test proves the matcher and the classifier both ways.',
  'check:announced-errors':
    'node tools/design-rules/check-announced-errors.mjs [--self-test] [--root <dir>] - NOT IN THE RUNNER YET, and the ' +
    "wiring is the release queue's: GATES and the check:all step list are the queue's alone. A rendered error message " +
    'outside a live region is silence beside a painted failure; the population, the proof both ways and the clean run ' +
    'are written in the declaredManual entry for the same file below. Its plant-audit entry is already written, so ' +
    'wiring it into GATES is a one-line change and needs no audit work.',
  'check:hidden-overlay':
    'node tools/design-rules/check-hidden-overlay.mjs [--self-test] [--root <dir>] - NOT IN THE RUNNER YET, and the ' +
    "wiring is the release queue's: GATES and the check:all step list are the queue's alone. A hidden wrapper around an " +
    'overlay whose trigger lives outside it is a press that does nothing; the rule, the cross-file arm and the clean run ' +
    'are written in the declaredManual entry for the same file below. Its plant-audit entry is already written, so ' +
    'wiring it into GATES is a one-line change and needs no audit work.',
  'check:upgrade-path':
    'needs a PostgreSQL cluster to build two databases, so it is a push-time gate like gate:api rather than a save-time one - and it is named here rather than silently absent',
};

const pkg = JSON.parse(readFileSync(PKG, 'utf8'));
const scripts = pkg.scripts ?? {};
/**
 * A CHECK RUN BY THE ROOT OR BY CI IS NOT AN ORPHAN. check-format.mjs is run on every push - the JS job runs
 * `pnpm format:check` (.github/workflows/ci.yml) and that script is defined in the ROOT package.json - but
 * this walker only read apps/web/package.json, so a check that runs on every push was reported as "invoked by
 * nothing". Measured on 21 Dec 2026: it exited 1 on a tree where the file was wired all along.
 *
 * The population is now the app's scripts, the runner, the root's scripts, and the CI workflows, and a file is
 * accounted for when a CI step names the script that runs it. That is the narrowest true claim: it says
 * something invokes the check on every push, not that the step passed.
 */
const rootScripts = (() => {
  try {
    return JSON.parse(readFileSync(join(ROOT, 'package.json'), 'utf8')).scripts ?? {};
  } catch {
    return {};
  }
})();
let ciText = (() => {
  try {
    const dir = join(ROOT, '.github/workflows');
    return readdirSync(dir)
      .filter((f) => /\.ya?ml$/.test(f))
      .map((f) => readFileSync(join(dir, f), 'utf8'))
      .join('\n');
  } catch {
    return '';
  }
})();
const ciRuns = (name) => {
  const quoted = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(`(?:pnpm|npm run|yarn)\\s+${quoted}(?:\\s|$|"|')`).test(ciText);
};
const gateSource = readFileSync(GATE, 'utf8');
/**
 * THE RUNNER HAS TO PARSE. On 2026-12-20 a missing comma in the POPULATION map left gate.mjs unparseable for
 * four commits, and this manifest reported "the list and the scripts agree" the whole time - because it reads
 * the file as TEXT. A file that cannot be parsed cannot be run, and a gate that certifies a register without
 * parsing the register's own script is certifying a document it never executed.
 */
const parsed = spawnSync(process.execPath, ['--check', GATE], { encoding: 'utf8' });
// A PARSE THAT DID NOT HAPPEN IS NOT A PARSE THAT PASSED. If the spawn itself failed there is no status and
// no stderr, and reading `status !== 0` from that reports a syntax error in a file nobody read.
if (parsed.error) {
  console.error(
    `gate manifest: NOT RUN - cannot run node --check on ${GATE} (${String(parsed.error.message).split('\n')[0]})`,
  );
  process.exit(78);
}
const gateParses = parsed.status === 0;
if (!gateParses) {
  console.error(
    `gate-manifest: apps/web/scripts/gate.mjs does not parse - the runner cannot run: ${(parsed.stderr || '').split('\n').find((line) => line.includes('Error')) ?? 'no error line'}`,
  );
}

const block = gateSource.match(/const GATES = \[([\s\S]*?)\n\];/);
if (!block) {
  console.error('gate-manifest: cannot find the GATES list in apps/web/scripts/gate.mjs');
  process.exit(2);
}
const gated = [...block[1].matchAll(/^\s*'([^']+)',/gm)].map((m) => m[1]);
// A GATE LISTED TWICE RUNS TWICE, and it inflates every count taken over this list. check:route-coverage sat
// in the runner twice on 23 Dec 2026: once bare, once under the comment that explained it, so the register
// said 112 gates over 111 names and the plant ratchet disagreed with the tree by exactly one.
const gateDuplicates = [...new Set(gated.filter((name, i) => gated.indexOf(name) !== i))];

/**
 * THE ARM THAT CHECKS THEM. Everything else in this file is a statement about the lists; this one is a statement
 * about the gates' own output. A row can be in GATES, have a script, have a plant, and still never print the
 * population sentence its POPULATION regex demands - which is what check:x-scroll was doing when it was wired
 * without --state. `--populations` delegates to scripts/check-populations.mjs, which reads from check:register's
 * record the sentence each such row emitted and requires the declared regex to match it, running directly only
 * the six declared rows that are not steps of check:all; the delegation keeps one implementation and lets this
 * file be the place the arm is named.
 */
if (process.argv.includes('--populations')) {
  const at = process.argv.indexOf('--populations');
  const forwarded = process.argv.slice(at + 1);
  const result = spawnSync(
    'node',
    [join(ROOT, 'apps/web/scripts/check-populations.mjs'), ...forwarded],
    {
      cwd: join(ROOT, 'apps/web'),
      encoding: 'utf8',
      stdio: 'inherit',
    },
  );
  process.exit(result.status === null ? 2 : result.status);
}

if (process.argv.includes('--self-test')) {
  // Both directions, against the same parsed lists: drop a gate and a script, and the two assertions
  // that matter must fire. A manifest check that cannot fail is the thing it exists to catch.
  const gatedWithoutMoney = gated.filter((name) => name !== 'check:money');
  const scriptsWithoutRegister = { ...scripts };
  delete scriptsWithoutRegister['check:register'];
  const caughtUndeclared =
    Object.keys(scriptsWithoutRegister).filter(
      (name) =>
        name.startsWith('check:') && !gatedWithoutMoney.includes(name) && !NOT_IN_RUNNER[name],
    ).length > 0;
  const caughtPhantom = gated.concat('check:ghost').filter((name) => !scripts[name]).length > 0;
  console.log(
    `self-test: undeclared script ${caughtUndeclared ? 'CAUGHT' : 'NOT CAUGHT'}, phantom gate ${caughtPhantom ? 'CAUGHT' : 'NOT CAUGHT'}`,
  );
  console.log(
    `self-test: ${caughtUndeclared && caughtPhantom ? 'both directions pass' : 'the manifest check cannot prove itself'}`,
  );
  process.exit(caughtUndeclared && caughtPhantom ? 0 : 1);
}

// THE POPULATION IS THE FILES, NOT THE SCRIPTS.
//
// The first version of this check compared package.json's check:* scripts against the runner's list, which
// meant a check file with NO script was invisible to it - and nine of them were: check-contrast-rendered,
// check-current-marker, check-drawer-theme, check-failure-states, check-pos-round1, check-sweep-verdict,
// check-rehearsal-key, check-theme-tokens and check-tabs. Each existed, each was trusted, and eight of them
// were invoked by nothing at all. A check that exists and never runs is more dangerous than one that does
// not exist, because the programme counts it as coverage.
//
// So the population is every check-*.mjs in the three directories a check can live in, and each one is
// either invoked by a gate, declared manual with its command and reason, or unaccounted - and unaccounted
// fails the run.
// TOOLS/ ROOT IS PART OF THE POPULATION. tools/check-packaged-trust.mjs is the gate that reads the
// shipped vendor key, and it was outside all three of these directories - so the manifest's "0 unaccounted"
// was true and still hid a check that nothing ran. A walker's population is a claim about where checks
// live; leaving a directory out of it is the same defect as walking a missing one.
const CHECK_DIRS = ['apps/web/harness', 'apps/web/scripts', 'tools/design-rules', 'tools'];
const declaredManual = {
  // FOUR CHECKS THAT MEASURE A RENDERED SCREEN, NOT A SOURCE TREE. Each needs the bundle the launcher
  // builds; run against a tree whose bundle came from other source they refuse to judge it rather than
  // guess. Measured on this tree, all four exit 78 with "NOT RUN: the bundle was built from different
  // source than this tree", which is the same class as the browser gates and is why they are declared
  // here with the command that runs them rather than wired into a save-time runner that cannot build a
  // bundle.
  'apps/web/harness/check-cash-movements.mjs':
    'cd apps/web && npm run check:cash-movements - reads the rendered cash-movements screen for the money it ' +
    'shows and the sign of each movement. Exits 78 against a stale bundle ("NOT RUN: the bundle was built from ' +
    'different source than this tree"), so it belongs with the browser gates at push time, not in a save-time runner.',
  'apps/web/harness/check-numerals.mjs':
    'cd apps/web && npm run check:numerals - reads the rendered screens for the numeral system the rules name. ' +
    'Exits 78 against a stale bundle, same class as check-cash-movements.',
  'apps/web/harness/check-table-columns.mjs':
    'cd apps/web && npm run check:table-columns - reads the rendered tables for their column contract. ' +
    'Exits 78 against a stale bundle, same class as check-cash-movements.',
  'tools/design-rules/check-hidden-overlay.mjs':
    'node tools/design-rules/check-hidden-overlay.mjs [--self-test] [--root <dir>] - NOT IN THE RUNNER YET, and the ' +
    "wiring is the release queue's: GATES and the check:all step list are the queue's alone. It walks every `.tsx` for " +
    'an element carrying a hiding utility class whose subtree holds an overlay - directly, or through a component indexed ' +
    "as rendering one in another file - and fails when the overlay's open state is passed in from outside the wrapper, " +
    'because then the control that opens it survives and the thing it opens does not. On e8c8fff it reports the POS ' +
    'drawer gate at pos/page.tsx:4422 and exits 1; after the fix it reports 0 and prints the six wrappers it cleared, ' +
    'each with the reason. `--self-test` proves five arms, including the cross-file one.',
  'tools/design-rules/check-announced-errors.mjs':
    'node tools/design-rules/check-announced-errors.mjs [--self-test] [--root <dir>] - NOT IN THE RUNNER YET, and the ' +
    "wiring is the release queue's: GATES and the check:all step list are the queue's alone. It parses every `.tsx` " +
    'with the TypeScript compiler, finds each rendered `formatApiErrorMessage(` / `formatLoadErrorMessage(` and fails ' +
    'when no ancestor element carries role=alert, role=status or aria-live. Nineteen such messages in fifteen files on ' +
    'e8c8fff; a prop to QueryState, QueryError or Field is announced by the component and printed OK, any other prop is ' +
    'printed NOT MEASURED rather than passed, and calls in plain code (toast, setState, return) are printed as a ' +
    'population. Clean after the sweep (0 of 37 painted messages), `--root` at e8c8fff reports the nineteen and exits 1, ' +
    'and `--self-test` proves the reader follows ancestors rather than proximity.',
  'apps/web/harness/check-live-region.mjs':
    'node harness/check-live-region.mjs [--pages a,b] [--widths 390,1440] [--plant] [--no-fail-pass] - NOT IN THE ' +
    "RUNNER YET; GATES and the check:all list are the release queue's. It reads every rendered role=status / " +
    'role=alert / aria-live region at paint and fails when one carries no text, and it fails a state that paints ' +
    'a failure sentence with nothing announcing it. It also reads every <summary>, because that is the one ' +
    'disclosure the browser announces for free. Built 2026-12-20 from the settings error state: role=status, ' +
    'polite, 0 characters, in four arms and both themes, while the sentence was painted on screen. Its --plant ' +
    'injects a filled region and then empties it, so the gate is proved to read text and not presence.',
  'tools/design-rules/check-printed-equals-compared.mjs':
    'node tools/design-rules/check-printed-equals-compared.mjs [--list] [--plant] - NOT IN THE RUNNER YET; GATES ' +
    "and the check:all list are the release queue's. It walks every check file for a measurement that is " +
    'printed rounded and compared raw - the target-size gate reported a 43.5px control as "UNDER 44x44", and the ' +
    'contrast gate failed a pair at 4.496 and printed "4.5:1". Written 2026-12-20; it is green on this tree and ' +
    'found 4 on 828b9050, so it is a ratchet that starts at zero rather than a gate waiting for its first fix.',
  'tools/design-rules/check-error-subjects.mjs':
    'node tools/design-rules/check-error-subjects.mjs [--list] [--plant] - NOT IN THE RUNNER YET, and the wiring ' +
    'is the release queue own: GATES and the check:all step list are the queue alone. It walks the i18n ' +
    'dictionary and the error sites in apps/web/src and fails on a failure message that names no subject - ' +
    '«تعذر إتمام العملية» on a page whose only operation is loading that branch settings. Written 2026-12-20.',
  'apps/web/harness/check-overflow.mjs':
    'node harness/check-overflow.mjs --pages <page>[,<page>] [--plant] - NOT IN THE RUNNER: it needs a built ' +
    'bundle and a Chrome, like check:target-size, and it asks per fact whether the box leaves its container, ' +
    'whether it is clipped where nothing can reach it, whether the document itself overflows, and - the case a ' +
    'cashier hits - whether the list ends before its last row does, which it answers by scrolling the list own ' +
    'scroller to its end and re-measuring. Its six verdicts are outside, clipped, past-doc, reachable, sr-only and ' +
    'ok, so a fact that does not fit is not one finding. Declared here until the pack build runs it, because a ' +
    'check with no written command is invisible.',
  'apps/web/scripts/check-small-type-content.mjs':
    'node scripts/check-small-type-content.mjs - NOT IN THE RUNNER YET: it reads the rendered element rather than ' +
    'the class list, so it needs a build. It answers the question the design gate cannot - text-2xs is a count ' +
    'against a programme ceiling and a count cannot tell chrome from content, so 13 legitimate uses read as 13 ' +
    'problems and a gate that reports problems where there are none is how a real one gets ignored later. This ' +
    'one checks the rule per element instead of the number per file.',
  'apps/web/harness/check-real-route.mjs':
    'node harness/check-real-route.mjs /pos --widths 390x844:phone,1440x1000:desktop [--themes light,dark] - NOT IN ' +
    'THE RUNNER, and it cannot be: it serves the real route from `next start` on a clean build against a real ' +
    'database, which is the point of it (a harness frame mounts the page with fixtures and a shimmed router, so it ' +
    'can show a page the build does not serve). RENAMED from real-route.mjs on 2026-12-19 because it was a check ' +
    'named outside the pattern the manifest walks: it existed, nothing invoked it, and the manifest could not see it ' +
    '- a naming convention deciding what gets audited. render.mjs records the absence in its provenance as ' +
    '"not called by any gate", which is a note, not an audit.',
  'apps/web/scripts/check-populations.mjs':
    'node scripts/check-populations.mjs [--record <file>] [--only a,b] [--run-the-gates] [--timeout 300] - IT ' +
    "READS THE REGISTER'S RECORD, so it cannot be a row in the runner: a row in the runner would either run " +
    'beside the register with nothing to read or run the register again. It exists because a declaration and an ' +
    'emission are two different facts - check:x-scroll carried a regex for a sentence it only printed with ' +
    '--state and would have failed NO POPULATION SENTENCE the first time anyone ran it, which nobody had. It used ' +
    'to re-run every declared row after the register had already run 15 of them; it now reads the record and ' +
    'runs only the six declared rows that are not steps of check:all. Invoked as `npm run check:manifest -- ' +
    '--populations` at push time.',
  'apps/web/harness/check-frame-pairs.mjs':
    'node harness/check-frame-pairs.mjs --shoot --dir /tmp/frame-pairs - NOT IN THE RUNNER: it shoots two frames ' +
    'per pair through render.mjs (35 seconds for two pairs) and compares their bytes. It answers a question no ' +
    "source reading can - did this change anything on screen - and it is the instrument that found the POS lane's " +
    'dropped calc() as a byte-identical frame. Declared rather than wired because a gate in check:all that renders ' +
    'four times would add a minute to every run; the pack build is where it belongs, and the command is here for ' +
    'whoever wires it there.',
  // A check that cannot run in the runner goes here with the command a person types and the reason.
  'apps/web/harness/check-line-elements.mjs':
    'node harness/check-line-elements.mjs --token <access_token> --csrf <csrf_token> [--port 3100] - it reads the ' +
    'RENDERED cart line from the LIVE app at 390 and 1440, because the frames the council reads come from the live ' +
    'app and the same instrument has to verify the fix, so it needs postgres, the API and the web server up with a ' +
    'seeded sale, and it takes an access token and a CSRF token on the command line. A gate that needs a credential ' +
    'is not a gate; until the harness can mint its own session this is a manual check with a written command. It ' +
    'may not be deleted: set D shipped a cart line with a stepper and a money line and no name, no remove control ' +
    'and no flags, and no assertion noticed.',
  // A CHECK FILE WITH NO NPM SCRIPT IS INVISIBLE TO EVERY OTHER LIST IN THIS FILE, which is the worst of the
  // three states: an unaccounted gate at least prints a red, and this one printed nothing. Found by comparing
  // check-*.mjs against package.json by hand on 2026-12-19, not by this manifest noticing it.
  // NOT NAMED check-*, so this manifest could not see either of these even if it wanted to - the pattern is
  // check-*.mjs. Both are checks that need something a runner does not have, and both get a written command
  // here so the next person does not have to read the file to find out what it wants.
  'apps/web/harness/shelf-csv-download.mjs':
    'node harness/shelf-csv-download.mjs - it downloads the rejected-rows CSV through a real browser and ' +
    'asserts the file that comes out, which is a different claim from the handler producing the right bytes. ' +
    'It needs the live app on 127.0.0.1:3100 with the API behind it and a seeded import, so it cannot run in ' +
    'the runner. A tool with no written command is invisible; a check with no written command is the state ' +
    'check-settings-scope was in before 2026-12-19.',
  'apps/web/scripts/frames-stamp.mjs':
    'node scripts/frames-stamp.mjs <pack-dir> - it stamps a finished pack frames with their provenance and ' +
    'refuses a set in which two frames that should differ are the same picture. It takes a pack directory, so ' +
    'it needs an argument rather than a row. The CODE it calls is asserted in the suite by ' +
    'check:frames-provenance against committed fixtures, so the rule does not depend on a pack existing.',
  'apps/web/harness/check-settings-scope.mjs':
    'node harness/check-settings-scope.mjs [--plant] [--width 1440] - for all six roles it asserts that ' +
    '/settings shows the pharmacy section only to an owner and /my-settings shows the person section to ' +
    'everyone, with the system section ABSENT rather than hidden or disabled, and its --plant puts a system ' +
    'heading into a cashier page and requires the gate to catch it. It needs postgres, the API and the web ' +
    'server on http://127.0.0.1:3100 with six seeded role accounts (admin, scope_manager, scope_pharmacist, ' +
    'scope_cashier, scope_viewer, scope_data_entry), and it logs each one in, so it needs credentials the ' +
    'runner cannot mint - the same reason check-line-elements is here. A gate that needs a live stack and a ' +
    'credential is not a gate. NOT MEASURED on 2026-12-19: nothing listens on 3100, and in the clone this ' +
    'was read in node_modules carries 18 entries with no .pnpm directory and no ws, so the script throws ' +
    'MODULE_NOT_FOUND at its require("ws") before it reaches a single assertion. That is a fact about that ' +
    'clone, not yet about the tree. It may not be deleted: /settings gated at settings.view and /my-settings ' +
    'open to every role is a permission boundary, and a screenshot is not an assertion.',
};

const checkFiles = [];
for (const dir of CHECK_DIRS) {
  let entries = [];
  try {
    entries = readdirSync(join(ROOT, dir));
  } catch {
    continue;
  }
  for (const name of entries) {
    if (/^check-.*\.mjs$/.test(name)) checkFiles.push(`${dir}/${name}`);
  }
}
if (checkFiles.length === 0) {
  console.log(
    'FAIL: the manifest read no check script at all - a list of nothing agrees with a list of nothing',
  );
  process.exit(1);
}
// A plant for the guard itself: a file that is in neither list must be caught. --plant adds one.
const PLANT = process.argv.includes('--plant');
if (PLANT) {
  checkFiles.push('apps/web/harness/check-planted-orphan.mjs');
  // Two more, for the root-and-CI population added on 21 Dec 2026. One is a root script that a CI step really
  // runs and must be accounted for; the other is a root script no CI step names and must stay unaccounted.
  // Without the second, widening the population would quietly absorb orphans - a walker that reads root
  // scripts and cannot tell a script CI runs from a name is the same gate problem one level up.
  checkFiles.push('tools/design-rules/check-planted-root-run.mjs');
  checkFiles.push('tools/design-rules/check-planted-root-unrun.mjs');
  rootScripts['check:planted-root-run'] = 'node tools/design-rules/check-planted-root-run.mjs';
  rootScripts['check:planted-root-unrun'] = 'node tools/design-rules/check-planted-root-unrun.mjs';
  ciText += '\n      - run: pnpm check:planted-root-run\n';
}

const scriptFor = (file) => {
  const base = file.split('/').pop();
  return (
    Object.entries(scripts).find(([, command]) => String(command).includes(base))?.[0] ??
    Object.entries(rootScripts).find(([, command]) => String(command).includes(base))?.[0] ??
    null
  );
};
// A WRAPPER GATE INVOKES ITS MEMBERS, AND THE MANIFEST HAS TO READ THE SAME DECLARATION THE WRAPPER
// RUNS. apps/web/scripts/check-rescued-guards.mjs runs 28 recovered guard scripts from one registered
// gate; the manifest only knew about the GATES array, so all 28 read as "a check invoked by nothing" and
// the gate arrived red. The list lives in tools/design-rules/rescued-guards.json - one declaration, two
// consumers - so a suite added there is accounted for in both places without a second sentence to drift.
const rescuedScripts = new Set(
  JSON.parse(readFileSync(join(HERE, 'rescued-guards.json'), 'utf8')).map((suite) => suite.script),
);
const invoked = [];
const manual = [];
const byCi = [];
const unaccounted = [];
for (const file of checkFiles) {
  const script = scriptFor(file);
  if (script && gated.includes(script)) invoked.push(file);
  else if (rescuedScripts.has(file)) invoked.push(file);
  else if (declaredManual[file]) manual.push(file);
  else if (script && rootScripts[script] && ciRuns(script)) byCi.push({ file, script });
  else unaccounted.push({ file, script });
}
console.log(
  `gate-manifest population: ${checkFiles.length} check file(s), ${invoked.length} invoked by a gate, ${byCi.length} invoked by a CI step, ${manual.length} declared manual, ${unaccounted.length} unaccounted`,
);
for (const file of manual) console.log(`  manual: ${file} - ${declaredManual[file]}`);
for (const { file, script } of byCi)
  console.log(
    `  by CI: ${file} - the CI workflow runs \`${script}\` (root package.json: ${rootScripts[script]})`,
  );
if (PLANT) {
  const caught = unaccounted.some((u) => u.file.endsWith('check-planted-orphan.mjs'));
  const rootSeen = byCi.some((u) => u.file.endsWith('check-planted-root-run.mjs'));
  const unrunStays = unaccounted.some((u) => u.file.endsWith('check-planted-root-unrun.mjs'));
  console.log(`self-test: planted orphan ${caught ? 'CAUGHT' : 'NOT CAUGHT'}`);
  console.log(`self-test: planted root-invoked check ${rootSeen ? 'SEEN' : 'NOT SEEN'}`);
  console.log(
    `self-test: planted root script no CI step runs ${unrunStays ? 'STILL UNACCOUNTED' : 'WRONGLY ACCOUNTED'}`,
  );
  process.exit(caught && rootSeen && unrunStays ? 0 : 1);
}

const missingScript = gated.filter((name) => !scripts[name]);
const checkScripts = Object.keys(scripts).filter((name) => name.startsWith('check:'));
const undeclared = checkScripts.filter((name) => !gated.includes(name) && !NOT_IN_RUNNER[name]);
const notInRunnerNames = Object.keys(NOT_IN_RUNNER);
const staleDeclarations = notInRunnerNames.filter((name) => gated.includes(name));

console.log(
  `gate-manifest: ${gated.length} gates in the runner, ${checkScripts.length} check:* scripts, ${Object.keys(NOT_IN_RUNNER).length} declared outside the runner`,
);
for (const [name, why] of Object.entries(NOT_IN_RUNNER)) {
  if (gated.includes(name)) continue;
  console.log(`  outside the runner: ${name} - ${why}`);
}

// THE PLANT AUDIT. A gate that cannot fail is worse than no gate: it converts an absence of evidence into
// a number that looks like evidence. Every gate declares the planted failure that should make it red, or
// says UNPROVEN - and UNPROVEN is printed here, in the runner's own output, rather than left looking green.
const AUDIT = join(ROOT, 'tools/design-rules/plant-audit.json');
let audit = {};
try {
  audit = JSON.parse(readFileSync(AUDIT, 'utf8'));
} catch {
  console.log('gate-manifest: no plant-audit.json - every gate is unproven until one exists');
}
const unaudited = gated.filter((name) => !(name in audit));
const unproven = gated.filter((name) => (audit[name]?.plant ?? 'UNPROVEN').startsWith('UNPROVEN'));
if (Object.keys(audit).length > 0) {
  console.log(
    `\nplant audit: ${gated.length} gates, ${gated.length - unproven.length} with a plant or a proven failure mode, ${unproven.length} UNPROVEN`,
  );
  if (unproven.length > 0) console.log(`  UNPROVEN: ${unproven.join(', ')}`);
}

// A PLANT ENTRY IS PROSE, AND PROSE CAN CLAIM A TEST THAT WAS NEVER RUN. The manifest proves the gate
// exists and the plant proves it can fail; nothing proved the plant itself happened. An entry now counts as
// in measured form only when it names the command that was run AND the exit code that was observed. The
// entries written before this rule are not re-measured here - that is a hundred gates' worth of work, not a
// patch - so they are named in a ratchet whose number may only fall: a new gate must arrive in measured
// form, and an old entry leaves the ratchet the moment it names a command and an exit code.
const COMMAND = /(node |npm run |npx |pwsh |gh |uv )/;
const OBSERVED = /(exits? (code )?[1-9]|exit(s|ed)? [1-9]|EXIT=[1-9]|exit code [1-9])/i;
const measured = (entry) => COMMAND.test(entry?.plant ?? '') && OBSERVED.test(entry?.plant ?? '');
const UNMEASURED = join(ROOT, 'tools/design-rules/plant-audit-unmeasured.json');
let unmeasuredRatchet = [];
try {
  unmeasuredRatchet = JSON.parse(readFileSync(UNMEASURED, 'utf8')).gates ?? [];
} catch {
  unmeasuredRatchet = [];
}
const ratchet = new Set(unmeasuredRatchet);
const audited = gated.filter(
  (name) => name in audit && !(audit[name]?.plant ?? '').startsWith('UNPROVEN'),
);
const inForm = audited.filter((name) => measured(audit[name]));
const notInForm = audited.filter((name) => !measured(audit[name]));
const newOffenders = notInForm.filter((name) => !ratchet.has(name));
const staleRatchet = unmeasuredRatchet.filter((name) => !notInForm.includes(name));
// A DISCREPANCY BETWEEN THE RATCHET AND THE TREE IS ITS OWN FINDING. A ceiling of 102 printed beside a
// measured 103 is the shape that lets a ratchet drift: the number on the line is not the number the gate
// counted, and the difference is exactly one entry nobody will look for.
const ratchetDrift = ratchet.size - notInForm.length;
console.log(
  `plant entries: ${audited.length} audited, ${inForm.length} name a command and an observed exit code, ` +
    `${notInForm.length} not yet in that form (ratchet ceiling ${unmeasuredRatchet.length})`,
);

// THE PLANT AND THE REGISTER MUST RUN THE SAME COMMAND. The manifest proves the gate exists and the plant
// entry proves it can fail - but a plant measured with a different invocation proves a different gate. On
// 23 Dec 2026 two gates passed every standalone proof and were red inside the runner: check:statehierarchy
// was planted and proved WITH --ratchet while the runner ran it without, so the runner failed on the one
// inversion the ratchet records; check:enum-in-dom resolved its walk root from the current directory, so it
// walked apps/web/apps/web/src from the register's working directory. The first of those is visible in the
// two command strings; the second is not, which is why check:gate-subjects exists as well. This compares
// what can be compared: the script each side runs, and whether every flag the runner passes is named in the
// plant entry.
const scriptPathOf = (command) => {
  const match = /([\w./-]+\.mjs)/.exec(command ?? '');
  return match ? match[1].replace(/^(\.\.\/)+/, '') : null;
};
const scriptMismatch = [];
const flagGap = [];
const plantExtra = [];
for (const name of gated) {
  const entry = audit[name];
  if (!entry?.script) continue;
  const runner = scripts[name] ?? '';
  // THE REGISTER RUNS FROM apps/web, so a bare `scripts/x.mjs` in its npm script is `apps/web/scripts/x.mjs`.
  // Resolved to the repository, both sides name one file and the comparison is about the invocation, not
  // about how the path was spelled.
  const rawRunnerScript = scriptPathOf(runner);
  // RESOLVED BY EXISTENCE, NOT BY SPELLING. `scripts/check-versions.mjs` exists at the repository root and
  // `scripts/check-rescued-guards.mjs` exists under apps/web, so a prefix rule guessed wrong in both
  // directions. Each side's path is resolved against the directory that side runs from (the register runs
  // from apps/web, plant entries are recorded from the repository root) and the first that exists wins.
  const resolveSide = (path, from) => {
    if (!path) return path;
    for (const base of from === 'web' ? ['apps/web', ''] : ['', 'apps/web']) {
      const candidate = base ? `${base}/${path}` : path;
      if (existsSync(join(ROOT, candidate))) return candidate;
    }
    return path;
  };
  const runnerScript = resolveSide(rawRunnerScript, 'web');
  const rawPlantScript = scriptPathOf(entry.script);
  const plantScript = resolveSide(rawPlantScript, 'root');
  if (runnerScript && plantScript && runnerScript !== plantScript)
    scriptMismatch.push({ name, runner, plant: entry.script });
  const flags = runner.match(/--[a-z-]+/g) ?? [];
  const named = `${entry.script} ${entry.plant ?? ''}`;
  const gap = flags.filter((flag) => !named.includes(flag));
  if (gap.length > 0) flagGap.push({ name, gap: gap.join(', '), runner, plant: entry.script });
  // AND THE OTHER DIRECTION, WHICH IS THE ONE THAT ACTUALLY BIT. check:statehierarchy was PLANTED with
  // --ratchet while the register ran it without, so the plant proved a rule with no recorded debt and the
  // register failed on the debt. A plant-only mode (--plant, --self-test, --write-ratchet, a width or a page
  // list) proves the gate by making it fail on purpose; a MEASUREMENT flag passed only by the plant proves a
  // different gate. Those are named here so the difference is a list rather than a guess.
  const PLANT_MODES = new Set([
    '--plant',
    '--self-test',
    '--write-baseline',
    '--write-ratchet',
    '--update',
    '--list',
    '--list-unreadable',
    '--inventory',
    '--only',
    '--root',
    '--widths',
    '--pages',
    '--sample',
    '--themes',
    '--json',
    '--debug',
  ]);
  // A USAGE STRING IS NOT AN INVOCATION. `node harness/check-pos-round1.mjs [--cart 1] [--widths ...]` records
  // the options in brackets because they are optional; reading them as flags the plant passed would report a
  // difference that does not exist. Bracketed segments are removed before the flags are read.
  const plantCommand = entry.script.replace(/\[[^\]]*\]/g, '');
  const plantFlags = (plantCommand.match(/--[a-z-]+/g) ?? []).filter(
    (flag) => !flags.includes(flag) && !PLANT_MODES.has(flag),
  );
  if (plantFlags.length > 0)
    plantExtra.push({ name, flags: plantFlags.join(', '), runner, plant: entry.script });
}
console.log(
  `plant commands: ${gated.length} gate(s), ${scriptMismatch.length} running a different script than the register, ${flagGap.length} where the register passes a flag the plant does not name, ${plantExtra.length} where the plant passes a measurement flag the register does not`,
);

// THE SECOND COPY OF THE LIST, CHECKED AGAINST THE FIRST. ci.yml keeps its own array of gate names, and a
// list written down twice drifts: measured on 23 Dec 2026 it ran 49 gates, three of which are not in the
// runner at all, while 65 of the runner's 111 gates ran on no machine. That gap is the open todo, so it is a
// ratchet whose number may only fall rather than a wall; the drift is a defect and fails.
// EVERY LOOP, NOT THE FIRST ONE. This read the first `declared=(` block in ci.yml and nothing else, so the
// design-gates loop twelve lines further down - the one that runs check:money, check:contrast, check:format
// and check:tables - was invisible to it, and every gate in it was reported as running on no machine. The
// register then printed 66 of 113 while the tree ran 23 of those 66. A count whose population is one array
// out of several is the same defect as a scan whose population is one directory out of several: not a lie,
// a truth about a smaller thing than the reader assumes. Both forms are read now, the multi-line array and
// the one written on the same line as `declared=(`.
// EVERY WORKFLOW, NOT ci.yml ALONE. On 2026-12-25 the static register subset was removed from ci.yml so that
// design-gates.yml owns the register - one owner per check - and this counter immediately reported 105 of 113
// gates running on no machine and 4 of them proven able to fail, against a floor of 57. No gate had lost its
// machine: the file this counter read had stopped naming them, and the one workflow that does name the
// register (design-gates.yml, via `check:register`) was outside its population. A counter whose population is
// one file out of a directory is the same defect as one whose population is one array out of a file.
const WORKFLOW_FILES = (() => {
  try {
    return readdirSync(join(ROOT, '.github/workflows'))
      .filter((f) => /\.ya?ml$/.test(f))
      .sort()
      .map((f) => join(ROOT, '.github/workflows', f));
  } catch {
    return [];
  }
})();
const CI_ARRAY = (() => {
  try {
    const yml = WORKFLOW_FILES.map((f) => readFileSync(f, 'utf8')).join('\n');
    const names = [];
    // A ')' INSIDE A COMMENT CLOSES A NON-GREEDY MATCH, and that is how eight gates I had just wired
    // were still reported as running nowhere: the comment above the array said "(24 Dec)" and the
    // parse ended there. The array closes on a line of its own, so that is what is matched first; the
    // single-line form is the fallback.
    // A NAME IS NOT PUNCTUATION, HERE TOO. The array scan read `check:all:` - a colon at the end of a clause
    // in a comment that the non-greedy array match had swallowed - and `check::`, and reported both as "in CI
    // and not in the runner": two gates invented by a tokenizer, on the same night this counter was twice
    // wrong about its own population. A name ends in a letter or a digit and has something after `check:`.
    const clean = (raw) => raw.replace(/:+$/, '');
    const arrays = yml.matchAll(/declared=\(([\s\S]*?)\n\s*\)/g);
    for (const block of arrays) {
      // COMMENTS INSIDE THE ARRAY ARE NOT MEMBERS OF IT. The `declared=(...)` block in ci.yml carries the
      // explanation of what it excludes, and the array match swallows those comment lines: on 28 Dec 2026
      // "Excluded on purpose, and named rather than silently skipped: check:api-tests, check:web-tests,
      // check:body-attr, check:licence-activation and check:upgrade-path need python or a database" put all
      // five into CI_ARRAY, which this counter treats as "a machine runs it". Five gates that no workflow
      // runs and no script calls were therefore reported as running, and none of them ever appeared in the
      // run-nowhere list. The direct-call scan below already skipped comments for exactly this reason; the
      // array scan did not.
      const body = block[1]
        .split('\n')
        .map((line) => {
          const at = /(^|\s)#/.exec(line);
          return at ? line.slice(0, at.index) : line;
        })
        .join('\n');
      for (const name of body.matchAll(/check:[a-z0-9][a-z0-9:_-]*[a-z0-9]/g)) {
        const gate = clean(name[0]);
        if (!names.includes(gate)) names.push(gate);
      }
    }
    // AND EVERY GATE A STEP CALLS DIRECTLY. A gate can run without being in any array: `pnpm run
    // check:i18n` and `npm run check:register` are single lines in their own steps, and five gates
    // reach a machine that way. The arrays alone would still have called those five unrun - the same
    // defect one form further out. Comments are skipped, because a gate named in a comment explaining
    // why it is NOT run is not a gate that runs.
    for (const line of yml.split('\n')) {
      if (/^\s*#/.test(line)) continue;
      for (const call of line.matchAll(/(?:pnpm|npm)\s+(?:run\s+)?(check:[a-z0-9:_-]+)/g)) {
        if (!names.includes(call[1])) names.push(call[1]);
      }
    }
    // AND A GATE A STEP CALLS BY ITS BARE SCRIPT NAME. `pnpm lint`, `pnpm test` and `pnpm typecheck` name
    // three register gates without the `check:` prefix, so every reader above missed them and all three sat
    // in the run-nowhere list while the JS job ran them on every push. A bare name counts only when it is a
    // gate the register knows - `pnpm install` and `pnpm build` are steps, not gates, and must not become
    // gates by being seen here.
    const gateNames = new Set(gated);
    for (const line of yml.split('\n')) {
      if (/^\s*#/.test(line)) continue;
      for (const call of line.matchAll(/(?:pnpm|npm)\s+(?:run\s+(?:-s\s+)?)?([a-z][\w:-]*)/g)) {
        const name = call[1];
        if (gateNames.has(name) && !names.includes(name)) names.push(name);
      }
    }
    // AND A GATE A STEP REACHES BY ITS SCRIPT PATH. `node scripts/check-x.mjs` names no gate, so the two
    // lines in this file that call one that way were invisible - the fourth form to hide a running gate.
    // The path is mapped back through package.json, where the gate's name and its script are the same row.
    const byScript = (() => {
      try {
        const scripts = JSON.parse(readFileSync(PKG, 'utf8')).scripts ?? {};
        const map = new Map();
        for (const [name, command] of Object.entries(scripts)) {
          if (!name.startsWith('check:')) continue;
          for (const path of String(command).matchAll(/([\w./-]*check-[\w-]+\.mjs)/g)) {
            // BY BASENAME, because the same script is written `../../tools/design-rules/check-x.mjs`
            // in package.json and `tools/design-rules/check-x.mjs` in a workflow step, and a counter
            // that compares the strings misses the second form - the fifth way a running gate hides.
            map.set(path[1].split('/').pop(), name);
          }
        }
        return map;
      } catch {
        return new Map();
      }
    })();
    for (const line of yml.split('\n')) {
      if (/^\s*#/.test(line)) continue;
      for (const call of line.matchAll(/node\s+([\w./-]*check-[\w-]+\.mjs)/g)) {
        const gate = byScript.get(call[1].split('/').pop());
        if (gate && !names.includes(gate)) names.push(gate);
      }
    }
    return names.length > 0 ? names : null;
  } catch {
    return null;
  }
})();
let ciRatchet = { ceiling: 0, gates: [] };
try {
  ciRatchet = JSON.parse(
    readFileSync(join(ROOT, 'tools/design-rules/gates-run-nowhere.json'), 'utf8'),
  );
} catch {
  ciRatchet = { ceiling: 0, gates: [] };
}
// A GATE THE STEP RUNS AND THE REGISTER DOES NOT IS NOT AUTOMATICALLY A DEFECT: check:announced-errors,
// check:hidden-overlay and check:populations are declared outside the runner with their reasons (the first
// two are not wired yet, the third reads the register's own record). What IS a defect is a name in neither
// place - a gate
// that runs on a machine and is written down nowhere the register can see.
const ciUnknown = CI_ARRAY
  ? CI_ARRAY.filter((name) => !gated.includes(name) && !(name in NOT_IN_RUNNER))
  : [];
// A GATE RUNS IF A MACHINE EXECUTES IT, WHATEVER NAMES IT. This was `!CI_ARRAY.includes(name)`, i.e.
// "the name does not appear as a token in ci.yml" - and the machine that runs most of this register does
// not name the gates at all: check:register reads check:all's chain and spawns each step as its own child
// process. So every gate whose only home was check:all was counted as running nowhere while the aggregates
// job ran it nightly. Measured 25 Dec 2026: three of them were checked against the register's own log from
// run 51675181525 and all three had printed their verdict inside it - check:pack-verifier's
// "self-test: 5 of 5 arms", check:tabs' "tab strip: 27 measurement(s), 0 failure(s)", and check:overflow
// arriving in its argument-less form. The number below had been wrong in this direction seven times; this
// is the seventh fix and it is the first one that asks the machine instead of the YAML.
// WHAT A MACHINE ACTUALLY EXECUTES. Built here, before the counter, because the counter's whole question
// is "did a machine run this?" and the answer is not in the YAML: check:register spawns every step of
// check:all as its own child process, so a gate whose only home is check:all is executed whenever the
// register is. The set starts from the gates ci.yml names and closes over package.json: a script that calls
// another gate runs it, transitively.
// GATES ANOTHER WORKFLOW CERTIFIES, WHICH THIS FILE CANNOT SEE IN ITS OWN YAML. gate-image.yml triggers on
// push, builds the image and runs the API suite on the sha; its verdict goes to the ref api-gate-record,
// keyed by the sha it measured, and check:api-tests reads that record. So the gate DOES run on a machine -
// just not one whose steps name it - and the honest place to say that is a declaration carrying its
// evidence. Not the NOT_IN_RUNNER map, which is keyed to gates outside the register array and would flag
// this one stale; and not a sentence in a comment, which is exactly what cace13eb was written to stop
// counting as wiring.
const CERTIFIED_BY_WORKFLOW = {
  'check:api-tests':
    'gate-image.yml certifies it on the sha: run 52309804474 (event push) printed "api gate: COMPLETE - 217 of 217 chunks pass" and wrote gate-verdicts/b24f7450....green.txt to refs/heads/api-gate-record, the record this gate reads',
};

const machineRuns = (() => {
  let scripts = {};
  try {
    scripts = JSON.parse(readFileSync(join(ROOT, 'apps/web/package.json'), 'utf8')).scripts ?? {};
  } catch {
    scripts = {};
  }
  const set = new Set(CI_ARRAY ?? []);
  // A CERTIFIED GATE RUNS EVEN WHEN NO STEP NAMES IT.
  for (const [name] of Object.entries(CERTIFIED_BY_WORKFLOW)) set.add(name);
  const mentions = new Map();
  for (const [name, command] of Object.entries(scripts)) {
    const calls = new Set([...String(command).matchAll(/check:[a-z0-9:_-]+/g)].map((m) => m[0]));
    if (calls.size > 0) mentions.set(name, calls);
  }
  if (set.has('check:register') && mentions.has('check:all')) {
    for (const gate of mentions.get('check:all')) set.add(gate);
  }
  let grew = true;
  while (grew) {
    grew = false;
    for (const [name, called] of mentions) {
      if (!set.has(name)) continue;
      for (const gate of called) {
        if (!set.has(gate)) {
          set.add(gate);
          grew = true;
        }
      }
    }
  }
  return set;
})();
const runNowhere = CI_ARRAY ? gated.filter((name) => !machineRuns.has(name)) : [];
// THE RECONCILIATION, PRINTED. A count that falls for the seventh time needs the list of what moved and
// which parent was credited, or the next reader cannot tell a correction from a celebration.
const creditedThroughAStep = CI_ARRAY
  ? gated.filter((name) => !CI_ARRAY.includes(name) && machineRuns.has(name))
  : [];
// THE RECONCILIATION, PRINTED. A count that falls for the seventh time needs the list of what moved and
// which parent was credited, or the next reader cannot tell a correction from a celebration.
// Collected here and applied after `failed` exists: the block below prints before the counter is declared.
const canFailProblems = [];
// THE POPULATION PROOF. A number is only a fact if the counter can say it read everything that could mention a
// gate, so this section names its sources, prints the two difference lists, and says out loud that the count is
// a lower bound. It exists because this counter was wrong three times in one night in the same direction: it
// read the first `declared=(` array, then all arrays, then direct `pnpm run check:` calls. 66 -> 54 -> 49, and
// only one of those moves was work. A count that keeps finding more of its own population is not a measurement
// of the tree, it is a measurement of the instrument.
const populationProof = (() => {
  const ciText = (() => {
    try {
      return readFileSync(join(ROOT, '.github/workflows/ci.yml'), 'utf8');
    } catch {
      return '';
    }
  })();
  const pkgScripts = (() => {
    try {
      return JSON.parse(readFileSync(PKG, 'utf8')).scripts ?? {};
    } catch {
      return {};
    }
  })();
  const scriptNames = Object.keys(pkgScripts).filter((name) => name.startsWith('check:'));
  // A script that calls another gate runs it: check:all is sixty of them. The closure is one level in this
  // tree, and it is applied transitively anyway so a script calling a script calling a gate still counts.
  const runs = new Set(CI_ARRAY ?? []);
  const mentions = new Map();
  for (const [name, command] of Object.entries(pkgScripts)) {
    for (const call of String(command).matchAll(/check:[a-z0-9:_-]+/g)) {
      if (!mentions.has(name)) mentions.set(name, new Set());
      mentions.get(name).add(call[0]);
    }
  }
  let grew = true;
  while (grew) {
    grew = false;
    for (const [name, called] of mentions) {
      if (!runs.has(name)) continue;
      for (const gate of called) {
        if (!runs.has(gate)) {
          runs.add(gate);
          grew = true;
        }
      }
    }
  }
  // THE SELF-CHECK: every check:* mentioned on a non-comment line of ci.yml must be one this counter
  // reached. If one is not, the counter still has an unread form and the number is still a lower bound.
  const unread = [];
  for (const line of ciText.split('\n')) {
    if (/^\s*#/.test(line)) continue;
    // A NAME IN PROSE IS NOT AN INVOCATION. A line that echoes "3 declared NOT RUN in this job:
    // check:api-contract, check:api-types, check:coarse-frames" names three gates it does not run, and
    // counting those as unread forms would make the counter's own self-check lie in the safe direction -
    // which is the direction that never gets fixed. Only a line that invokes something counts.
    if (!/\b(?:pnpm|npm|node)\b/.test(line)) continue;
    for (const m of line.matchAll(/check:[a-z0-9:_-]+/g)) {
      if (!runs.has(m[0]) && !unread.includes(m[0])) unread.push(m[0]);
    }
  }
  const inRegister = new Set(gated);
  const scriptOutsideRegister = scriptNames.filter(
    (name) => !inRegister.has(name) && !(name in NOT_IN_RUNNER),
  );
  // The register's gates that NO source reaches: the ones that genuinely run on no machine. They are named
  // one by one rather than summarised, because "49" is a number and a list of 49 is a work queue.
  const listedButNeverMentioned = gated.filter((name) => !runs.has(name));
  return {
    sources: [
      `every declared=(...) array in every workflow under .github/workflows (${(CI_ARRAY ?? []).length} name(s))`,
      'every direct pnpm/npm check:* call in a non-comment line of those files,',
      `every check:* script in apps/web/package.json (${scriptNames.length}), followed through the scripts that call them`,
    ],
    runs,
    scriptOutsideRegister,
    listedButNeverMentioned,
    unread,
  };
})();
console.log('\npopulation proof - what this counter read:');
for (const source of populationProof.sources) console.log(`  - ${source}`);
console.log(
  `  register: ${gated.length} gate(s); reached by one of those sources: ${gated.filter((n) => populationProof.runs.has(n)).length}`,
);
if (populationProof.listedButNeverMentioned.length > 0) {
  console.log(
    `  register gates NOT mentioned by any source (${populationProof.listedButNeverMentioned.length}): ${populationProof.listedButNeverMentioned.join(', ')}`,
  );
}
if (populationProof.scriptOutsideRegister.length > 0) {
  console.log(
    `  check:* scripts outside the register (${populationProof.scriptOutsideRegister.length}): ${populationProof.scriptOutsideRegister.join(', ')}`,
  );
}
console.log(
  populationProof.unread.length === 0
    ? '  every form this file uses is read: declared arrays, direct pnpm/npm calls, node <script> paths, and the package.json closure. The number below is a count, not a lower bound.'
    : `  STILL UNREAD (${populationProof.unread.length}): ${populationProof.unread.join(', ')} - the number below is a lower bound until these are read.`,
);
console.log(
  '  THIS NUMBER IS A LOWER BOUND: it is what these sources can see, and this counter has been wrong in the same direction three times in one night (the first declared=() array, then all arrays, then direct calls). Read it as "at least N run on no machine", never as a fact.',
);
// THE SET COMPARISON, WHICH IS WHAT CERTIFIES THE POPULATION. Six times in one night the count moved
// because the parse was wrong - a first array, then all arrays, then direct calls, then script paths,
// then relative paths, then a ')' inside a comment. Every fix was a more careful regex, and a more
// careful regex is still a regex. So the population is now certified by a comparison that cannot
// truncate: every gate name in the tree has one shape, `check:` plus lowercase and hyphens, and the
// question is a set question in both directions.
//
//   R: every gate the register declares.
//   F: every gate-shaped token that appears ANYWHERE in ci.yml and in package.json - comments, arrays,
//      prose, script bodies, all of it.
//
// R \ F names a gate the register lists and no file mentions: a typo, or a gate that exists only in
// the register. F \ (R plus the declared allowlist) names a gate a file mentions that the register
// does not know about. Both are printed with every name and both fail.
const tokenScan = (() => {
  const ci = (() => {
    try {
      return readFileSync(join(ROOT, '.github/workflows/ci.yml'), 'utf8');
    } catch {
      return '';
    }
  })();
  const pkgText = (() => {
    try {
      return readFileSync(PKG, 'utf8');
    } catch {
      return '';
    }
  })();
  // A COLON IS PUNCTUATION, NOT PART OF A NAME. The scan used to take `check:[a-z0-9:_-]+` as written, so the
  // sentence "steps of check:all: they have no other machine" produced the token `check:all:` and this arm
  // reported "MENTIONED BY A FILE, NOT IN THE REGISTER (1): check:all:" - a gate the register does not know
  // about, invented by a colon at the end of a clause. Measured 25 Dec 2026 on run 51700477548, where it was
  // one of the register's ten reds. A trailing colon is stripped now; the same sentence can be written with a
  // colon and the counter still reads a name.
  // A NAME IS NOT PUNCTUATION. Two things were read as gates by this scan: `check:all:` - the colon at the end
  // of a clause in a comment - and `check::`, which is what is left when a bare `check:` is followed by a colon.
  // Both were reported as "in CI and not in the runner", which is a defect invented by a tokenizer. A name now
  // has to end in a letter or digit and have something after `check:`.
  const tokens = new Set();
  for (const text of [ci, pkgText]) {
    for (const m of text.matchAll(/check:[a-z0-9][a-z0-9:_-]*[a-z0-9]/g)) tokens.add(m[0]);
  }
  // NAMES A FILE MENTIONS WITHOUT RUNNING THEM. Short, explicit, and each with its reason - this list
  // is the price of scanning prose instead of parsing structure, and it is cheaper to audit than a
  // regex that tries to tell a comment from a command.
  const MENTIONED_NOT_A_GATE = {
    'check:api-contract':
      'named in the step that explains why it runs in the API job instead of this one',
    'check:api-types': 'named in the same explanation; it exits 78 there for want of mypy',
    'check:coarse-frames': 'named in the same explanation; it needs a rendered pack',
    'check:all': 'the aggregate, named wherever the reason for not using it is written',
    'check:icons:update': 'a write mode, named beside the gate it updates',
    'check:text:plant': 'a plant mode, named beside the gate it proves',
  };
  const register = new Set(gated);
  // `lint`, `test` and `typecheck` are in the register but are not `check:` names: they are npm
  // scripts, and the register's own header says so. They are checked by the script-existence arm.
  const missing = gated.filter((name) => name.startsWith('check:') && !tokens.has(name));
  const unknown = [...tokens].filter(
    (name) => !register.has(name) && !(name in MENTIONED_NOT_A_GATE) && !(name in NOT_IN_RUNNER),
  );
  return { tokens, missing, unknown };
})();
console.log(
  `\nset comparison: ${tokenScan.tokens.size} gate-shaped token(s) in ci.yml and package.json; ` +
    `register ${gated.length}`,
);
if (tokenScan.missing.length > 0) {
  canFailProblems.push('');
  console.log(
    `  IN THE REGISTER, MENTIONED BY NO FILE (${tokenScan.missing.length}): ${tokenScan.missing.join(', ')}`,
  );
  console.log(
    '  A gate no file mentions is a typo or a ghost. One of the two, and both are findings.',
  );
}
if (tokenScan.unknown.length > 0) {
  canFailProblems.push('');
  console.log(
    `  MENTIONED BY A FILE, NOT IN THE REGISTER (${tokenScan.unknown.length}): ${tokenScan.unknown.join(', ')}`,
  );
  console.log(
    '  A gate the register does not know about is outside every count it prints. Add it, or add it to MENTIONED_NOT_A_GATE with its reason.',
  );
}
if (tokenScan.missing.length === 0 && tokenScan.unknown.length === 0) {
  console.log(
    '  both directions agree: every gate the register lists is named in a file, and every name a file uses is a gate the register knows.',
  );
}

if (CI_ARRAY) {
  console.log(
    `\nCI step: ${CI_ARRAY.length} gate(s) named, ${CI_ARRAY.length - ciUnknown.length} of them in the runner; ` +
      `${runNowhere.length} of the runner's ${gated.length} run on no machine (ceiling ${ciRatchet.ceiling ?? 0})`,
  );
  console.log(`  run on no machine (${runNowhere.length}): ${runNowhere.join(', ')}`);
  if (creditedThroughAStep.length > 0) {
    console.log(
      `  credited through a step rather than a workflow token (${creditedThroughAStep.length}): ` +
        `${creditedThroughAStep.join(', ')} - check:register spawns every step of check:all, so these run ` +
        'whenever the aggregates job runs, and the counter now asks the machine instead of the YAML.',
    );
  }
  if (ciUnknown.length > 0) console.log(`  in CI and not in the runner: ${ciUnknown.join(', ')}`);
  // PRINTED, WITH THE EVIDENCE, so the reader can check the credit rather than take it.
  for (const [name, why] of Object.entries(CERTIFIED_BY_WORKFLOW)) {
    console.log(`  certified by another workflow: ${name} - ${why}`);
  }

  // WHAT THE OTHER 47 ARE WORTH. The line above says how much of the register no machine runs; this one says
  // how many of the gates that DO run have been shown able to fail. A gate that runs and cannot fail is the
  // register-header defect at scale - counted as present, never able to speak - so the two numbers belong
  // together, and the second is the one that says whether the first is the only problem left.
  let canFail = { proven_red: [], proven_running_floor: 0, unproven_running_ceiling: 0 };
  try {
    canFail = JSON.parse(
      readFileSync(join(ROOT, 'tools/design-rules/gates-can-fail.json'), 'utf8'),
    );
  } catch {
    canFail = { proven_red: [], proven_running_floor: 0, unproven_running_ceiling: 0 };
  }
  const running = gated.filter((name) => !runNowhere.includes(name));
  const provenRunning = running.filter((name) => canFail.proven_red.includes(name));
  // THE THIRD STATE COUNTS, AND IT COUNTS ON THE CEILING SIDE. A gate that runs, declines to judge and
  // says NOT MEASURED is not proven and it is not green: counting it as either is how a register reports a
  // gate as present while it is measuring a fallback, which is the defect check:font-legibility was fixed
  // for. It is named separately so the reader can see how much of the ceiling is "did not judge" rather
  // than "never shown able to fail".
  const notMeasured = running.filter((name) => (canFail.not_measured ?? []).includes(name));
  const unprovenRunning = running.length - provenRunning.length - notMeasured.length;
  const both = provenRunning.filter((name) => notMeasured.includes(name));
  console.log(
    `  of the ${running.length} that run on some machine: ${provenRunning.length} proven able to fail, ` +
      `${notMeasured.length} report NOT MEASURED where they run, ${unprovenRunning} neither ` +
      `(proven floor ${canFail.proven_running_floor ?? 0}, unproven ceiling ${
        canFail.unproven_running_ceiling ?? 0
      })`,
  );
  if (both.length > 0) {
    canFailProblems.push(
      `\nA gate is listed as both proven and not-measured: ${both.join(', ')}. It cannot be both; the register would be counting it twice, once in the floor and once in the ceiling.`,
    );
  }
  if (provenRunning.length < (canFail.proven_running_floor ?? 0)) {
    canFailProblems.push(
      `\nFewer gates are proven able to fail than the register recorded: ${provenRunning.length} against ${canFail.proven_running_floor}. A proof does not expire; if a gate can no longer be made to fail, that is the finding.`,
    );
  }
  // THE ARM MUST NAME ITS SUBJECTS. A ceiling breach that prints a number and no list tells the reader
  // that something is wrong and refuses to say what - the same defect as a gate that prints a verdict and
  // no evidence. The names are the work: each one is a gate that runs on a machine and has never been
  // shown able to say no, and the only useful report of a breach is the list you have to get through.
  const unprovenNames = running.filter(
    (name) => !provenRunning.includes(name) && !notMeasured.includes(name),
  );
  if (unprovenRunning > (canFail.unproven_running_ceiling ?? 0)) {
    canFailProblems.push(
      `\nMore gates run without ever being shown able to fail: ${unprovenRunning} against a ceiling of ${canFail.unproven_running_ceiling}. Plant a violation inside the gate's subject, or record why it cannot be planted.\n` +
        `  the ${unprovenNames.length} unproven gate(s), each of which runs and has never said no: ${unprovenNames.join(', ')}`,
    );
  }
}

let failed = 0;
if (canFailProblems.length > 0) {
  failed = 1;
  for (const problem of canFailProblems) console.log(problem);
}
if (ciUnknown.length > 0) {
  failed = 1;
  console.log(
    '\nFAIL  the CI step names a gate the runner does not have. A gate that runs on a machine but not in the register is outside every count the register prints; wire it, drop it from the step, or declare it outside the runner in NOT_IN_RUNNER with its reason.',
  );
}
if (CI_ARRAY && runNowhere.length > (ciRatchet.ceiling ?? 0)) {
  failed = 1;
  console.log(
    `\nMore of the register runs on no machine than the ceiling allows: ${runNowhere.length} against ${ciRatchet.ceiling}. Add the gate to the CI step, or raise the ceiling in the same commit with the reason.`,
  );
}
if (scriptMismatch.length > 0) {
  failed = 1;
  console.log('\nA plant entry names a different script than the runner runs:');
  for (const m of scriptMismatch)
    console.log(`  ${m.name}\n    register: ${m.runner}\n    plant:    ${m.plant}`);
  console.log(
    'A plant measured with another invocation proves another gate. Make them the same command.',
  );
}
if (flagGap.length > 0) {
  failed = 1;
  console.log('\nThe register passes a flag the plant entry does not name:');
  for (const f of flagGap)
    console.log(`  ${f.name} passes ${f.gap}\n    register: ${f.runner}\n    plant:    ${f.plant}`);
  console.log(
    'A flag can change what the gate measures: --ratchet turns a red rule into recorded debt, and a plant that never passed it proves a different gate.',
  );
}
if (plantExtra.length > 0) {
  failed = 1;
  console.log('\nA plant entry passes a measurement flag the register does not:');
  for (const f of plantExtra)
    console.log(
      `  ${f.name} plants with ${f.flags}\n    register: ${f.runner}\n    plant:    ${f.plant}`,
    );
  console.log(
    'A plant-only mode is how a gate is proved; a measurement flag passed only by the plant means the plant measured a different invocation than the register performs.',
  );
}
if (gateDuplicates.length > 0) {
  failed = 1;
  console.log(`\nA gate is listed twice in the runner: ${gateDuplicates.join(', ')}`);
  console.log(
    'It runs twice, and every count over the runner is one too high per duplicate. Keep one row.',
  );
}
if (newOffenders.length > 0) {
  failed = 1;
  console.log(
    `\nA plant entry names neither the command that was run nor an observed exit code: ${newOffenders.join(', ')}`,
  );
  console.log(
    'An entry that is prose is a claim; an entry with a command and an exit code is evidence. Add both, or the gate arrives with an untested premise.',
  );
}
if (ratchetDrift !== 0) {
  failed = 1;
  console.log(
    `\nThe plant ratchet and the tree disagree: ceiling ${ratchet.size}, measured ${notInForm.length}, difference ${ratchetDrift}.`,
  );
  console.log(
    `  in the tree and not in the ratchet: ${notInForm.filter((n) => !ratchet.has(n)).join(', ') || 'none'}`,
  );
  console.log(`  in the ratchet and not in the tree: ${staleRatchet.join(', ') || 'none'}`);
  console.log('Regenerate the ratchet in the same commit as the change that moved it.');
}
if (staleRatchet.length > 0) {
  failed = 1;
  console.log(
    `\nThese plant entries are in measured form now, so their ratchet lines are allowances nobody can spend: ${staleRatchet.join(', ')}`,
  );
  console.log(
    `Delete them from ${UNMEASURED}. A ratchet that does not fall when the work is done is a tolerance.`,
  );
}
if (unaudited.length > 0) {
  failed = 1;
  console.log(`\nA gate has no entry in plant-audit.json: ${unaudited.join(', ')}`);
  console.log(
    'Declare the planted failure that should make it red, or mark it UNPROVEN. A new gate that skips the audit is a gate nobody has tried to defeat.',
  );
}
if (unaccounted.length > 0) {
  failed = 1;
  console.log(
    `\nA check file is in neither the runner, a CI step, nor the declared manual list: ${unaccounted.map((u) => u.file).join(', ')}`,
  );
  console.log(
    'A check that exists and is invoked by nothing reports nothing and counts as coverage. Wire it, run it from a CI step, or declare it manual with its command and the reason.',
  );
}
if (missingScript.length > 0) {
  failed = 1;
  console.log(`\nA gate names a script that does not exist: ${missingScript.join(', ')}`);
  console.log(
    'A typo in the list is a gate that never ran, and the count of "gates" would still read as the larger number.',
  );
}
if (undeclared.length > 0) {
  failed = 1;
  console.log(
    `\nA check script is in neither the runner nor the declared list: ${undeclared.join(', ')}`,
  );
  console.log(
    'Add it to GATES, or declare it above with the reason it is outside. An omission nobody wrote down is how the money gate went unrun.',
  );
}
if (staleDeclarations.length > 0) {
  failed = 1;
  console.log(`\nDeclared outside the runner but present in it: ${staleDeclarations.join(', ')}`);
  console.log('The declaration is stale, so the reason in the file is now wrong.');
}

// A VERDICT SENTENCE AND A ZERO EXIT CODE ARE TWO CLAIMS, AND THEY MUST AGREE.
//
// Measured 2026-12-26: check:target-size printed "NOT MEASURED against the baseline ... 0 control(s) under the
// floor here says nothing about the tip" and then exited 0, so the register counted the row green - 32 green
// included a row whose own output said it had measured nothing. The sentence was right and the exit code was
// the lie, and the register reads the exit code. A red gets fixed; a false green gets counted.
//
// The rule is about the gate's own verdict, not about a row inside a run: a per-row "NOT MEASURED - the probe
// returned nothing" is a fact about that row, and the run may still end red or green for other reasons. What
// this refuses is a line that STARTS with the verdict and is followed by a zero exit, because that is the
// shape a reader greps for and the shape the register believes.
const collectCheckFiles = () => {
  const found = [];
  const walk = (dir) => {
    for (const entry of readdirSync(join(ROOT, dir), { withFileTypes: true })) {
      const rel = `${dir}/${entry.name}`;
      if (entry.isDirectory()) walk(rel);
      else if (/^check-.*\.mjs$/.test(entry.name)) found.push(rel);
    }
  };
  for (const dir of CHECK_DIRS) if (existsSync(join(ROOT, dir))) walk(dir);
  return found;
};
const VERDICT_SENTENCE = /^(NOT MEASURED|NO VERDICT|BASELINE DISQUALIFIED)\b/;
const VERDICT_ZERO_EXEMPT = {
  // none: a gate that prints a verdict it did not reach and exits 0 is the defect, not a choice. If a case
  // ever needs one, record it here with the reason, the way NOT_IN_RUNNER records an omission.
};
const stripVerdictLine = (line) =>
  line
    .trim()
    .replace(/^[`'"()[\],+\s]+/, '')
    .replace(/^\\n/, '')
    .trim();

const verdictZeroExits = [];
const verdictRuleSample = (source) => {
  const lines = source.split('\n');
  const hits = [];
  for (let i = 0; i < lines.length; i += 1) {
    const at = lines[i].match(/process\.exit\((\d+)\)/);
    if (!at || Number(at[1]) !== 0) continue;
    for (let j = Math.max(0, i - 14); j < i; j += 1) {
      const said = stripVerdictLine(lines[j]);
      if (VERDICT_SENTENCE.test(said)) {
        hits.push({ line: j + 1, said: said.slice(0, 120) });
        break;
      }
    }
  }
  return hits;
};
{
  const files = collectCheckFiles();
  // A WALK THAT FINDS NOTHING WOULD REPORT A CLEAN TREE. If the directories move or the naming changes, every
  // check in the tree drops out of the population and this arm passes by having nothing to look at - which is
  // the same defect it exists to catch, one level up. So an empty walk is a failure with a sentence.
  if (!files.length) {
    failed = 1;
    console.log(
      `\nThe verdict-and-exit rule found no check script to read under ${CHECK_DIRS.join(', ')}. A walk that ` +
        'finds nothing is not a clean tree; it is a rule that measured nothing.',
    );
  }
  for (const file of files.sort()) {
    if (VERDICT_ZERO_EXEMPT[file]) continue;
    for (const hit of verdictRuleSample(readFileSync(join(ROOT, file), 'utf8')))
      verdictZeroExits.push(`${file}:${hit.line} "${hit.said}"`);
  }

  // THE RULE IS PROVEN ON A SAMPLE, EVERY RUN. A rule nobody has seen fire is a rule nobody has seen work:
  // these two strings are the shape above and the shape it must accept, and if the detector stops catching
  // the first or starts catching the second, the detector is broken rather than the tree.
  const mustCatch = [
    'if (narrowed) {',
    '  console.log(',
    '    `\\nNOT MEASURED against the baseline: this run covered 2 width(s)` +',
    "      'and says nothing about the tip.',",
    '  );',
    '  process.exit(0);',
    '}',
  ].join('\n');
  const mustPass = [
    'if (narrowed) {',
    '  console.log(',
    '    `\\nNOT MEASURED against the baseline: this run covered 2 width(s)` +',
    "      'and says nothing about the tip.',",
    '  );',
    '  process.exit(78);',
    '}',
  ].join('\n');
  const caught = verdictRuleSample(mustCatch).length === 1;
  const spared = verdictRuleSample(mustPass).length === 0;
  if (!caught || !spared) {
    failed = 1;
    console.log(
      `\nThe verdict-and-exit rule cannot tell a lie from an honest refusal (caught the exit-0 sample: ${caught}, ` +
        `spared the exit-78 sample: ${spared}). A rule that cannot fail is not a rule.`,
    );
  }
}
if (verdictZeroExits.length > 0) {
  failed = 1;
  console.log('\nA gate prints a verdict it did not reach and then exits 0:');
  for (const hit of verdictZeroExits) console.log(`  ${hit}`);
  console.log(
    'A NOT MEASURED or NO VERDICT sentence with a zero exit is counted green by the register, which reads the ' +
      'exit code and not the sentence. Exit 78 is the code the register reads as NOT MEASURED.',
  );
}

// THE POPULATION A GATE GRADES AGAINST MUST BE THE POPULATION IT MEASURES.
//
// Measured 2026-12-26: check:target-size ran from package.json as `node harness/check-target-size.mjs`, whose
// default widths are 390,1440, while its baseline was recorded over 390,768,1024,1440 at two pointer modes. So
// the ratchet that owns that baseline could never confirm it in CI, said so in a sentence, and exited 0. Two
// copies of one fact - the command and the baseline's own record - and nothing read them against each other.
const POPULATION_GATES = {
  'check:target-size': { baseline: 'apps/web/harness/target-size.baseline.json' },
};
for (const [scriptName, spec] of Object.entries(POPULATION_GATES)) {
  const command = JSON.parse(readFileSync(PKG, 'utf8')).scripts?.[scriptName];
  const baselinePath = join(ROOT, spec.baseline);
  if (!command || !existsSync(baselinePath)) {
    failed = 1;
    console.log(
      `\n${scriptName} or its baseline is missing (${spec.baseline}), so the population it grades cannot be checked.`,
    );
    continue;
  }
  const baseline = JSON.parse(readFileSync(baselinePath, 'utf8'));
  const list = (flag) => {
    const found = command.match(new RegExp(`${flag}\\s+(\\S+)`));
    return found ? found[1].split(',').filter(Boolean) : null;
  };
  const wanted = [
    ['--widths', baseline.widths ?? [], 'widths'],
    ['--pointers', baseline.pointer_modes ?? [], 'pointer_modes'],
  ];
  for (const [flag, expected, label] of wanted) {
    const measured = list(flag);
    if (!expected.length) continue;
    const same =
      measured &&
      measured.length === expected.length &&
      measured.every((x) => expected.map(String).includes(String(x)));
    if (!same) {
      failed = 1;
      console.log(
        `\n${scriptName} does not measure the population its baseline records: ${flag} ` +
          `${measured ? measured.join(',') : '(absent, so the gate uses its own default)'} against baseline ` +
          `${label} ${expected.join(',')} in ${spec.baseline}. A ratchet that runs on a narrower population ` +
          'than the one it grades cannot confirm or refute it, whatever it prints.',
      );
    }
  }
}

// A RECORD-ONLY COMMIT MUST NOT COST A GATE RUN, AND A REMEMBERED CANCEL IS NOT A MECHANISM.
//
// The last-green record lives under apps/api/scripts, so the push filter for the API gate matches it and every
// record commit paid for a run that was cancelled by hand. Measured three times on 2026-12-26 (a846c2ba,
// 54967314, f62f20bb). A rule kept by someone remembering is a rule that gets forgotten at the worst moment.
//
// THE MECHANISM IS A NEGATION INSIDE paths, NOT paths-ignore: GitHub's own syntax page says a workflow cannot
// use both paths and paths-ignore for one event, and this trigger already has paths. The negation excludes one
// file and nothing else, so a commit touching the record AND a test still matches apps/api/** and still runs.
const GATE_IMAGE = join(ROOT, '.github/workflows/gate-image.yml');
const RECORD_FILE = 'apps/api/scripts/gate-api-last-green.txt';
// THE SECOND RECORD, NAMED. A red run writes apps/api/scripts/gate-api-last-verdict.txt (what the gate
// SAID, as opposed to what it certified), and a verdict commit must not trigger a run of its own or the
// records would chase each other forever. So the filter excludes two files now - and the check below
// names them rather than counting, because "two negations" is not the invariant; "exactly these record
// files and nothing else" is.
const VERDICT_FILE = 'apps/api/scripts/gate-api-last-verdict.txt';
const RECORD_FILES = [RECORD_FILE, VERDICT_FILE];
{
  const problems = [];
  if (!existsSync(GATE_IMAGE)) {
    problems.push('there is no .github/workflows/gate-image.yml to read');
  } else {
    const yml = readFileSync(GATE_IMAGE, 'utf8');
    const from = yml.indexOf('\n  push:');
    const to = yml.indexOf('\n  pull_request:');
    if (from < 0 || to < from) {
      problems.push('the push trigger cannot be found, so its filter is unreadable');
    } else {
      // A COMMENT IS NOT A FILTER: the prose above the list names paths-ignore and the negation, and reading
      // the raw block would make this guard fail on its own documentation.
      const pushBlock = yml
        .slice(from, to)
        .split('\n')
        .filter((line) => !line.trim().startsWith('#'))
        .join('\n');
      if (/\bpaths-ignore:/.test(pushBlock))
        problems.push(
          'the push trigger uses paths-ignore beside paths, which GitHub does not allow for one event: the ' +
            'filter must be one list with a ! negation',
        );
      const negations = pushBlock.match(/^\s*-\s*'?!([^\n]*)$/gm) ?? [];
      const negated = negations.map((line) =>
        line
          .replace(/^\s*-\s*'?!/, '')
          .replace(/'\s*$/, '')
          .trim(),
      );
      const unexpected = negated.filter((file) => !RECORD_FILES.includes(file));
      if (unexpected.length)
        problems.push(
          `the push filter negates ${unexpected.join(', ')}, which ${unexpected.length === 1 ? 'is' : 'are'} ` +
            'not a record file: only the records may be excluded, so that "the record alone is skipped" ' +
            'cannot quietly become "these five files are skipped"',
        );
      const missing = RECORD_FILES.filter((file) => !negated.includes(file));
      if (missing.length)
        problems.push(
          `the push filter does not exclude ${missing.join(', ')}, so a record-only commit pays for a run ` +
            'nobody wants (and a verdict commit would trigger the run that writes the next verdict commit)',
        );
      if (!pushBlock.includes(`'!${RECORD_FILE}'`))
        problems.push(
          `the push filter does not exclude ${RECORD_FILE}, so a record-only commit pays for a run nobody wants`,
        );
      if (!/apps\/api\/\*\*/.test(pushBlock))
        problems.push(
          'apps/api/** is not in the push filter, so a commit touching a test beside the record would not run the gate',
        );
    }
  }
  if (problems.length) {
    failed = 1;
    console.log('\nThe API gate\u2019s push filter does not exclude the record and nothing else:');
    for (const problem of problems) console.log(`  ${problem}`);
  }
}

if (!gateParses) failed = 1;

// THE HEADER IS PART OF THE LIST. scripts/gate.mjs opens with a header that states how many gates the
// register holds and how many ran on a machine, and `scripts/register-header.mjs --check` is the only
// thing that compares it with the register and the last measurement. On 2026-12-24 that check exited 1
// while THIS file exited 0, because nothing here invoked it: a certifying gate that never runs the
// check it is certifying is a comment with a shell script around it. It runs here now, and its exit
// code is this file's.
{
  const headerCheck = spawnSync(
    process.execPath,
    [resolve(ROOT, 'apps/web/scripts/register-header.mjs'), '--check'],
    { cwd: resolve(ROOT, 'apps/web'), encoding: 'utf8' },
  );
  const said = `${headerCheck.stdout ?? ''}${headerCheck.stderr ?? ''}`.trim();
  if (headerCheck.status !== 0) {
    failed = 1;
    console.log(`\nThe register header does not match the register: exit ${headerCheck.status}`);
    if (said) console.log(said);
    console.log('Run `node scripts/register-header.mjs --write` and commit it.');
  } else if (said) {
    console.log(said);
  }
}

// AND THE COUNTER THAT FEEDS THE HEADER IS PROVEN TO IGNORE PROSE. Until 28 Dec 2026 it matched the raw
// workflow text, so a gate named in a comment counted as a gate a step runs: one comment moved the header
// from 73 to 74 with no step changed. `--check` compares the header to the register; this arm proves the
// comparison is about wiring rather than vocabulary, by planting a workflow whose only mention of a gate is
// a comment. An arm nothing runs is the defect it is meant to catch, so it runs here, and its exit is this
// file's.
{
  const counterArm = spawnSync(
    process.execPath,
    [resolve(ROOT, 'apps/web/scripts/register-header.mjs'), '--self-test'],
    { cwd: resolve(ROOT, 'apps/web'), encoding: 'utf8' },
  );
  const said = `${counterArm.stdout ?? ''}${counterArm.stderr ?? ''}`.trim();
  if (counterArm.status !== 0) {
    failed = 1;
    console.log(
      `\nThe wired-gate counter is not proven to ignore comments: exit ${counterArm.status}`,
    );
    if (said) console.log(said);
  } else if (said) {
    console.log(said);
  }
}

if (failed === 0) {
  console.log('\ngate-manifest: the list and the scripts agree');
} else {
  // A RED WITH NO SENTENCE. The register reports a step that exits non-zero without printing a FAIL
  // line as "exited 1 WITHOUT A REASON", and it was right: this gate printed its findings one per
  // line and then exited 1, so a reader who greps for FAIL - which is what the register does - saw a
  // red with nothing attached to it. The findings stay where they are; this line is the verdict.
  console.log(
    '\nFAIL  gate-manifest: the register, the scripts and the declaration disagree (findings above); ' +
      'a gate that exists and is invoked by nothing reports nothing and counts as coverage',
  );
}
process.exit(failed);

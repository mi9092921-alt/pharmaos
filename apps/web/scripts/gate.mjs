#!/usr/bin/env node
/**
 * The gate runner.
 *
 * This exists because the thing it replaces could not fail. Gates were run in a
 * shell loop that read the exit code of the pipeline's tail (`npm run x | tail -1`)
 * rather than of the gate, so `$?` was tail's, always 0, and eleven gates reported
 * green on a tree where one of them was red. The instrument everything else is
 * trusted through has to be the one instrument that cannot lie about red.
 *
 * A GATE'S MESSAGE IS NOT ITS GUARD: the refusal lives in the exit expression, not in the sentence a
 * reader finds in the log. `process.exit(failures > 0 ? 1 : 0)` printed "22 not measured" and "a
 * not-measured row refuses the gate" and then exited 0, and the release lane proved it by restoring that
 * line. Every gate's refusal test asserts the EXIT CODE; a test that greps stdout passes on the mutant.
 *
 * So: every gate is spawned directly, its own exit status is captured, and a gate whose status is null
 * - killed by a signal, or a command that never exited - is a
 * failure rather than a pass. Nothing here pipes a gate through another program.
 *
 * The API suite is its twelfth gate and it is NOT in the list below, because it
 * builds a cluster, migrates it and runs 2,028 tests in 115 chunks - about half an
 * hour, which is a push-time gate rather than a save-time one. Run it with
 * `npm run gate:api` in apps/web, or from apps/api as `bash scripts/gate-api.sh`.
 * It exists because on 2026-12-16 a merge landed 114 commits of backend work with
 * these eleven gates green and not one API test ever executed; the first run found
 * a restore that could not run and a search endpoint that raised on every row.
 *
 * A RED GATE CANNOT REPORT A NEW RED, which is the reason the list below is allowed
 * to contain no red at all. On 2026-12-18 a commit added a raw width to the pos page
 * while this runner was already failing on two unrelated design rules: the budget
 * check went from 23 to 24 and nobody could see it among the two that were already
 * shouting. The gate was wired, the gate was red, and the new defect was invisible.
 * So a red that has been there for days is not debt, it is blindness: the cost of a
 * pre-existing red is not the red, it is every red that arrives after it and goes
 * unseen. Nothing in this list may be red-but-expected - a check is either green, or
 * its remaining findings are written down in a ratchet or budget file that can be
 * read and reviewed, and the count is the whole of what is left.
 *
 * A SOURCE-TEXT CHECK READS CODE, NOT PROSE. Twice on 2026-12-18 a check found its own explanation of
 * the pattern it looks for: the date check flagged the comment above the fix ("iso.slice(0, 16)"), and
 * the primitives check flagged the comment above the catalogue migration ("ten <th>") as a raw table
 * heading, so a page that had just gone to zero read as one. Both now strip comments with
 * `stripCommentsKeepingLines`, which blanks the comment text and keeps the newlines, so a finding still
 * points at the line a reader opens. Any check that scans source text for a pattern needs that strip
 * before it needs anything else, and a check without it will eventually report on its own prose.
 *
 * `--self-test` proves the runner reports red: it runs one command that exits 0 and
 * one that exits 3, and fails unless the first is captured as a pass and the second
 * as a failure. Run it when changing this file.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

// Every gate below is an apps/web script, and two of them answer DIFFERENTLY depending on the
// directory they are spawned in: the design-values lint resolves each file's raw-value budget
// relative to cwd, and check-contrast reads src/app/globals.css relative to cwd and dies with
// ENOENT from the repo root. So the runner pins the directory rather than inheriting whatever the
// caller happened to be standing in, and it prints the directory so a wrong answer cannot come
// from a right-looking line of output. A gate that answers wrongly from the wrong directory is the
// same failure as one that reports NOT RUN.
const WEB_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..');

/**
 * WHAT THIS REGISTER IS WORTH. The numbers below are generated rather than written: the gate count and the
 * wired set come from the GATES array in this file and from .github/workflows, and the red set comes from
 * tools/design-rules/register-measurement.json, which only `--measure` writes and which carries the commit it
 * was measured on. Regenerate with `node scripts/register-header.mjs --write`; `--check` fails when this block
 * and the register disagree, and check-gate-manifest calls it.
 *
 * No workflow invokes this runner, so a gate in this array runs on a person's machine or it does not run: the
 * register's own certification (check:manifest) is one of the gates that no workflow names, which is why the
 * counts below are worth more than a green log. The runner the user settled on is his own machine, and
 * bc00932c restricts the self-hosted workflows to push to main.
 *
 * register-header:begin
 * 127 gates in this array, 57 of them named by a workflow step, 70 named by no workflow at all; and 14 more a workflow runs that this array does not describe (check:announced-errors, check:duplicate-definitions, check:hidden-overlay, check:migration-ids, check:money-rounding, check:numerals, check:populations, check:sale-session, check:table-columns, check:test-isolation, check:test-seeds, lint, test, typecheck).
 *
 *   - wired from this array: check:api-types, check:body-attr, check:build-id, check:bundle-fresh, check:capture-mode, check:cause-arms, check:colour, check:conflict-markers, check:contrast, check:copy-register, check:current-marker, check:design, check:direction, check:drawer-theme, check:enum-in-dom, check:failure-states, check:fields, check:fixture-money, check:fixtures-shadowed, check:focus-ring, check:font-legibility, check:format, check:frames-provenance, check:i18n, check:label-parentheticals, check:labels, check:leading, check:licence-activation, check:lock-matches-manifest, check:migration-versions, check:money, check:numeral-system, check:pack-text, check:packaged-trust, check:perm-coverage, check:permission-callsites, check:permission-strings, check:permissions-source, check:pos-round1, check:printed-equals-compared, check:receipt-print, check:register, check:rehearsal-key, check:route-coverage, check:secrets, check:shell-under-500, check:statehierarchy, check:states, check:states-import, check:surface-contrast, check:sweep-verdict, check:tables, check:theme-tokens, check:three-states, check:title-facts, check:tokens, check:used-font.
 *   - measured on fe0af095: 9 of 19 wired gates RED - check:colour, check:contrast, check:design, check:direction, check:format, check:leading, check:money, check:numeral-system, lint.
 *   - green: check:fields, check:i18n, check:states, check:tables, check:tokens.
 *   - abstained (exit 78, its designed answer when there is no bundle): check:api-types, check:icons, check:labels.
 *   - NOT MEASURED, left out by --skip and counted as neither red nor green: test, typecheck.
 *   - NOT IN THIS MEASUREMENT AT ALL: check:announced-errors, check:body-attr, check:build-id, check:bundle-fresh, check:capture-mode, check:cause-arms, check:conflict-markers, check:copy-register, check:current-marker, check:drawer-theme, check:duplicate-definitions, check:enum-in-dom, check:failure-states, check:fixture-money, check:fixtures-shadowed, check:focus-ring, check:font-legibility, check:frames-provenance, check:hidden-overlay, check:label-parentheticals, check:licence-activation, check:lock-matches-manifest, check:migration-ids, check:migration-versions, check:money-rounding, check:numerals, check:pack-text, check:packaged-trust, check:perm-coverage, check:permission-callsites, check:permission-strings, check:permissions-source, check:populations, check:pos-round1, check:printed-equals-compared, check:receipt-print, check:register, check:rehearsal-key, check:route-coverage, check:sale-session, check:secrets, check:shell-under-500, check:statehierarchy, check:states-import, check:surface-contrast, check:sweep-verdict, check:table-columns, check:test-isolation, check:test-seeds, check:theme-tokens, check:three-states, check:title-facts, check:used-font.
 * register-header:end
 *
 * WHAT "NAMED BY A WORKFLOW STEP" MEASURES, AND WHY IT FELL ON 25 DEC 2026. The count above is textual naming:
 * how many of these gates appear by name in a workflow file. ci.yml used to carry a hand-written list of 49 of
 * them and it was removed, because check:announced-errors went red in that list and inside check:register at the
 * same moment and a reader took the first for the state of the project - one owner per check, and the register
 * owns them now. So "named by no workflow at all" rose from 25 to 70 without a single gate losing its machine:
 * a workflow step runs check:register, and check:register runs check:all. The counter that answers "does a
 * machine run this" is tools/design-rules/gates-run-nowhere.json, not this sentence.
 *
 * A gate in this array is a command, not an enforcement. Read those numbers before treating a green run as
 * coverage.
 */
const GATES = [
  // A READ-ONLY DEVICE WAS ALWAYS TOLD ITS LICENCE HAD EXPIRED. Three different causes set read_only
  // and one of them is expiry; a pharmacy whose machine was replaced was told its valid licence had
  // expired while the licence was fine and bound to the old device. The mapping now names its cause and
  // this gate asserts each state renders its own sentence. Proved able to fail 2026-12-26: collapsing
  // every read-only reason to the expiry key makes it exit 1 with three problems.
  'check:license-status-copy',
  // THE GATE THAT CHECKS THE LOCK AGAINST THE MANIFEST WAS ITSELF UNACCOUNTED. check-lock-matches-manifest
  // existed, had an npm script, and was in neither the runner nor the declared list - a check that verifies
  // the lock matches the manifest, absent from the manifest. It is green on this tree (16 runtime and 9 dev
  // requirements all present) and it is wired here so the joke cannot repeat.
  'check:lock-matches-manifest',
  // A RAW ENUM IN A SCREEN IS A TRANSLATION THAT WILL NEVER HAPPEN. Green on this tree: 109 screen files,
  // 0 baselined sites, no new raw enum.
  // A QUALIFIER IN A LABEL DOES NOT BREAK ACROSS LINES. "(net of refunds)" joined by ordinary spaces wraps
  // mid-phrase at 390, so the qualifier lands on a second line and reads as a second label. Four labels were
  // breakable; they are joined with non-breaking spaces and this gate reads the rendered label population.
  // THE PRODUCT SPEAKS FORMAL ARABIC IN WRITING, EVERYWHERE. It prints receipts, invoices, Z-reports,
  // credit notes, licence documents and a tax-authority e-receipt, and a product that says one fact one way
  // on screen and another on the paper reads as unfinished to the pharmacist handing it over. Eleven keys
  // were colloquial inside blocks this gate reads as formal; they are reworded short, not ornate, because
  // the reason colloquial feels better at a counter is sentence length and a cashier under time pressure
  // is reading for length.
  // A PERMISSION CODE AT A CALL SITE MUST EXIST IN THE REGISTRY. The three permission gates this register
  // already had cover the source of hasPermission(), the coverage of the registry and the copy of the
  // strings; none of them reads a CALL SITE. A call site asking for a code the registry does not declare
  // has no roles row, so the check passes for everyone or nobody depending on how the lookup fails, and
  // neither is what the line says. Green on this tree by construction - 65 registry codes, 197 call sites
  // over 472 files, 0 unknown - so it only catches the future, which is the point of writing it.
  'check:permission-callsites',
  // THE ARTIFACT'S TRUST SET, NOT THE SOURCE'S. A production build refuses to start unless the vendor kid
  // is in the baked map and no key we hold is in it, so a build with an empty map produces an installer that
  // cannot start. This reads the shipped vendor_key.py and says which kid it trusts and whether any held key
  // is in it - the question the eighteen green vendor tests could not answer while they asserted the map was
  // empty. It sat in tools/ root, outside the three directories the manifest walks, so it was a check that
  // no arm of the register could see.
  // A SECRET REMOVED FROM A FILE IS STILL IN THE HISTORY, and the history is what a clone gets.
  // This gate reads the tracked tree AND every commit reachable from any ref, with an allowlist
  // whose every entry carries a reason, that is matched against the working-tree spelling and the
  // history spelling separately (so a history entry cannot excuse the tree), and that exits 2 on
  // an entry with no reason or an entry whose file no longer exists. Its output names a history
  // finding as "in commit <sha>, not in the working tree", because a reader who greps the tree,
  // finds nothing and sees red will otherwise assume the gate is broken. First run on this tree:
  // 2961 files and 1514 commits, 0 findings in the tree and 0 in the history after the allowlist.
  'check:secrets',
  'check:packaged-trust',
  // IS THIS TREE GATED? The API gate is a 34-minute container run, and a tree whose last completed
  // verdict names another commit is not a gated tree however green everything else is. The suite
  // asserts the freshness invariant (a verdict within 24h on an ancestor); this row carries the strict
  // claim the register is for - the certified sha IS HEAD - and is red for the 34 minutes after a push,
  // truthfully. It reads apps/api/scripts/gate_last_green.py, the same implementation the suite reads.
  'check:api-gate-fresh',
  // IS THE CONTRAST ROW STABLE? It is not measured here: the sweep is a two-minute browser pass that
  // produced five different failing sets over five runs of one tree on 25 Dec 2026, so this row READS
  // the verdict the nightly repeat records and never runs the repeat itself. green / red / UNSTABLE,
  // with UNSTABLE on its own exit code 75 so it cannot be read as either of the others.
  'check:contrast-stability',
  // THE NUMBER A SUPPORT CALL READS OUT LOUD ON INSTALL DAY. installer/check-migration-count.mjs was
  // written to close task 6.11 and NOTHING RAN IT: its only appearances in the tree were a sentence in
  // installer/README.md telling a human to type it, and the row in docs/part6-status-ar.md citing it as
  // the evidence that the row was closed. So the row was closed on a check that runs only when somebody
  // remembers - the same defect as a gate wired into a list nothing reads, one level up. It is a step of
  // check:all now, which is the list the register spawns, so the row is closed on a check that runs on
  // every push. It needs node and no bundle: it reads supabase/migrations and the guide.
  'check:migration-count',
  // THE CLASSIFICATION THAT KEEPS THE LANE HARNESS HONEST, RUN BY THE REGISTER. check-preflight-buckets
  // compares tools/preflight/pre-land.sh's bucket lists with check:all in both directions. It ran only
  // inside pre-land.sh, so a lane that edited the chain and never ran the harness kept a bucket list that
  // covered less than the chain and nothing said so. Declared outside the runner on the grounds that "it
  // reads the land chain, not the tree" - but the chain and the buckets are both in the tree at every
  // commit the register runs on, and the register is where a step that no bucket runs has to be named
  // before a land rather than after it. Measured 30 Dec 2026: it was RED (7 uncovered steps) and nothing
  // ran it on a push.
  'check:preflight-buckets',
  // A FAILURE MESSAGE MUST SAY WHAT FAILED. tools/design-rules/check-error-subjects.mjs judges every
  // failure message the product renders - 154 from the errors.* dictionary and 45 more at an error site
  // across 200 files - against a lexicon of things a person can point at, and it was RED and running
  // nowhere. Two real defects, not 198: the finance screen used periods.close_failed as the fallback for
  // THREE LOAD failures (branches, periods, the month's reading), so a load failure told the reader the
  // month had not been closed, and the two finance keys named a month the lexicon did not carry. Fixed:
  // periods.load_failed exists for the loads, and the lexicon carries شهر and فترة with the reason.
  'check:error-subjects',
  // THE SMALLEST STEP MAY NOT CARRY WHAT A CASHIER HAS TO READ. apps/web/scripts/check-small-type-content.mjs
  // checks the rule per element instead of counting text-2xs per file: a key hint, a chip or a badge may sit
  // at the chrome floor, a money amount or a product name may not. It was RED and nothing ran it - the audit
  // sheet printed the amount in its pinned 390 cell at text-2xs, while the column it replaces prints at
  // text-sm. Fixed to text-xs, the size of the time above it.
  'check:small-type-content',
  // FOUR GUARDS THAT WERE GREEN AND RUNNING NOWHERE. Each was written against a real defect and left
  // outside every list; each is node-only and static, so the register is where they belong.
  //   compliance-adapters: a stub adapter certified by a return annotation (HttpEtaAdapter answered
  //     "pending" for every method, and the annotation made it the production adapter).
  //   null-on-error: a surface that disappears when its query fails, indistinguishable from one that
  //     was never meant to be there.
  //   numeric-isolation: a spaced number pair inside Arabic text reorders (`0 / 64` reads as `64 / 0`).
  //   ratchet-hygiene: a ratchet entry naming a file that no longer exists is an allowance nobody can
  //     spend down.
  'check:compliance-adapters',
  'check:null-on-error',
  'check:numeric-isolation',
  'check:ratchet-hygiene',
  'check:copy-register',
  'check:arabic-register',
  'check:label-parentheticals',
  'check:enum-in-dom',
  // A LIST THAT CANNOT SHOW ITS LAST ROW IS BROKEN AND LOOKED FINE. The gate scrolls each page's own
  // scroller to its end and looks again, because a container is not always the document, and it judges an
  // element by its scrollWidth rather than its box - its own first run found that a nowrap cell whose tail a
  // clipping parent cuts was invisible to a gate named overflow. Its --plant has both arms: a row the
  // scroller can reach must not be charged, a row it cannot must be, and the run says which it did.
  'check:overflow',
  // TWENTY-EIGHT GUARDS THAT ARRIVED WITH THE RESCUE PATCH, AS ONE GATE. Sixteen pass on this
  // tree today; twelve found real defects on their first run, and those are recorded in
  // tools/design-rules/rescued-guards.baseline.json, which may only fall. Anything NEW refuses it.
  // THE SHIFT CARD'S SENTENCE MUST ADD UP IN THE PIXELS. On 22 Dec 2026 the card printed «حركات النقد:
  // 18 = ليس رقمًا دفعة بيع + 1 مرتجع + 1 إيداع + 1 سحب» in all four frames: the screen read
  // cash_payment_count, the API never sent it, and the capture's sum gate passed because it validated
  // the fixture's four fields rather than the sentence the browser drew. This reads the RENDERED string
  // and the tiles beside it. It has been a step of check:all and a row of quarter d since then without
  // being declared here - a chain running a row the register's count does not contain - which is the
  // disagreement between two definitions of 'a gate' that this row closes.
  'check:cash-movements',
  'check:rescued',
  // THE RULE EXISTED AND THE POPULATION DID NOT INCLUDE EVERYTHING IT CLAIMED. eslint.config.mjs
  // spreads tseslint's recommended set, which carries @typescript-eslint/no-explicit-any and
  // ban-ts-comment at error - but apps/web's lint command names apps/web, packages/ui/src,
  // packages/db, packages/shared and tools, and apps/mobile and apps/desktop have no lint script
  // at all. So the two apps that ship to a phone and a desktop were outside the rule that protects
  // the product, and nothing failed to say so. This row walks the roots themselves - apps/*/src,
  // apps/mobile/app, packages/*/src, 272 files in 7 roots on the day it landed - and refuses a
  // new `any` or a `@ts-ignore` in any of them, with `// allow-any: <reason>` as the only written
  // way out. Zero findings on this tree, so the number it prints is a population and not a budget.
  'check:no-explicit-any',
  // THE EXCEPTION NEEDS A PERIMETER OR IT IS THE RULE AGAIN. check-api-logs refuses a raw print in
  // apps/api/src; the 28 it carried were all a command line's own result, so the exception is now one
  // module - pharmaos_api.cli_output.say() - with one annotated print inside it. That trades "no print
  // anywhere" for "no print outside cli_output.py", and a rule stated in a comment does not survive the
  // first person debugging a request: `from pharmaos_api.cli_output import say` in a router is as
  // invisible as the print it replaced. This reads every python file under apps/api (908 of them) and
  // refuses an import of cli_output from anything that is not a command entrypoint - __main__, a
  // main()/run_cli() definition, cli.py, or apps/api/scripts/. Four entrypoints may reach it today;
  // no service or router may. The allowlist is empty and an entry without a reason is a finding.
  'check:cli-output-reach',
  // THE PRODUCT IS SERVED ONCE FROM THIS TREE, AND THE PAGE IS ALIVE. On 28 Dec 2026 the tree could not
  // be served at all - a class-shaped token in a non-source file had been compiled into the stylesheet
  // and every route answered 500 - while every visual gate stayed green, because the harness compiles
  // globals.css through its own postcss run and never asks the product to serve anything. Hours later a
  // page answered 200, loaded every chunk, logged nothing and never mounted. Neither defect is visible to
  // a status code, so the gate serves /login, fetches the stylesheet the document names, and requires a
  // React root on the rendered input. It dials `localhost` on purpose: Next 16 refuses an unknown dev
  // origin, and a 127.0.0.1 dial serves the bundle and never hydrates - a red about the host, not the tree.
  //
  // ITS SECOND ARM LOGS IN AND REQUIRES AN AUTHENTICATED PAGE WITH DATA, because the failure it was built
  // for happened on an authenticated route and a login-screen-only gate would have missed the whole class.
  // That arm needs a running API, a database to log into and the vendor signing key's PRIVATE half to mint
  // a licence. The private half is not in CI and must not be, so there the gate prints its login line and
  // then NOT RUN naming the missing piece, exit 78 - the register's "nothing to measure here". The row is
  // therefore NOT MEASURED where the key is absent rather than green: a machine that cannot mint a licence
  // cannot claim this gate passed. Where the key exists the arm runs and says which trust set it ran under.
  'check:app-serves',
  // Every harness module parses, and every one has bytes. A states.mjs that stopped parsing took
  // every frame with it while four gates stayed green, because none of them loads it.
  'check:harness-parses',
  // A STATE MODULE THAT CANNOT BE IMPORTED IS NOT A STATE. Twice on 22 Dec a window.say(...) in
  // module data made the harness render die, and nothing imported these modules before the gates
  // that read them, so the cause was five steps and one job away from the symptom.
  'check:states-import',
  // THE SPLIT HOLDS ONLY WHILE THE QUEUE FILE STAYS A QUEUE. states.mjs was split into one file per page so
  // two lanes adding states to the same page could not conflict on one 1,300-line object. A lane based
  // before the split still carries its states inside states.mjs, and a merge resolved by taking "both
  // sides" puts them back: the merge compiles, every frame still renders, and the next lane conflicts on
  // the same file again. Four arms - shape, imported, spread, counted - and the arm that matters most is
  // `spread`: `import { prescriptionStates }` with no `...prescriptionStates,` typechecks and silently
  // drops a page's states. The owner's rule was "states.mjs stays at its 25 lines"; the budget is derived
  // (2 structural + 1 import + 1 spread per file = 25 today) so the legitimate two-line merge passes and
  // a state written into the queue does not. `--self-test` proves four arms in memory.
  'check:states-queue',
  // EVERY DECLARED STATE'S PAGE MUST BE A PAGE THE HARNESS HAS. The registry and the page list are two
  // files and nobody had joined them: 22 states declared no page at all (so --state asked for
  // page=undefined) and 3 named rxprint, a real page the sweep list never mentioned. A state that cannot
  // be rendered inflates the population while measuring nothing.
  'check:state-pages',
  // A STATE ASSERTS STRUCTURE; THE SCORER ASSERTS COPY. A state that pins a sentence the dictionary owns
  // goes red when the sentence improves - the roles lane's R1manager failed exactly when the label became
  // true, and the only way back to green was to revert the improvement. This refuses a new pin and records
  // the 245 that already exist as a ratchet that may only fall.
  'check:state-copy-literals',
  // A SELECTOR A STATE DECLARES MUST REACH THE URL. Twice in one evening, in two lanes: `ddi: 'alert'` set
  // HARNESS_DDI and the URL builder had no `&ddi=` arm, so the fixture always answered the clean result and
  // the assertion was red for a reason no frame could show; `plant: 'postclose'` emitted `&plant=empty`, so
  // the branch it named was never reached. The assertion was right and the selector could not travel. This
  // reads the two lists render.mjs already holds - the selector list and the URL template - and refuses a
  // selector with no arm, or an arm nothing can set. `plant`'s two meanings are printed every run rather
  // than excused; the arms a probe run sets directly are named with their reason.
  'check:state-params',
  // `harness/fixtures.ts` IS AN IMPORT LIST. 2,488 lines of routes in one object meant two lanes adding a
  // fixture conflicted on the same file, and the conflict was always mechanical. One file per route family
  // now, and this holds the shape: a route written back into the queue, a family file nothing imports, an
  // import nothing spreads, and - the arm that matters most - a route declared in two families, which wins
  // silently in the spread and answers a screen from a file nobody expected. It also prints how many routes
  // are `satisfies`-typed, because the file's own header claims the rest is remaining work.
  'check:fixtures-queue',
  'check:fixtures-shadowed',
  // A FRAME THAT CLAIMS A COARSE POINTER MUST CARRY THE EVIDENCE. A scorer pixel-diffed a "coarse" frame and a
  // mouse frame and found ZERO changed pixels: the flag works (Chrome launch property + an in-tab refusal when
  // coarse !== true), and the run simply never carried it. That is one level up from `ddi` and `plant` - not a
  // value that stops on the way to the render, but a RUN that never had the value, producing a clean-looking
  // artefact with a confident label and no trace that it lied. The pack writer records `pointerRule` on every
  // capture; this refuses a pack frame that does not record it, a coarse-named pack whose frames say fine, and
  // a coarse frame filed inside a pack not named for it. NOT APPLICABLE on a machine with no packs - exit 69
  // with the condition on the row - because a row that exits 1 for "nothing to read" cannot be green on a
  // clean machine and gets deleted or quietly made to exit 0. THE CONDITION: runs where a pack exists under
  // /downloads/runs, or where a pack directory is named on the command line.
  'check:coarse-frames',
  // TWO FRAMES WITH A DECLARED RELATION, COMPARED BY BYTES. The POS lane changed a class to move one row and the
  // frame came back byte-identical - the declaration was dropped by CSS and every instrument that reads source
  // agreed the change was there. It existed since that night and NOTHING INVOKED IT: no npm script, no register
  // row, so it walked a directory and reported nothing to nobody. Wired here, with a population sentence, and it
  // says VACUOUS for a pair whose two sides resolve to the same file rather than counting a self-comparison as
  // evidence. THE CONDITION: runs where frames exist on disk (exit 69 NOT APPLICABLE where none do, or pass
  // --shoot to make them).
  'check:frame-pairs',
  // A PACK'S PROVENANCE TABLE IS A CLAIM, AND IT WAS TYPED BY HAND. The pack scored at 0df7ba7e printed a commit,
  // tree, build id and fingerprint that appeared on NO frame: the table was typed from the build current when the
  // author started writing, the frames were shot after a rebuild, and the header agreed with the frames. Then on
  // 2026-12-20 a pack photographed the previous build while its report said the fix was in, and a defect was
  // charged that did not exist. This reads every `.pack.json` in a pack and refuses: a frame with no complete
  // provenance block, frames that disagree with each other, a pack that declares one commit and carries another,
  // and - with `--head` - a pack whose sha is not the head the report names. It existed and NOTHING INVOKED IT.
  // THE CONDITION: runs where a pack exists under /downloads/runs (exit 69 NOT APPLICABLE where none do).
  'check:pack-provenance',
  // A PACK IS EVIDENCE, AND EVIDENCE MUST BE CHECKABLE BY SOMEONE WHO WAS NOT THERE. Four lanes checked
  // the same four things by hand tonight and one said in those words that this is the kind of check that
  // stops being done. Per pack: manifest present and parsing, every named frame on disk with the sha256 the
  // manifest records, no two frames byte-identical (two names, one picture is a state that was never shot),
  // no two frames claiming the same state/theme/viewport, and every sidecar's commit equal to the pack's or
  // labelled older_head. check:harness-parses runs INSIDE it, because a harness that does not parse writes
  // no frame and the failure looks like absence - two lanes hit exactly that within half an hour.
  // THE CONDITION: runs where a pack exists under /downloads/runs, or where --pack names one.
  'check:pack-verifier',
  // A NATIVE DATE INPUT HANDS THE FORMAT TO THE BROWSER, and in Cairo the browser prints month first while
  // the sentence four hundred pixels above says `13-12-2026`: two formats on one screen, and `03/04/2026` is
  // the fourth of March to the pharmacist and the third of April to the browser. The rule is the product's
  // own DateField; the ratchet is at zero and may only fall. IT EXISTED AND WAS INVOKED BY NOTHING - the
  // manifest gate named it, which is the check-of-the-checks doing its job. Wired here; the plain command is
  // the rule now that the count is zero.
  'check:date-inputs',
  'check:statehierarchy',
  'check:used-font',
  'check:font-legibility',

  'typecheck',
  'check:i18n',
  // A VALUE CAN BE IN THE WRONG SCRIPT AND STILL LOOK LIKE A VALUE. A seeded branch name reached the database
  // as a run of u-hex groups where «صيدلية الرف» belonged: a shell ate the backslashes, every exit code stayed
  // zero, and it survived a full 34-route screenshot run. Five gates, each derived from structure rather than
  // guessed from the string: escaped or mojibake text; wrong script for the field (an `ar` dictionary entry or
  // a `*_ar` seed column with no Arabic, an `en` entry with Arabic); dictionary direction (ar identical to en,
  // ar with no Arabic); mixed script inside one word (Arabic+Latin glued, or a Cyrillic/Greek lookalike inside
  // a Latin word); and one value in seed/import data mixing both numeral systems. Every gate plants its own
  // violation in a fixture before it is trusted (29 self-test checks, about a second), every gate prints its
  // population, and the allowlist refuses an entry that does not say why. Its first run on this tree found two
  // real defects (the English dictionary holds Arabic for common.not_selected and common.loading_short) and
  // four catalogue rows whose commercial_name_en is the Arabic name - pinned in scripts/guards/ratchet.json,
  // which may only fall. WHAT IT CANNOT DO: it reads text, not pixels, so it cannot prove the Arabic is the
  // RIGHT Arabic; and a field named `name` holding Arabic in an English column is outside every derivation it
  // has.
  'check:text-guards',
  // A KEY NOBODY CAN PROVE EXISTS HAS NO AUTHOR. t() returns its own key when the dictionary has no entry -
  // right for a static key, wrong for an interpolated one, because the first unknown API error code printed
  // "errors.E-CAT-999" in Latin inside an Arabic sentence. 88 recorded, and the number may only fall.
  'check:dynamic-keys',
  // A unit noun written beside a numeral, or a template that interpolates a unit
  // name. The POS printed «2 علبة» at every count until lib/arabic-count.ts owned a
  // table keyed by the name the API sends; this is what stops the token coming back.
  'check:arabic-units',
  'check:design',
  // A literal colour in shipped source. Fails on any ADDITION against the per-file ratchet in
  // tools/design-rules/hardcoded-colour.ratchet.json, which may only fall; the plain command
  // (node tools/design-rules/check-hardcoded-colour.mjs) is the rule once the ratchet reaches zero.
  'check:colour',
  // The four design rules the owner asked for on 2026-12-18, in the same shape as check:colour: a rule
  // that fails, with a per-file ratchet that may only fall. Each one is a defect that shipped, not a
  // style preference - a margin on the wrong side in Arabic, an empty message that tells the reader
  // their pharmacy has no customers, a value formatted at the call site, and a number that reads as its
  // own opposite inside right-to-left text.
  'check:direction',
  'check:states',
  'check:format',
  // A number that reads as its own opposite inside right-to-left text (bidi isolation). Named for what it
  // does: it was `check:numerals`, which claimed a numeral-system rule it never had - the Arabic-Indic
  // literal at i18n.ts:1173 passed it for as long as it existed. The numeral system is check:numeral-system.
  'check:bidi-isolation',
  // One numeral system: Western digits for data, Arabic-Indic nowhere. Three arms - dictionary literals,
  // formatters that do not pin `nu-latn`, and source literals - because those are the three ways a digit
  // reaches a screen, and the rule was being enforced only at the middle one.
  'check:numeral-system',
  // A gate that examined nothing must not print PASS. check:field-association printed "0 unassociated in 0
  // file(s)" and then "gate OK" on a tree with four real unassociated labels AND on the tree that fixed
  // them, so it could not tell the broken tree from the fixed one. This is the rule for every check that
  // discovers its subjects by walking a directory: guard the empty walk, and put the denominator in the
  // pass line.
  'check:gate-subjects',
  'check:perm-coverage',
  // A PAGE THAT RETURNS AN ERROR ELEMENT AS ITS WHOLE RENDER LOSES ITS TITLE AND NAV AT THE MOMENT THE
  // READ FAILS - the ten screens that did it were fixed on 20 Dec and this row is what keeps the next one
  // from arriving. Its population after those fixes is ZERO whole-return branches, so a green would mean
  // nothing on its own; the gate runs its own two-case plant in the same invocation and refuses (exit 2,
  // NOT MEASURED) with --no-plant, so a green here means the detector looked and found nothing rather than
  // that it read nothing. It reads source, not pixels: the heading's visibility is the harness's half.
  'check:error-chrome',
  // DOES THIS TREE BUILD. Every check in this programme is a test or a harness and neither compiles the app:
  // lane/roles at e4d23fc7 shot 26 frames, was scored 6/8/7/7 by four seats and sat in the release queue while
  // `next build` failed on harness/entry.tsx with TS2345. A suite passing on a tree the compiler refuses is a
  // green about code that cannot ship. It compiles the working tree as it is, dirty or not, because the one
  // agent who needed a build moved a file aside to get one and left the branch unverified.
  'check:build',
  // A SELECT'S EMPTY OPTION TAKES ITS LABEL FROM A KEY. A branch select offered «كل المستخدمين» - the users
  // list's "all" option pasted into it - and every check passed: the key resolved, the Arabic was correct, and
  // the control was populated from the wrong source. check:i18n proves a key resolves; nothing proves it belongs
  // where it is used. This is step one of two: a label must have a name before the name can be checked.
  'check:option-labels',
  // EVERY ATTRIBUTE A ROUTER READS OFF A REQUEST BODY MUST EXIST ON THAT BODY'S MODEL. PatchShortageIn read
  // override_name_mismatch, the model never declared it, pydantic raised AttributeError, and every PATCH on that
  // branch was a 500 - including the button a pharmacist presses to override a name mismatch, which is the
  // feature's whole purpose. Every unit test was green, because a mocked session answers every read. This is the
  // only check in the programme that reads a handler and its model together, and it needs no database.
  'check:body-attr',
  // A DICTIONARY ENTRY AND ITS CALL SITE MUST AGREE ABOUT TOKENS. It was out of the runner for one
  // hour: 43 findings, ceiling 41, and the units were the defect - 35 of the 43 were correct code
  // filling its token with a `.replace()` chain, plus a parser that split an object literal at a comma
  // inside a comment. With the population fixed the ceiling is 0. Measured before re-wiring on
  // 99df7d5d: 3204 of 3295 call sites checked, 91 unresolvable and printed, exit 0.
  'check:token-params',
  'check:token-params-proves',
  'check:calc-spacing',
  // check:money was written, run by check:all, and never in this list - the same shape as the
  // icon-side guard that was "written and then never run by anything". A guard outside the runner is
  // a result thrown away; its ratchet (11 findings in 3 files) is the only reason it would have
  // passed on the night it landed.
  'check:money',
  // One register across the product: MSA. The ratchet records the sentences still to be rewritten,
  // so a NEW colloquial sentence fails and the backlog is named in a file instead of hidden.
  'check:register',
  // The guard for the guard: every gate names a script that exists, and every check script is either in
  // this list or declared outside it with a reason. It is ten lines because it reads two files and
  // compares them, and it would have caught the money gate going unrun on the day it happened.
  // NINE CHECKS EXISTED AND WERE INVOKED BY NOTHING. check-contrast-rendered is the gate for the
  // rendered-versus-computed colour defect - the disabled control that read 7.24:1 and painted 2.87:1 - and
  // it had no npm script and no row, so the gate built for tonight's actual defect had never run on any
  // tree. check-failure-states, check-tabs, check-pos-round1 and the rest were in the same state. A check
  // that exists and is invoked by nothing is worse than one that does not exist: the programme counts it.
  'check:migration-versions',
  'check:conflict-markers',
  // THE BACKEND SUITE HAD NO ROW. Twenty Python tests were counted as coverage for weeks while
  // nothing in this list ran them: the runner's only API row was check:api-types, which is mypy.
  // An absent row is worse than a lying one - a lying green at least tells you where to look. This
  // row declares the interpreter the product asks for (apps/api/pyproject.toml: requires-python
  // ">=3.12"), refuses green when the suite did not run, names which precondition failed, and says
  // where the suite does run. It is red on this box and that is the truth about this box.
  // A TEST THAT LOGS IN TWICE MUST SAY WHICH ACTOR ANSWERED. The client fixture is one cookie jar, so
  // a request carrying the first actor's token after the second actor logged in is answered by the
  // wrong person - measured 30 Dec 2026 on chunk 24 (a manager's close refused because the cashier had
  // logged in after him) and on two more tests that were green while proving nothing.
  'check:test-sessions',
  'check:api-tests',
  // THE FIRST THING A PHARMACY DOES. A fresh install could not activate its licence on 2026-12-19 - the
  // clock-chain append dialled 127.0.0.1:5433 from settings defaults while DATABASE_URL pointed at 5432 -
  // and every lane had run on the default port, so only a customer would have found it. This row activates
  // against a database on a port nothing else uses. It could-not-run on a box without the declared
  // interpreter, and says so instead of passing.
  'check:licence-activation',
  // THE WHOLE WEB SUITE HAD NO ROW EITHER. Web tests were counted file by file - "2 files, 9 tests" for
  // reports - so src/components/top-menus.test.tsx could fail 19 of its tests on the tip while every
  // row that mentioned web tests was green. This row runs the suite and prints how many files and how
  // many tests it ran; a count, not a verdict.
  'check:web-tests',
  // A STRING THAT CROSSES A BOUNDARY IS MATCHED BY CONTRACT OR NOT AT ALL. The API raises its refusal causes
  // as literals in licensing/recovery.py and the screen switches on CAUSE_ALIASES in src/lib/api.ts; when the
  // two disagreed, `chain` and `store_ahead_of_chain` fell through to 'unknown' and a damaged chain offered the
  // STORE acceptance panel. The gate landed in a7390789 with no row here and no stated reason for staying out,
  // which is the shape the manifest refuses: a check that exists, is invoked by nothing, and counts as
  // coverage. Measured before wiring: 5 server cause(s), all mapped, exit 0.
  'check:cause-arms',
  'check:tabs',
  // A DIALOG'S ACTIONS ARE REACHABLE WHEN IT OPENS, and the bar is declared rather than guessed. The
  // receive dialog shipped with its actions 135 to 212 pixels below an 844 viewport while four
  // instruments looked at that button and none asked whether a person could reach it. Measured before
  // wiring: 2 rows, 2 passed, 0 not run, 76 call sites, action bar = [data-dialog-actions]; its
  // --self-test proves all four arms (PASS, unreachable, undeclared, NOT RUN).
  'check:dialog-reach',
  // A GROUPED MONEY AMOUNT IN A FIXTURE IS NOT THE API'S SHAPE. Written, put in package.json, and in
  // neither this list nor check:all - the manifest's headline defect - and it found two real
  // instances on its first honest run (`tendered_amount: '3,200.00'`, `line_total: '3,000.00'`).
  // The accounts lane corrected both to the API's own shape and keyed the allowlist on text rather
  // than line numbers. Measured before wiring: 81 harness files, 7 pinned, no new grouped amount.
  // A FACT-BEARING CELL THAT DISAPPEARS AT 390 WITH NO PHONE COPY IN ITS ROW. Written from the inventory
  // stock table, merged, put in check:all - and in no GATES list, so nothing had ever run it and the
  // manifest could not see it either. Measured before wiring on 313db659: 33 hidden cells and 17 hidden
  // headers in 95 modules, every one with a phone copy in its row, exit 0.
  // A COMMENT IN A JSX CHILDREN POSITION IS PAINTED TEXT. Four `//` lines in query-state.tsx rendered as body
  // text on every failed list, pushed the retry control to 875 in an 844 viewport on the reports error state,
  // and looked like a screen defect in a file nobody had touched. Measured before wiring: 0 findings in 222
  // files here, and 1 finding (4 painted lines) at f0969cc with --root.
  // A GATE MUST PRINT THE NUMBER IT COMPARED. Five instruments compared one value and printed another: the
  // target-size floor compared a raw rect and printed the rounded one, so a 43.5px control was reported as
  // UNDER 44; arabicRatio compared a ratio and printed a whole percent, so 0.804 and 0.796 printed the same;
  // a contrast finding compared 4.496 < 4.5 and printed "4.5:1" - the finding's own line said it passed. The
  // fix is one rounding at the declaration; this walks 79 gate files for the shape. Measured before wiring: 0
  // findings here, 4 at 828b9050; --plant proves it both ways (raw-vs-rounded caught, rounded-once cleared).
  // A ROUTE NO HARNESS PAGE RENDERS IS A SCREEN NOBODY HAS LOOKED AT. The target-size run printed its own NOT
  // COVERED block naming nine routes and counted them as nothing rather than as missing, because the
  // population of "the product" was whatever the harness happened to render. This reads the SAME map
  // (harness/target-size-pages.json) without a bundle or a Chrome, so the question costs a second instead of a
  // sweep. Measured before wiring: 36 routes, 26 measured, 10 declared unreachable with their reasons, 0
  // missing; --self-test proves 4 arms including the malformed entry.
  'check:route-coverage',
  'check:printed-equals-compared',
  'check:jsx-comment-text',
  'check:hidden-facts',
  'check:fixture-money',
  'check:contrast-rendered',
  // THE SHELL SURVIVES A FAILED PAGE REQUEST, and the page says which failure it was. Both of
  // these ran and FAILED on the union tip and sat in the register as absent-from-runner with a
  // reason instead of a script, which is the state this list exists to prevent: a gate whose
  // numbers nobody reruns is a finding that stops being visible the moment the tree moves.
  'check:shell-under-500',
  // THE MONEY RULE ON THE SHEETS THAT ACTUALLY PRINT. Every other money gate reads source, a
  // component or a screen; `.receipt-print` is display:none outside @media print, so the sale
  // receipt, the Z report and the credit note were outside every one of them - and all three
  // were broken when this was first run.
  // WHERE IT RUNS, because this register should say that rather than imply one list: in ci.yml's
  // js job, step "Receipt print gate", which builds the bundle the gate measures. NOT in check:all,
  // which stays browser-free so it can run anywhere - it was briefly wired there on 2026-12-20 and
  // taken back out the next day for that reason. Being in this array means "a gate", not "a gate
  // some machine runs"; the CI step is the machine. Measured 2026-12-21 on daa1579 with a fresh
  // bundle: 3 sheets, 25 money figures, 0 failures.
  'check:receipt-print',
  'check:current-marker',
  'check:drawer-theme',
  'check:surface-contrast',
  'check:failure-states',
  'check:pos-round1',
  'check:sweep-verdict',
  // The frame's bundle files, not just its wrapper, must be fresh relative to source.
  // A COUNT IS NOT A GATE, and this sweep printed "40 unguarded nested read(s)" while exiting 0. It now
  // carries a ratchet measured on 7bd1b205 and fails three ways: above it names the new offenders, below it
  // calls itself stale, and no ratchet file is exit 2 with no verdict. The shape it catches is the one that
  // blanked two screens: a nested read on a fetched payload, HARD when the first field is missing and HALF
  // when the second hop is.
  'check:nested-reads',
  // A DATA SURFACE HAS THREE STATES, NOT TWO. Two defects on 2026-12-19 were the same defect: the home
  // screen rendered a failed read as its normal state, and the reports branch lookup renders a 500 as
  // «لا يوجد فرع، أنشئ واحداً» - an invitation to create a duplicate branch over a database that did not
  // answer. The gate names every query whose failure has no branch of its own, on a ratchet that may only
  // fall: 102 at ae7bc5e3.
  'check:three-states',
  // A FACT THAT LIVES ONLY IN A title= IS UNREACHABLE ON A TOUCH SCREEN. On 2026-12-19 the POS put an expiry
  // date in a title on a chip and a max-sm:hidden span deleted an attached customer's name at one width -
  // two mechanisms, one shape: an affordance that exists for one input method, carrying a fact, with nothing
  // recording that it was a decision. Six titles carry the only copy of their fact today.
  'check:title-facts',
  // THE RULE THAT EVERY FRAME CARRIES ITS PROVENANCE WAS ITSELF UNENFORCED. This file existed, looked like it
  // ran, and was collected by nothing - vitest's include is src/**/*.test.ts - and it could not start
  // anywhere but one box because it read its frames from /downloads/prod-accept. It now reads two committed
  // 390x844 fixtures, so it asserts the stamping code wherever it runs; that a real pack is stamped stays a
  // manual command (scripts/frames-stamp.mjs <pack-dir>).
  'check:frames-provenance',
  'check:bundle-fresh',
  // A prefix in a measurement pack must identify itself and retain the full source length.
  'check:pack-text',
  'check:theme-tokens',
  // The capture-mode invariant - a frame may not move the page it is capturing - and the vendor key the
  // production build trusts. Both existed with no script and no row.
  'check:capture-mode',
  'check:rehearsal-key',
  'check:manifest',
  // THE ARTEFACT NAMES THE SOURCE IT CAME FROM. Next's build id was random until next.config.ts derived it
  // from the commit, so the same commit built twice produced two ids and no pack could be checked against the
  // tree it claimed. This row compares .next/BUILD_ID with HEAD and fails on a dirty build, because a
  // certified artefact must not come from a modified working tree. NOT RUN when there is no build.
  'check:build-id',
  // EVERY CONTROL A PERSON CAN HIT IS BIGGER THAN THE FLOOR, measured as a box rather than read from a class
  // list. It landed red - 154 controls under the floor - so it runs as a ratchet: a declared baseline with the
  // sha it was measured at, more than the baseline fails and names the new offenders, fewer fails as a stale
  // baseline that must be lowered in the same commit. It needs a fresh bundle and a browser, so it answers
  // NOT RUN on an unbuilt tree rather than pretending to a verdict.
  'check:target-size',
  // A MIGRATION FILE IS WRITTEN ONCE - the build-time half. The runner keys its ledger on the file stem, so
  // an edit to a released migration never runs on a database that applied the stem before it: fresh installs
  // get the fix, existing installs keep the old body, both paths green. Three edits to one audit-chain file
  // did exactly that (the anchor's constraint name, the append's advisory lock), found by check-upgrade-path.
  // The ledger now records a content hash and REPORTS a mismatch at runtime, because refusing there keeps a
  // pharmacy from booting the update that carries the edit; this is the half that stops the edit being made.
  // It reads git's history, with the eleven already-edited files recorded once as a triage list.
  'check:migration-immutability',
  // A CONTROL WITH A BOX AND NO PIXELS IS NOT A CONTROL. No other gate can see it: a rect test passes it,
  // clippedText passes it and a viewport test passes it. Population: every control in the viewport, sampled
  // from the frame's own decoded PNG against a 6px ring outside its rect.
  'check:painted',
  // A FIXTURE MUST ANSWER THE PAGE ITS NAME CLAIMS, AND NO OTHER. Two of these in one night: check-tabs
  // measured a page's own tablist and reported the shell's strip clean, and the licence fixtures were
  // guarded on page=about, so ?page=settings&query=about-grace rendered an ACTIVE licence with a green
  // badge - a capture of a state that never happened. Population: every variant whose name starts with a
  // harness page, compared on its own page and on every other page in {about, settings, home}. It reads
  // the rendered text, so renaming a fixture cannot satisfy it: a name that claims a page the fixture does
  // not change fails, and a fixture that answers a page it does not name fails.
  'check:fixture-subjects',
  // AN ELEMENT THAT SCROLLS SIDEWAYS HIDES WHAT IS PAST ITS EDGE. Population: every element whose computed
  // `overflow-x` is `auto` or `scroll`, over the route tree check:target-size derives from plus --state. It
  // found a cart row whose delete controls sit 132px off the edge of a 508px column at 1024. THE EXEMPTION
  // IS DECLARED-ONLY: `data-hscroll="intended"` is the only thing that earns `intended`; a table, a tab
  // strip and four near-equal siblings earn nothing, because an element's kind says nothing about whether
  // it should scroll.
  'check:x-scroll',
  // NO INTERACTIVE ELEMENT INSIDE ANOTHER. A <button> in a <button> is two focusable stops and two
  // announced names for one control (every POS Popover trigger was that); a <details> in a <Link> navigates
  // when it should open (the home strip's «تفاصيل فنية»). Neither is visible in a frame, so one render-time
  // check covers every page at once.
  'check:nested-interactive',
  // A FACT THE FIRST VIEWPORT DOES NOT SHOW MUST SAY WHY. Population: the facts declared in
  // harness/below-fold.json, per declared width. It asks the stricter question - is the whole box inside
  // the first viewport - and its first run found home's three counting tiles all below the fold at 320 and
  // 390 while passing at 1440. A partially visible fact is a finding, not an exclusion.
  'check:below-fold',
  // THE API IS TYPE-CHECKED, and until tonight nothing ran it. mypy --strict has been configured in
  // apps/api/pyproject.toml for months with no script and no row, which is why a Python test asserting
  // `frozenset[str] == tuple` landed as a fix: strict-equality catches it, and nothing invoked strict.
  // The gate carries the tree's existing 83 errors as a per-file budget that may only go down; a rise is a
  // red, a new file with errors is a red, and no interpreter with mypy is a red rather than a pass.
  // MOST CONTRACT CHECKS COMPARE NAMES, NOT SHAPES. Of the gates that touch a contract:
  // check:web-tests compares the top-level keys of each payload (and one level of items when the
  // payload is a list); check:body-attr compares an attribute's EXISTENCE on a body model;
  // check:token-params compares token names between a dictionary entry and its call site;
  // check:fixture-money compares values. Only check:api-types describes a shape, and only inside
  // Python. So a field that changes type, or a nested item that gains one, is invisible to every
  // gate except the ones that regenerate a contract - which is why check:api-contract exists.
  // THE COMMITTED CONTRACT MUST BE WHAT THE API DECLARES NOW. The exporter could not run at all
  // (a boolean schema node has no .get), so api-contract.json had drifted on 14 routes while the
  // fixture guard stayed green against a snapshot. This builds the contract in memory and compares,
  // and needs no database - the API's own test makes the same assertion but refuses to start without
  // TEST_DATABASE_URL, which is why the drift was invisible. Measured: PASS on 5cc68be9, and a field
  // added to CustomerDeletedData turns it STALE.
  'check:api-contract',
  'check:api-types',
  // THE ORM AND THE SCHEMA ARE COMPARED, and until tonight nothing compared them. A merge resolution dropped four
  // mapped attributes and ReturnItem was missing two more its own migration creates; both fail at runtime, not in
  // any check. Two runs: the rule, and a plant with one column planted in each direction.
  'check:models-match-migrations',
  // THE CLIENT DOES NOT COMPUTE PERMISSIONS. hasPermission() read a static table keyed by the role's code
  // string; the API gates on role_permissions by role_id. A custom role - a shipped feature - got a screen
  // with everything hidden while its API calls succeeded. This checks that the client gates on the set the
  // server resolved, that no screen reaches the static matrix, and that the shell says so when the set is
  // missing instead of rendering a silent "you may do nothing".
  'check:permissions-source',
  // EVERY SEEDED PERMISSION CODE HAS A STRING IN BOTH DICTIONARIES, and this row needs no browser. The roles
  // page printed `perm.inventory.opening_approve` raw in both languages - the permission that approves an
  // opening balance, on the screen where a manager grants it - because the page sweep that would have caught
  // it is a hand-written list and the roles page was not on it. Two lists compared cannot miss a page.
  'check:permission-strings',
  // A state colour must separate from the neutral ink beside it by LUMINANCE, not only by hue: the
  // catalogue's out-of-stock count measured 1.01:1 against the quiet ink a non-zero count uses, so to a
  // reader with deuteranopia - and in greyscale - the two numbers looked identical.
  'check:statecolour',
  // A screen's content uses at most three of the four shipped weights. The page title (700) and the
  // wordmark are invariants and do not count; the check counts text inside <main> only, because the
  // shell's badge and navigation appear on every page and are not a decision that page made.
  'check:weights',
  // A control that removes the browser's focus outline must put something visible in its place. The
  // search field's only focus cue was a 1px border colour change with `focus:outline-none` on the input,
  // so a keyboard user could not see where focus was - WCAG 2.4.7 failing outright.
  'check:focus',
  'check:focus-ring',
  // A shared primitive re-implemented per page is not a shared primitive. 266 raw `<th>` sites in 25 files
  // bypass the DataTable, and twelve files write a raw checkbox there is no primitive for - each one a
  // place where a change to the primitive will not reach.
  'check:primitives',
  // A date is composed in ONE place, and that place strips the bidi marks Intl adds: an RLM in an Arabic
  // day/month pattern turns «20/11» into «2011/» inside an LTR island, which is how every tick on a chart
  // read as the wrong date. A formatter that is not the shared one is a finding.
  'check:dateformat',
  // TWO RULES ABOUT A CONTROL, both the same shape: the right thing was optional. A control's resting
  // border must be the control token, not the decorative one (1.23:1 against white, where WCAG 1.4.11
  // asks 3:1), and a Stat must take money as money rather than as a value it prints. The second was
  // invisible to both money gates by design - they spare a prop position - and the first was six hand
  // edits in the primitives with nothing to stop a seventh control using the decorative token.
  'check:controls',
  // A BACKSLASH INSIDE A TEMPLATE LITERAL IS THE CHARACTER, NOT AN ESCAPE. Three checks were found
  // sending /\s+/ to the page from inside a template and matching the letter s instead of whitespace -
  // the bidi sweep's excerpt, its class-name sample, and a state assertion. All three had been reporting
  // on a string nobody had read. This is the parser-based sweep for the class, with a self-test that
  // proves it fires on one backslash and spares two.
  'check:escapes',
  // No state is carried by colour alone: five semantic colours cannot be 3:1 apart (3^4 = 81 against a
  // 21:1 ceiling), and among inks readable on white there are at most two luminance rungs for all five.
  // So a state carries a label or an icon and colour reinforces it. Two sites in the ratchet, both the
  // same online/offline dot.
  'check:stateshape',
  'check:tokens',
  'check:tables',
  'check:fields',
  'check:labels',
  'check:leading',
  'check:contrast',
  // The icon-side guard was written and then never run by anything: it was red on the tip with
  // six rows carrying undeclared icon sides, and no push could see it. A guard outside the
  // runner is a result thrown away.
  'check:icons',
  // The ruling on 2026-12-18: a gate may be slow, a gate may be red, a gate may not be absent. These
  // three existed, were trusted, and nothing ran them - the bidi sweep had twelve findings that only
  // appeared when someone remembered to look, and check:text and check:rawkeys had never been run at
  // all. Red because there is work to do is worth more than green because nothing ran.
  'check:bidi',
  'check:text',
  'check:rawkeys',
  // A READ BEFORE ITS DECLARATION THROWS ON MOUNT AND TYPES CLEAN. The compliance page read `branchId` in a
  // useMemo above the hook that declares it; `tsc --noEmit` was happy because the read sits inside a
  // callback, and the page painted `<div id="root"></div>`. The capture harness found it, which is not a
  // gate. The rule is in eslint.config.mjs and this row forces it on again in the gate, so removing it from
  // the config cannot leave a green here. Seven pre-existing hits in five files are recorded in
  // tools/design-rules/use-before-define.ratchet.json; the gate fails on an eighth and fails when a
  // recorded line is fixed and left in place, so the list may only fall.
  'check:use-before-define',
  'lint',
  'test',
  // THE HOLDOUT IS NOT HELD OUT IF THE BUILDER CAN READ IT. The design-hillclimb cases that judge
  // every screen sat in this tree until 30 Dec 2026, so the agent that changed a screen could read the
  // test it was about to be judged by. They moved to a private repository the judging agent reads.
  // check-holdout-paths fails on the PATH: the namespace they lived in, and the burned case names as a
  // path segment anywhere. Its --self-test runs five trees and its --plant puts a case back and takes
  // it out again. It cannot see a case copied to a path that is neither - that is what the separate
  // repository and the different judging agent are for, and the register row says so.
  'check:holdout',
];

/**
 * SIX OF THESE TWENTY-NINE CANNOT RUN WITHOUT A FULL INSTALL, and a report that says "all gates
 * green" from a clone that has none is a claim about six gates that never executed. Name them:
 *
 *   typecheck     tsc --noEmit                      needs node_modules
 *   check:tokens  scripts/check-class-tokens.mjs    needs node_modules: it resolves the Tailwind
 *                                                   package from apps/web/package.json to read the
 *                                                   class list it checks the tree against
 *   check:labels  scripts/check-tile-labels.mjs     needs a rendered harness bundle, and REFUSES a
 *                                                   verdict without one - "REFUSING a verdict: no
 *                                                   bundle at harness/dist/page.html. Run
 *                                                   `node harness/render.mjs` first". That refusal
 *                                                   is the model for every check that cannot see
 *                                                   what it judges: an unverifiable gate is not a
 *                                                   green gate, and a gate that guesses is worse
 *                                                   than one that abstains
 *   check:icons   harness/check-icons.mjs           needs the same rendered bundle and a browser
 *   lint          eslint                            needs node_modules
 *   test          vitest run                        needs node_modules
 *
 * So the honest sentence after a local run is by name - "eleven ran: ten green, one red on X; six
 * unseen: typecheck, tokens, labels, icons, lint, test" - and never "all gates green". Whoever runs
 * the six has the commands above and nothing to rediscover.
 */
/**
 * A POPULATION OF ZERO IS A FAILURE, NOT A PASS. The class this exists for: check:failure-states was
 * green for as long as it existed and had never measured anything; check:api-types ran mypy, hit a
 * syntax error and reported one error for a tree carrying 67; a probe that opens no panel measures
 * the page behind it and reports 0 findings. A gate that says how many things it looked at can be
 * checked, so the gates below are declared with the sentence that carries their count, and a count of
 * zero refuses the row however green its exit code was. A listed gate that passes without printing a
 * count fails too: it passed without saying what it measured.
 *
 * The map is explicit rather than inferred: a gate is either listed with its sentence or it is not,
 * and adding a gate without a count is visible in the diff.
 */
/**
 * A GATE WITH NO ASSERTION IS A RECORDER, AND ITS GREEN MUST NOT READ AS A VERDICT.
 *
 * check:pos-round1 navigated the POS, dumped four measurements per row into /tmp/pos-round1.json, printed them and
 * exited 0 - a green row in GATES that meant "this ran" and nothing else. A recorder is worth running and is not
 * worth counting, so a name here prints RECORDED rather than PASS and is not counted as a gate that passed.
 *
 * Empty today: pos-round1 now asserts the ring Tab reaches and that an unknown barcode leaves the cart alone, so
 * it is a weak gate rather than a recorder. The list exists so the next recorder has somewhere to go on the day it
 * lands, instead of taking a green it did not earn.
 */
const RECORDERS = new Set([]);

const POPULATION = {
  'check:nested-interactive': /of (\d+) measured over (\d+) page\/width row\(s\)/,
  'check:dynamic-keys': /dynamic keys: (\d+) key\(s\) that no author can see fail/,
  'check:state-pages': /state pages: (\d+) declared state\(s\)/,
  'check:icons': /pairs checked (\d+)/,
  'check:frame-pairs': /population: (\d+) pair\(s\) evaluated/,
  'check:pack-provenance': /provenance: (\d+) frame\(s\) bound/,
  'check:pack-verifier': /packs: (\d+) pack\(s\), (\d+) frame\(s\)/,
  'check:rawkeys': /(\d+) text nodes/,
  'check:contrast-rendered': /(\d+) text nodes measured/,
  // THE SENTENCE MOVED AND THE DECLARATION DID NOT. The gate counts a ROW as a page-state-width: a page at a
  // width, or a declared state at one of the two widths a state is a layout question at (the state dimension
  // landed with its own commit). Its line has read "N page-state-width rows measured" since then, and this
  // pattern still looked for "N page-width rows measured", so it matched nothing - and nobody saw it, because
  // the gate was exiting 78 (NOT MEASURED against the baseline) and check:populations buckets 78 as
  // could-not-run before it ever asks for a sentence. Measured 29 Dec 2026, run 52401988774 on b482a588: the
  // baseline repair made the gate exit 0 for the first time, and the aggregates failed with "PRINTED NOTHING
  // AND EXITED ZERO: check:target-size (a clean exit over no population, exit 0)" - a green gate reported as
  // silent because the pattern named a sentence the gate no longer prints.
  // The declaration follows the sentence the gate actually prints, and still demands the number: a gate that
  // stops printing it fails again.
  'check:target-size': /(\d+) page-state-width rows measured/,
  'check:migration-immutability': /migrations: (\d+) file\(s\) at HEAD/,
  'check:painted': /of (\d+) sampled over (\d+) page\/width row\(s\)/,
  'check:fixture-subjects': /(\d+) variant\(s\) read from harness\/entry\/variants\.ts/,
  // TWO SWEEPS, TWO SENTENCES. A state sweep counts states rendered; a page sweep counts pages and says how
  // much of the state registry it did NOT render, which is the honest denominator for a sweep that only ever
  // opens resting pages. The count that decides MEASURED NOTHING is the one the run actually measured.
  'check:x-scroll': /population: (\d+)(?: page\(s\)| of \d+ declared state\(s\))/,
  'check:below-fold': /of (\d+) fact\/width row\(s\)/,
  'check:design': /scanned (\d+) app files/,
  'check:leading': /(\d+) files scanned/,
  'check:contrast': /(\d+) declared pairs/,
  'check:manifest': /(\d+) check file\(s\)/,
  // The row's own count is the number of gates that passed; 0 means the self-test refused before any ran.
  'check:text-guards': /text guards: (\d+)\/\d+ gates passed/,
  // THE TOKEN-PARAMS PAIR. The gate counts the call sites it compared; the self-test counts the fixture
  // trees that behaved. Both numbers are populations: a run that walked nothing, or proved nothing, is not a
  // green run.
  'check:token-params': /token params: (\d+) call site\(s\)/,
  'check:token-params-proves': /token params proves: (\d+) of \d+ fixture\(s\)/,
};

/**
 * THE POPULATION RULE APPLIES TO EVERY GATE, NOT ONLY THE ONES SOMEBODY REMEMBERED TO MAP.
 *
 * The map above says which sentence carries a gate's population, so a listed gate is held to its own
 * number. It used to be the whole rule: a gate with no entry was exempt, so the gates nobody wrote a
 * sentence for were the ones the rule could not touch - check:leading passed with "arabic-leading gate
 * OK" and no count at all, a green tick over an unknown set. That is the same defect as a red list
 * measured on four gates and reported as sixty-four, and it does not survive being written down.
 *
 * So an unlisted gate must still print a measured quantity: any integer in its own output. If it prints
 * none it fails with a sentence that says exactly that, and the fix is in the gate rather than in this
 * map. The check stays one-directional - a passing gate is examined, a red one is already a verdict.
 */
function populationVerdict(gate, output, verdictSoFar) {
  // A row that could not run measured nothing by definition, so the population rule has nothing to
  // say about it: the missing precondition is its sentence.
  if (verdictSoFar.kind === 'could-not-run' || verdictSoFar.kind === 'not-applicable')
    return verdictSoFar;
  const pattern = POPULATION[gate];
  if (!verdictSoFar.pass) {
    // A RED MUST ALSO SAY WHAT IT MEASURED, for the same reason a green must: a red that prints an
    // exit code and nothing else is as unreadable as a green was, and the only difference is that
    // nobody argues with it. Six rows on the 2026-12-19 tip were red and silent - route-coverage,
    // build-id, api-types, labels, use-before-define, lint - and the verdict keeps its exit code
    // while the reason is named beside it.
    const counted = pattern ? pattern.test(output) : /\d/.test(output);
    if (!counted) {
      return {
        pass: false,
        why: `${verdictSoFar.why} | NO POPULATION SENTENCE (red) - it failed without saying how much it measured`,
      };
    }
    return verdictSoFar;
  }
  if (!pattern) {
    if (/\d/.test(output)) return verdictSoFar;
    return {
      pass: false,
      why: 'NO POPULATION SENTENCE - it passed without printing a single measured quantity, so its green covers an unknown set',
    };
  }
  const m = output.match(pattern);
  if (!m)
    return {
      pass: false,
      why: 'NO POPULATION SENTENCE - it passed without saying how much it measured',
    };
  if (Number(m[1]) === 0)
    return { pass: false, why: `MEASURED NOTHING - its own count is 0 (${m[1]})` };
  return verdictSoFar;
}

/** Run one command and return its own exit status, never a downstream program's. */
function run(command, args) {
  const result = spawnSync(command, args, {
    cwd: WEB_DIR,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  return {
    status: result.status,
    signal: result.signal,
    stdout: result.stdout ?? '',
    stderr: result.stderr ?? '',
  };
}

/**
 * A GATE HAS FIVE OUTCOMES, NOT TWO: PASS, FAIL, RECORDED, COULD NOT RUN, AND NOT APPLICABLE.
 *
 * On 2026-12-19 a lane's sandbox ran these gates with a node_modules that was missing
 * eslint-plugin-react-hooks. check:use-before-define shelled out to eslint, eslint died loading the
 * plugin, and the row came back as a plain red - indistinguishable from a code defect. Two of the
 * sixteen "real reds" that night were that, and triaging them would have sent somebody to fix code
 * that was fine; worse, "fixing" it would have made the row green without the check ever running.
 *
 * So a check that could not execute is its own outcome, reported with the precondition it is missing
 * and counted as neither a pass nor a failure. Two ways to say it, because there are two ways it
 * happens: the check itself exits 78 (EX_CONFIG) after printing why, or the process died loading a
 * module - a Node process that could not resolve a package never reached its first assertion, and the
 * module it named is the reason.
 */
const COULD_NOT_RUN_EXIT = 78;

/**
 * AND A FIFTH: NOT APPLICABLE, EXIT 69.
 *
 * `check:coarse-frames` reads packs under /downloads/runs. On a machine with none it exited 1 - the truth
 * about the machine, but indistinguishable from a finding, so `check:all` could not be green on a clean
 * checkout or in CI, and a row that can never be green on a clean machine is a row someone deletes,
 * bypasses, or quietly makes exit 0. All three are worse than the row not being there.
 *
 * So the check says 69 and prints the condition it is missing, and the runner reports the row as not
 * applicable - counted as neither pass nor failure, printed with its reason, and never allowed to hide a
 * red. It is the same distinction as COULD NOT RUN one level down: that one is "I meant to run and could
 * not"; this one is "this is not where I run".
 */
const NOT_APPLICABLE_EXIT = 69;

/** A gate passes only when its own process exited with 0. */
function verdict(result, output = '') {
  if (result.status === null) {
    return { pass: false, why: `no exit code captured (signal ${result.signal ?? 'none'})` };
  }
  if (result.status === NOT_APPLICABLE_EXIT) {
    const lastLine = output
      .trim()
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .pop();
    const detail = lastLine ? lastLine.replace(/^NOT APPLICABLE\s+/, '').slice(0, 200) : '';
    return {
      pass: false,
      kind: 'not-applicable',
      why: detail
        ? `NOT APPLICABLE - ${detail}`
        : 'NOT APPLICABLE - the check says this machine is not where it runs',
    };
  }
  if (result.status === COULD_NOT_RUN_EXIT) {
    // THE CHECK'S OWN SENTENCE BEATS A CODE. "exit 78, the check refused to report a verdict" tells a
    // reader that nothing was measured and not why; the last line the check printed names the missing
    // precondition. The row carries the reason and the summary repeats it, which is the whole point of
    // the fourth category.
    const lastLine = output
      .trim()
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .pop();
    const detail = lastLine
      ? lastLine
          .replace(/^FAIL\s+[\w:-]+:\s*/, '')
          .replace(/^COULD NOT RUN\s*-\s*/, '')
          .slice(0, 200)
      : '';
    return {
      pass: false,
      kind: 'could-not-run',
      why: detail
        ? `COULD NOT RUN - exit 78: ${detail}`
        : 'COULD NOT RUN - exit 78, the check refused to report a verdict',
    };
  }
  const missing = output.match(/Cannot find (?:package|module) '([^']+)'/);
  if (missing) {
    return {
      pass: false,
      kind: 'could-not-run',
      why: `COULD NOT RUN - dependency missing: ${missing[1]}`,
    };
  }
  // AND A PACKAGE THAT IS ON DISK BUT INCOMPLETE IS THE SAME PRECONDITION WEARING A DIFFERENT ERROR.
  // check:labels scans @fontsource-variable/cairo/files/ and that directory is absent from this box's
  // node_modules, so Node throws ENOENT/scandir - not "cannot find package", which is why the first
  // rule missed it. The path it could not read is the reason, and it is inside node_modules, so the
  // check never reached its own subject.
  const missingDir = output.match(/ENOENT[\s\S]{0,400}?path: '([^']*node_modules\/[^']+)'/);
  if (missingDir) {
    return {
      pass: false,
      kind: 'could-not-run',
      why: `COULD NOT RUN - a package is incomplete on disk: ${missingDir[1]}`,
    };
  }
  return { pass: result.status === 0, why: `exit ${result.status}` };
}

if (process.argv.includes('--self-test')) {
  const green = verdict(run(process.execPath, ['-e', 'process.exit(0)']));
  const configRed = verdict(run(process.execPath, ['-e', 'process.exit(78)']));
  // The module-death case is a real Node crash message, fed in as output with a non-78 exit: the
  // process died loading a package and never reached an assertion, which is what the row must catch.
  const missingModuleOutput = "Cannot find package 'eslint-plugin-x' imported from y";
  const moduleDeath = verdict(
    run(process.execPath, ['-e', 'process.exit(1)']),
    missingModuleOutput,
  );
  // THE FIFTH OUTCOME, PROVED IN BOTH DIRECTIONS: 69 is not-applicable with its reason carried, it is not
  // a pass, and the population rule leaves it alone instead of turning it into a silent red.
  const notApplicable = verdict(
    run(process.execPath, [
      '-e',
      "console.log('NOT APPLICABLE  no pack on this machine; call it where packs exist'); process.exit(69)",
    ]),
    'NOT APPLICABLE  no pack on this machine; call it where packs exist',
  );
  const notApplicableArm =
    notApplicable.kind === 'not-applicable' &&
    notApplicable.pass === false &&
    /no pack on this machine/.test(notApplicable.why) &&
    populationVerdict('check:whatever', 'NOT APPLICABLE  no pack on this machine', notApplicable)
      .kind === 'not-applicable';
  const fourOutcomes =
    configRed.kind === 'could-not-run' &&
    moduleDeath.kind === 'could-not-run' &&
    configRed.pass === false &&
    /eslint-plugin-x/.test(moduleDeath.why);
  const red = verdict(run(process.execPath, ['-e', 'process.exit(3)']));
  // THE POPULATION RULE, both directions, before any gate runs: a listed gate printing 0 must fail,
  // a listed gate printing a count must pass, an unlisted gate must be untouched, and a listed gate
  // that prints no count at all must fail - that last one is the row that passed without saying what
  // it measured.
  const zero = populationVerdict('check:icons', 'pairs checked 0', { pass: true, why: 'exit 0' });
  const many = populationVerdict('check:icons', 'pairs checked 154', { pass: true, why: 'exit 0' });
  const silent = populationVerdict('check:icons', 'all good', { pass: true, why: 'exit 0' });
  // An unlisted gate is held to the weaker generic rule: it must print a number, any number, in its own
  // output. Two directions, because a rule that only ever fails is as untrustworthy as one that never does.
  const unlistedCounted = populationVerdict('check:whatever', 'scanned 49 raw tables', {
    pass: true,
    why: 'exit 0',
  });
  const unlistedSilent = populationVerdict('check:whatever', 'nothing here', {
    pass: true,
    why: 'exit 0',
  });
  const redSilent = populationVerdict('check:whatever', 'nothing here', {
    pass: false,
    why: 'exit 2',
  });
  const redCounted = populationVerdict('check:whatever', 'scanned 49 raw tables, 3 failed', {
    pass: false,
    why: 'exit 1',
  });
  const redKeepsExit =
    redSilent.why.startsWith('exit 2') && redSilent.why.includes('NO POPULATION SENTENCE (red)');
  const population =
    zero.pass === false &&
    many.pass === true &&
    silent.pass === false &&
    unlistedCounted.pass === true &&
    unlistedSilent.pass === false &&
    redKeepsExit &&
    redCounted.why === 'exit 1';
  console.log(
    `self-test, population: zero fails ${!zero.pass}, a count passes ${many.pass}, no sentence fails ${!silent.pass}, ` +
      `unlisted with a count passes ${unlistedCounted.pass}, unlisted with no count fails ${!unlistedSilent.pass}, ` +
      `a silent red keeps its exit code and is named ${redKeepsExit}, a red with a count is untouched ${redCounted.why === 'exit 1'}`,
  );
  const ok =
    green.pass === true && red.pass === false && population && fourOutcomes && notApplicableArm;
  console.log(`self-test, command that exits 0: ${green.pass ? 'pass' : 'FAIL'} (${green.why})`);
  console.log(`self-test, command that exits 3: ${red.pass ? 'PASS' : 'fail'} (${red.why})`);
  console.log(
    `self-test, four outcomes: exit 78 is could-not-run ${configRed.kind === 'could-not-run'}, ` +
      `a missing module is could-not-run and names it ${moduleDeath.kind === 'could-not-run'} (${moduleDeath.why})`,
  );
  console.log(
    `self-test, fifth outcome: exit 69 is not-applicable ${notApplicable.kind === 'not-applicable'}, ` +
      `not a pass ${notApplicable.pass === false}, and its reason travels (${notApplicable.why})`,
  );
  console.log(
    ok
      ? 'SELF-TEST OK: the runner reports red for a red command'
      : 'SELF-TEST FAILED: the runner cannot be trusted',
  );
  process.exit(ok ? 0 : 1);
}

/**
 * WHAT EACH GATE NEEDS TO RUN, AS DATA RATHER THAN PROSE.
 *
 * The knowledge was already here, in the comment above each entry: "needs a fresh bundle and a
 * browser, so it answers...", "needs no database". Prose cannot be read by a script, so pre-push
 * carried a hand-written list of gates and was always one gate behind the next red: on 27 Dec 2026
 * two pushes in a row went red in CI on gates that existed and that pre-push never ran (the web
 * suite behind a `vitest related` filter, then the migration pairing check).
 *
 * NOTHING IS CLASSIFIED BY DEFAULT. A gate missing from this table is UNCLASSIFIED, not cheap - a
 * default of "cheap" would put browser sweeps and database gates into pre-push, and the first thing
 * skipped would be pre-push itself. The unclassified count is printed on every push and belongs in
 * front of whoever pushes, because an unclassified gate is the next red nobody has met yet.
 *
 * HOW AN ENTRY IS EARNED, not guessed: a gate pre-push already runs is declared to need nothing
 * because it is MEASURED to run there, on this machine, with no browser and no database. Everything
 * else starts unclassified and is classified when someone reads the gate and writes down what it
 * opens.
 */
const NEEDS = {
  // Measured: pre-push runs these today, on this box, without a browser or a database.
  'check:copy-register': [],
  'check:arabic-register': [],
  'check:frames-provenance': [],
  'check:i18n': [],
  'check:lock-matches-manifest': [],
  'check:manifest': [],
  'check:migration-versions': [],
  'check:packaged-trust': [],
  'check:perm-coverage': [],
  'check:permission-strings': [],
  'check:route-coverage': [],
  'check:three-states': [],
  // Needs an interpreter that can import the API - not a browser and not a database, and pre-push
  // passes PHARMAOS_PYTHON for exactly this reason.
  'check:api-contract': ['python'],
  // Run by pre-push as `npx tsc --noEmit`: no browser, no database.
  typecheck: [],
  // The scanner reads the tree for planted credentials: no browser, no database, no network.
  'check:secrets': [],
  // CLASSIFIED AFTER THE RED THEY WOULD HAVE CAUGHT, which is the only reason a gate earns an entry.
  // On 82bed3d1 CI run 52188112276 reported "FAILED DESIGN GATES: check:format check:numeral-system",
  // and design-gates run 52188112343 repeated the pair in quarters a, b and d: the settings page's
  // clock-correction strip formatted a date with a raw toLocaleDateString, which is one
  // display-formatting hit against a ratchet of 0 and one formatter that does not pin the numeral
  // system. Pre-push was GREEN on that tree - it lints changed web files with eslint and runs the
  // whole vitest suite, and neither of those is either gate - so the local certificate certified a
  // tree CI called red. Both spawn a node script that reads source text: no browser, no database.
  'check:format': [],
  'check:numeral-system': [],
  // MEASURED HERE, and the reason it is being classified at all: on 27 Dec 2026 this gate went red on
  // the tip with a finding nobody's local run could see - two hardcoded Arabic commas in
  // tamper-recovery.tsx against a per-file ceiling of one - because it was one of the 104 unclassified
  // gates and pre-push therefore never ran it. It spawns its 28 suites as node scripts: it ran on this
  // box in 3.0s with no browser and no database, which is what an empty entry claims.
  'check:rescued': [],
  // CLASSIFIED BY MEASUREMENT, 28 Dec 2026, on 322f4a28. Each entry below was RUN on this box
  // through the runner's --only, not inferred from its name: 55 of the 62 candidates passed in
  // two batches (15s and 116s), and the seven that did not are named with what they need
  // instead of being called cheap. The remaining 39 were classified by reading what their
  // scripts open (a rendered bundle, a capture run, a database, the network, a browser).
  'check:arabic-units': [],
  'check:bidi-isolation': [],
  'check:body-attr': [],
  'check:calc-spacing': [],
  'check:cause-arms': [],
  'check:colour': [],
  'check:contrast': [],
  'check:controls': [],
  'check:date-inputs': [],
  'check:dateformat': [],
  'check:design': [],
  'check:direction': [],
  'check:dynamic-keys': [],
  'check:enum-in-dom': [],
  'check:escapes': [],
  'check:fields': [],
  'check:fixture-money': [],
  'check:fixtures-queue': [],
  'check:fixtures-shadowed': [],
  'check:focus': [],
  'check:font-legibility': [],
  'check:gate-subjects': [],
  'check:harness-parses': [],
  'check:hidden-facts': [],
  'check:jsx-comment-text': [],
  'check:label-parentheticals': [],
  'check:leading': [],
  'check:license-status-copy': [],
  'check:migration-immutability': [],
  'check:models-match-migrations': [],
  'check:money': [],
  'check:nested-reads': [],
  'check:option-labels': [],
  'check:pack-text': [],
  'check:permission-callsites': [],
  'check:permissions-source': [],
  'check:primitives': [],
  'check:printed-equals-compared': [],
  'check:state-copy-literals': [],
  'check:state-pages': [],
  'check:statecolour': [],
  'check:statehierarchy': [],
  'check:states-import': [],
  'check:states-queue': [],
  'check:stateshape': [],
  'check:sweep-verdict': [],
  'check:tables': [],
  'check:text-guards': [],
  'check:theme-tokens': [],
  'check:title-facts': [],
  'check:token-params': [],
  'check:token-params-proves': [],
  'check:tokens': [],
  'check:use-before-define': [],
  lint: [],
  // RAN, AND CANNOT BE GREEN ON A TIP WHOSE API GATE HAS NOT LANDED: it reads the verdict record
  // for this commit, which CI pushes after the sweep. Measured: exit 1 with 'the record names'
  // another commit - a true refusal, not a defect.
  'check:api-gate-fresh': ['network'],
  // READS THE PRODUCTION TRUST SET ON origin/main, the release tree. On a clone without that ref
  // it exits 1 with "cannot read the production trust set on origin/main" - measured.
  'check:rehearsal-key': ['main-ref'],
  // RUN, AND TOO SLOW FOR A PUSH: a build, the whole suite. Pre-push covers the suite in its web
  // stage and the types in its lint stage; these re-measure the same code at CI's pace.
  'check:build': ['build'],
  'check:build-id': ['build'],
  'check:api-types': ['build'],
  'check:web-tests': ['suite'],
  test: ['suite'],
  'check:api-tests': ['database'],
  'check:below-fold': ['network', 'rendered-bundle'],
  'check:bidi': ['network', 'rendered-bundle'],
  'check:bundle-fresh': ['rendered-bundle'],
  'check:capture-mode': ['browser', 'network', 'rendered-bundle'],
  'check:coarse-frames': ['capture-run'],
  'check:conflict-markers': ['rendered-bundle'],
  'check:contrast-rendered': ['network', 'rendered-bundle'],
  'check:contrast-stability': ['rendered-bundle'],
  'check:current-marker': ['network', 'rendered-bundle'],
  'check:dialog-reach': ['network', 'rendered-bundle'],
  'check:drawer-theme': ['network', 'rendered-bundle'],
  'check:error-chrome': ['rendered-bundle'],
  'check:failure-states': ['network', 'rendered-bundle'],
  'check:fixture-subjects': ['network', 'rendered-bundle'],
  'check:focus-ring': ['network', 'rendered-bundle'],
  'check:frame-pairs': ['capture-run'],
  'check:icons': ['network', 'rendered-bundle'],
  'check:labels': ['browser', 'network', 'rendered-bundle'],
  'check:licence-activation': ['database'],
  'check:nested-interactive': ['network', 'rendered-bundle'],
  'check:overflow': ['rendered-bundle'],
  'check:pack-provenance': ['capture-run', 'rendered-bundle'],
  'check:pack-verifier': ['capture-run'],
  'check:painted': ['network', 'rendered-bundle'],
  'check:pos-round1': ['network', 'rendered-bundle'],
  'check:rawkeys': ['network', 'rendered-bundle'],
  'check:receipt-print': ['network', 'rendered-bundle'],
  'check:register': ['capture-run', 'rendered-bundle'],
  'check:shell-under-500': ['network', 'rendered-bundle'],
  'check:state-params': ['rendered-bundle'],
  'check:states': ['network'],
  'check:surface-contrast': ['network', 'rendered-bundle'],
  'check:tabs': ['network', 'rendered-bundle'],
  'check:target-size': ['capture-run', 'network', 'rendered-bundle'],
  'check:text': ['network', 'rendered-bundle'],
  'check:used-font': ['network', 'rendered-bundle'],
  'check:weights': ['network', 'rendered-bundle'],
  'check:x-scroll': ['network', 'rendered-bundle'],
};

// THE REPORT, AS A COMMAND. `--needs` prints what the register knows and what it does not; `--json`
// gives the sets to a caller that has to compare them with what it actually runs.
if (process.argv.includes('--needs')) {
  const declared = new Set(Object.keys(NEEDS));
  const stale = [...declared].filter((gate) => !GATES.includes(gate));
  const unclassified = GATES.filter((gate) => !declared.has(gate));
  const cheap = GATES.filter((gate) => declared.has(gate) && NEEDS[gate].length === 0);
  const skipped = GATES.filter((gate) => declared.has(gate) && NEEDS[gate].length > 0).map(
    (gate) => ({
      gate,
      needs: NEEDS[gate],
    }),
  );
  if (process.argv.includes('--json')) {
    console.log(
      JSON.stringify({ total: GATES.length, cheap, skipped, unclassified, stale }, null, 2),
    );
    process.exit(stale.length === 0 ? 0 : 1);
  }
  console.log(
    `needs: ${GATES.length} gate(s) in the register, ${cheap.length} declared cheap, ` +
      `${skipped.length} with a requirement, ${unclassified.length} UNCLASSIFIED`,
  );
  for (const entry of skipped) console.log(`  needs ${entry.needs.join(',')}: ${entry.gate}`);
  if (unclassified.length > 0) {
    console.log(
      `  UNCLASSIFIED (${unclassified.length}), not cheap by default: ${unclassified.join(' ')}`,
    );
  }
  if (stale.length > 0) {
    // A pin for a gate that left the register is a ceiling nobody can lower and a name nobody can
    // run; it is a defect in this table, not a warning.
    console.log(`  STALE (${stale.length}), declared but not in the register: ${stale.join(' ')}`);
  }
  process.exit(stale.length === 0 ? 0 : 1);
}

// THE REGISTER'S OWN LIST, AS A COMMAND. ci.yml keeps a second copy of the gate names it runs, and two
// copies of a list drift: this one is the register's, so anything that needs the list reads it from here
// instead of writing it down again. --list prints one name per line and exits.
if (process.argv.includes('--list')) {
  for (const gate of GATES) console.log(gate);
  process.exit(0);
}
const only = process.argv.includes('--only')
  ? process.argv[process.argv.indexOf('--only') + 1]
  : null;
console.log(`gate runner: every gate runs in ${WEB_DIR}, whatever directory this was started from`);

/**
 * A ROW IS A VERDICT ABOUT A COMMIT, OR IT IS AN OBSERVATION ABOUT A DIRECTORY.
 *
 * Every gate below reads the working tree, not `git show HEAD`. On 2026-12-18 that stopped being a
 * detail: a lane held an uncommitted primitive in its tree while this runner was being trusted, and
 * a green from that tree would have certified code no commit contains. The API gate already refuses
 * a dirty worktree before it records anything; this runner was the weaker gate, and it printed no
 * commit at all, so the tip on a web verdict was whatever the person reporting it remembered.
 *
 * So the tree is established first, the commit and tree hash are printed, and a worktree carrying
 * paths the commit does not have is refused rather than measured. There is no flag to override it:
 * a row that cannot say which tree it looked at is not a verdict.
 */
const gitOut = (args) => {
  const result = spawnSync('git', ['-C', WEB_DIR, ...args], { encoding: 'utf8' });
  return result.status === 0 ? result.stdout.trim() : null;
};
const HEAD = gitOut(['rev-parse', 'HEAD']);
const TREE = gitOut(['rev-parse', 'HEAD^{tree}']);
const STATUS = gitOut(['status', '--porcelain', '--untracked-files=normal']);
if (HEAD === null || TREE === null || STATUS === null) {
  console.log(
    'gate runner: REFUSING A VERDICT - this is not a git checkout, so no row below could say which commit it measured.',
  );
  process.exit(1);
}
const changed = STATUS.split('\n').filter(Boolean);
// THE HARNESS THE ROWS CAME FROM, ON THE HEADER EVERY ROW IS READ UNDER. A bundle built before a fix and a
// bundle built after it produce different rows from the same source, and the difference was invisible for an
// hour on 2026-12-19. "not stamped" is the answer for a tree whose harness predates the stamp.
const HARNESS_OUT = process.env.HARNESS_OUT ?? '/tmp/harness/dist';
let harnessStamp = 'not stamped';
try {
  const stampJson = JSON.parse(readFileSync(`${HARNESS_OUT}/build.json`, 'utf8'));
  harnessStamp = `${String(stampJson.commit).slice(0, 12)} (${stampJson.dirty ? 'dirty' : 'clean'}) built ${stampJson.builtAt}`;
} catch {
  harnessStamp = 'not stamped';
}
console.log(`gate runner: commit ${HEAD.slice(0, 12)} tree ${TREE.slice(0, 12)}`);
console.log(`gate runner: harness bundle ${harnessStamp}`);
if (changed.length) {
  console.log(
    `gate runner: REFUSING A VERDICT - ${changed.length} path(s) in this worktree are not in commit ${HEAD.slice(0, 12)}:`,
  );
  for (const line of changed.slice(0, 20)) console.log(`  ${line}`);
  if (changed.length > 20) console.log(`  ... and ${changed.length - 20} more`);
  console.log(
    'gate runner: a green here would certify code no commit contains. Commit or stash, then run again.',
  );
  process.exit(1);
}
// The command behind each row, read from the package manifest rather than repeated here, so a row
// carries what actually ran - including the paths - and cannot drift from the script it names.
// A RESULT WITHOUT A STAMP IS A RESULT NOBODY CAN DATE. On 2026-12-20 this file could not parse for three
// commits and the numbers produced beside it were quoted as if a run had produced them. The runner cannot
// prove it parsed in the past; it can prove that the run you are reading is this one, on this commit, on this
// tree, at this minute - and a row quoted without that line is a row whose provenance is a memory.
const RUN_STAMP = {
  sha: HEAD,
  tree: TREE,
  dirty: changed.length > 0,
  started: new Date().toISOString(),
  parsed: true,
  node: process.version,
};
console.log(
  `gate runner stamp: ${RUN_STAMP.sha} tree ${RUN_STAMP.tree} ${RUN_STAMP.dirty ? 'DIRTY' : 'clean'} ${RUN_STAMP.started} parsed=ok ${RUN_STAMP.node}`,
);
const SCRIPTS = JSON.parse(readFileSync(join(WEB_DIR, 'package.json'), 'utf8')).scripts ?? {};
const results = [];
for (const gate of GATES) {
  if (only && gate !== only) continue;
  const started = Date.now();
  // TYPECHECK CANNOT PROVE IT LOOKED AT ANYTHING. `tsc --noEmit` exits 0 on a tsconfig that includes
  // nothing and prints nothing to say so, so the row would be green over zero files - the same defect
  // as a gate that never ran, with a green line on top. tsc will name the files it read if asked, so
  // it is asked: the count of the project's own files is printed with the row, and zero refuses the
  // verdict. A count that cannot be seen is a count nobody checks.
  const countsFiles = gate === 'typecheck';
  const result = run('npm', [
    'run',
    gate,
    '--silent',
    ...(countsFiles ? ['--', '--listFiles'] : []),
  ]);
  const filesRead =
    countsFiles && result.status === 0
      ? result.stdout
          .split('\n')
          .map((line) => line.trim())
          .filter((line) => /\.(ts|tsx|mts|cts)$/.test(line) && !line.includes('node_modules'))
          .length
      : null;
  // LET, NOT CONST. This was `const v` and the next line assigned to it, so the population verdict either
  // threw a TypeError at runtime or - where it did not throw - could never replace the verdict it was
  // written to override. A gate whose POPULATION check failed was reported by `verdict(result)` alone.
  let v =
    countsFiles && filesRead === 0
      ? { pass: false, why: 'REFUSING: tsc read 0 project files' }
      : verdict(result, `${result.stdout}\n${result.stderr}`);
  // A ROW WHOSE SCRIPT IS NOT THERE DID NOT RUN. check:labels names harness/check-labels.mjs in
  // package.json and that file is not in the tree, so the row exited 1 with a Node "cannot find module"
  // and read as a red - a check that does not exist counted as a defect in the product. The contract
  // already knows which file the row runs; when it cannot find it, the row is could-not-run and says so.
  const contract = harnessContract(gate);
  if (
    v.pass === false &&
    /its script file was not found|no script file in its command/.test(contract)
  ) {
    v = { pass: false, kind: 'could-not-run', why: `COULD NOT RUN - ${contract}` };
  }
  const populated = populationVerdict(gate, `${result.stdout}\n${result.stderr}`, v);
  // Always take the populated verdict: it either IS the verdict it was given or it names a defect in
  // the row's own sentence. The old guard (`&& v.pass`) threw the red-side answer away.
  v = populated;
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  // --listFiles makes the last line of tsc's output a file path, which is not a verdict sentence.
  // The count is the sentence, so the count is what the row shows.
  // A ROW THAT FAILS WITH NO OUTPUT IS ITSELF A FAILURE TO REPORT. An exit code with no sentence reads as a
  // verdict and gets believed - four "red gates" tonight were a missing script name in the wrong package.json,
  // printing nothing and exiting 1. A gate that cannot say why it refused is not reporting a red, it is
  // reporting an accident, and the row says so in those words instead of showing a blank.
  //
  // AND A ROW THAT PASSES WITH NO OUTPUT IS NOT A PASS. Exit 0 with nothing on either stream is what a script
  // that never ran looks like from here: a missing command, an interpreter that swallowed its argument list, a
  // check whose only sentence went somewhere the runner does not read. check:api-types was that row until it
  // learned to print its count, and a blank row under a PASS is the one kind of red nobody notices. So silence
  // is a red in both directions, and the row says which direction it came from.
  /**
   * THE HARNESS CONTRACT, READ OUT OF THE GATE'S OWN SOURCE RATHER THAN TYPED NEXT TO IT.
   *
   * On 2026-12-19 the POS lane's gate read `window.__seenRequests` while the harness recorded on
   * `window.__requests`, so every row there printed "the page asked for: nothing" and the gate could never have
   * measured anything. The fix existed on another branch and nobody could see the divergence without a diff.
   *
   * A hand-written "this gate reads __requests" line would become the next thing that lies - the class this
   * programme has spent the day on - so the names are extracted from the script the gate actually runs: comments
   * stripped first, then every `__name` token. A gate that reads nothing says so, which is the sentence that would
   * have caught this the day it landed.
   */
  function harnessContract(gate) {
    const command = SCRIPTS[gate] ?? '';
    // THE SCRIPT IS NOT THE LAST TOKEN: most commands are `node <script> --widths 1440,390`. The first token that
    // ends in a script extension is the file the gate runs.
    const named = command.match(/[\w./-]+\.(?:mjs|js|ts|tsx)/);
    if (!named) return 'no script file in its command';
    const file = [resolve(WEB_DIR, named[0]), resolve(WEB_DIR, '../..', named[0])].find((p) =>
      existsSync(p),
    );
    if (!file) return 'its script file was not found';
    const source = readFileSync(file, 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/(^|[^:])\/\/.*$/gm, '$1');
    const names = [...new Set(source.match(/\b__[A-Za-z][A-Za-z0-9_]*\b/g) ?? [])].sort();
    return names.length ? `reads ${names.join(', ')}` : 'reads no window global';
  }

  const spoke = result.stdout.trim() !== '' || result.stderr.trim() !== '';
  const tail = (
    filesRead !== null
      ? `tsc read ${filesRead} project file(s)`
      : !spoke
        ? 'NO OUTPUT - a row must say what it measured; check the script name and its interpreter'
        : (result.stdout.trim().split('\n').pop() ?? result.stderr.trim().split('\n').pop() ?? '')
  ).slice(0, 110);
  results.push({ gate, ...v, seconds });
  console.log(
    `${RECORDERS.has(gate) ? 'RECORDED' : v.kind === 'could-not-run' ? 'NOT-RUN' : v.kind === 'not-applicable' ? 'N/A' : v.pass ? 'PASS' : 'FAIL'}  ${gate.padEnd(16)} ${v.why.padEnd(28)} ${seconds}s  ${tail} | harness: ${contract}`,
  );
  console.log(`      cmd: ${SCRIPTS[gate] ?? '(no script of that name in apps/web/package.json)'}`);
  if (filesRead !== null) console.log(`      files: tsc read ${filesRead} project file(s)`);
}

const notRun = results.filter((r) => r.kind === 'could-not-run');
const notApplicable = results.filter((r) => r.kind === 'not-applicable');
const failed = results.filter(
  (r) => !r.pass && r.kind !== 'could-not-run' && r.kind !== 'not-applicable',
);
console.log('');
console.log(
  `${results.length} gates run, ${results.length - failed.length - notRun.length - notApplicable.length} pass, ${failed.length} fail, ${notRun.length} could not run, ${notApplicable.length} not applicable, on commit ${HEAD.slice(0, 12)} tree ${TREE.slice(0, 12)}`,
);
if (notApplicable.length) {
  // Printed, not swallowed: a row that did not apply here is a row nobody verified, and the reason is the
  // difference between "not this machine" and "not this tree".
  for (const n of notApplicable) console.log(`  not applicable: ${n.gate} (${n.why})`);
}
if (notRun.length) {
  // Printed before the reds because a row that could not run is the one a reader will mistake for a
  // code defect, and the reason is the whole value of the row.
  for (const n of notRun) console.log(`  could-not-run: ${n.gate} (${n.why})`);
}
if (failed.length) {
  for (const f of failed) console.log(`  red: ${f.gate} (${f.why})`);
}
// A run with a row that could not execute is not a green run: the point of the third category is that
// nobody can call the tree verified while a check on it never happened.
// THE RECORD, SO A ROW CAN BE CHECKED AGAINST THE RUN THAT PRODUCED IT.
try {
  writeFileSync(
    '/tmp/gate-run.json',
    `${JSON.stringify({ ...RUN_STAMP, finished: new Date().toISOString(), rows: results }, null, 2)}\n`,
  );
} catch {
  // A record that cannot be written does not change the verdict; the stamp is already on stdout.
}
console.log(
  `gate runner stamp: ${RUN_STAMP.sha} tree ${RUN_STAMP.tree} finished ${new Date().toISOString()} rows=${results.length} pass=${results.filter((r) => r.pass).length} fail=${failed.length} not-run=${notRun.length}`,
);
if (failed.length || notRun.length) process.exit(1);

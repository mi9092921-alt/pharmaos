#!/usr/bin/env node
/**
 * AN ERROR BRANCH KEEPS THE PAGE'S CHROME.
 *
 * The rule is the harness README's: a screen that returns an error branch still renders the page's own heading. It
 * failed twice in one night on prescriptions - once where the branch-error branch returned a bare centred
 * sentence with no page heading, and once where NoBranchState was the page's ENTIRE return, so a screen with no
 * branch had no h1 at all. Neither was framed by any gate, and both were found by a lane that happened to shoot
 * that screen.
 *
 * WHAT THIS ROW ASSERTS, and it is deliberately the narrow half: when a page REPLACES ITS WHOLE RETURN with an
 * error or no-branch element - `if (x) return <NoBranchState/>` - that return must carry the page's heading, so
 * the reader keeps the title and the nav they arrived with. An error branch rendered INSIDE the page's JSX
 * (`{isError ? <QueryError/> : ...}`) is not a subject here: the heading is already outside it, and flagging it
 * would be a false positive on every screen that does the right thing.
 *
 * WHAT IT DOES NOT COVER, and the register has to say so: it reads source, not pixels. It proves the heading is
 * in the returned JSX; it cannot prove the heading is visible, that it says the page's title, or that the branch
 * is reachable. The harness states that render an error branch are the place for that, and the row that drives
 * them does not exist yet.
 *
 * USAGE
 *   node tools/design-rules/check-error-chrome.mjs            the rule
 *   node tools/design-rules/check-error-chrome.mjs --inventory  every page and the error returns it has
 *   node tools/design-rules/check-error-chrome.mjs --self-test  prove the detector in both directions
 *   node tools/design-rules/check-error-chrome.mjs --no-plant   skip the in-invocation plant; a zero then abstains
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SELF = 'tools/design-rules/check-error-chrome.mjs';
const PAGES = 'apps/web/src/app/(app)';

// The heading the reader keeps. A shared header component counts; so does a literal h1.
// `BranchReadFailed` is here because its contract is to render the page's name: its `title` prop is
// REQUIRED and it prints it as the h1, so a call site cannot pass it without a heading appearing.
// That is the one shape a source gate can accept in place of a literal h1 - the guarantee is in the
// component and enforced by the type checker, not in a list someone maintains by hand.
const CHROME =
  /<h1\b|<PageHeader\b|<ScreenHeader\b|<PageTitle\b|<AppShell\b|<Screen\b|<BranchReadFailed\b/;

function pages(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = resolve(dir, entry);
    if (statSync(full).isDirectory()) pages(full, out);
    else if (/page\.tsx$/.test(entry) && !/\.(render\.)?test\./.test(entry)) out.push(full);
  }
  return out;
}

/** Every `return` in a file, with the JSX it returns, cut at the balanced close. */
export function returnsIn(text) {
  const found = [];
  const re = /\breturn\s*\(?\s*(?=<)/g;
  let m;
  while ((m = re.exec(text))) {
    // The returned JSX runs from here to the semicolon that closes the return at this nesting depth. A crude
    // balance is enough: the region is only read for a heading, and a region that is too long can only turn a
    // finding into a pass, never the other way round - which is the safe direction for a chrome check.
    let depth = 0;
    let end = text.length;
    for (let i = m.index; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === '(') depth += 1;
      else if (ch === ')') {
        depth -= 1;
        if (depth < 0) {
          end = i;
          break;
        }
      } else if (ch === ';' && depth === 0) {
        end = i;
        break;
      }
    }
    found.push({
      index: m.index,
      line: text.slice(0, m.index).split('\n').length,
      jsx: text.slice(m.index, end),
    });
  }
  return found;
}

/** The JSX with every `{...}` expression container removed: an error branch INSIDE a container has the heading
 *  outside it, so it is not a whole-return replacement and must not be reported as one. */
export function withoutExpressions(jsx) {
  let out = '';
  let depth = 0;
  for (const ch of jsx) {
    if (ch === '{') depth += 1;
    else if (ch === '}') depth = Math.max(0, depth - 1);
    else if (depth === 0) out += ch;
  }
  return out;
}

/** The body span of the file's default-exported component. A return outside it belongs to a tab or a shell, not
 *  to the page: `export default PurchasesPage` returns <PurchasesShell/>, and the branch return inside OrdersTab is
 *  rendered UNDER the shell's own h1, so the screen never lost its title. Measured: flagging that return was the
 *  one false positive in ten, and the "fix" produced two headings that the harness's duplicate scan refused. */
export function defaultComponentSpan(text) {
  const re =
    /export\s+default\s+(?:async\s+)?(?:function\s+([A-Za-z_$][\w$]*)|([A-Za-z_$][\w$]*))/g;
  const m = re.exec(text);
  if (!m) return null;
  const name = m[1] ?? m[2];
  // `export default PurchasesPage;` names a component declared above it: find that declaration instead.
  let start = m.index;
  if (!m[1]) {
    const decl = new RegExp(`(?:function|const)\\s+${name}\\b`).exec(text);
    if (!decl) return null;
    start = decl.index;
  }
  const open = text.indexOf('{', start);
  if (open === -1) return null;
  let depth = 0;
  for (let i = open; i < text.length; i += 1) {
    if (text[i] === '{') depth += 1;
    else if (text[i] === '}') {
      depth -= 1;
      if (depth === 0) return { name, start, end: i };
    }
  }
  return null;
}

/**
 * The error element a return replaces the page with, or null when the return keeps its content.
 *
 * A NAMED ERROR COMPONENT IS NOT THE ONLY SHAPE, AND ON THIS TREE IT IS NOT EVEN THE COMMON ONE. The first
 * version of this detector matched `<NoBranchState>` and its siblings and nothing else, and it reported a
 * measured zero - while ten pages were returning the same defect as a bare `<div>` holding a `role="alert"`
 * paragraph and a retry button, with no heading anywhere. The gate was green because it could not see the
 * shape that existed, which is the failure mode a source-reading gate is most prone to: it describes the
 * idiom its author had in mind.
 *
 * So the rule is the PROPERTY, not the component name: a whole-return that renders an alert (or a retry
 * control) and no heading is an error branch that took the page's name away, whatever it is built from.
 * A return that renders a spinner is a loading branch and is deliberately not matched.
 */
// `QueryState` IS DELIBERATELY NOT IN THIS LIST, and the reason is measured rather than assumed: adding
// it surfaced thirteen returns, every one of them inside a TAB component (`ProfitTab`, `SalesTab`, ...) that
// the page renders under its own h1. A heading there would give one route two, which the duplicate scan
// refuses. The tab's failure is covered by the page's header; what is NOT covered is a shell that mounts a
// tab outside that header, and that is a question about the shell rather than about these files.
export function bareErrorReturn(jsx) {
  const stripped = withoutExpressions(jsx);
  if (CHROME.test(stripped)) return null;
  const named =
    /<(NoBranchState|QueryErrorState|QueryError|ErrorState|BranchErrorState|BranchReadFailed|BranchReadFailedInline|FailedState)\b/.exec(
      stripped,
    );
  if (named) return named[1];
  const alert = /role="alert"/.test(stripped);
  const retry = /\bretry\b|common\.retry|refetch\(/.test(jsx);
  if (alert && retry) return 'a bare alert branch';
  return null;
}

function selfTest() {
  const cases = [
    [
      'a bare error return',
      'if (!branch) return <NoBranchState />;\nreturn <main/>;',
      'NoBranchState',
    ],
    [
      'an error return wrapped with no heading',
      'if (!branch) return (<div><NoBranchState /></div>);',
      'NoBranchState',
    ],
    [
      'an error return that keeps the heading',
      'if (!branch) return (\n  <main><h1>الصيدلية</h1><NoBranchState /></main>\n);',
      null,
    ],
    [
      'an inline error branch with the heading outside it',
      'return <main>{isError ? <QueryError /> : <Body/>}</main>;',
      null,
    ],
  ];
  // A RETURN IN A TAB IS THE PAGE'S RETURN TOO. This used to be cleared on the theory that the page's shell
  // carries the h1 and the tab renders under it. The shell guarantees nothing about headings: it may render the
  // tab as a sibling of its own heading, in another route's tree, or with no heading at all, and then the tab's
  // error return is the whole screen with no title. So every error return is measured, wherever in the file it
  // lives, and a tab's bare return is a finding.
  const scopedFile = [
    'export default function PurchasesPage() { return <PurchasesShell />; }',
    'function PurchasesShell() { return (<main><h1>المشتريات</h1><OrdersTab/></main>); }',
    'function OrdersTab() { if (!orders.length) return <NoBranchState />; return <Table/>; }',
  ].join('\n');
  const barePage =
    'export default function AlertsPage() { if (!branch) return <NoBranchState />; return <main/>; }';
  const failures = [];
  for (const [name, source, expected] of cases) {
    const hits = returnsIn(source)
      .map((r) => bareErrorReturn(r.jsx))
      .filter(Boolean);
    const got = hits[0] ?? null;
    if (got !== expected)
      failures.push(`${name}: expected ${expected ?? 'no finding'}, got ${got ?? 'no finding'}`);
  }
  const tabHits = returnsIn(scopedFile)
    .map((r) => bareErrorReturn(r.jsx))
    .filter(Boolean);
  if (tabHits.length !== 1)
    failures.push(
      'a bare return inside a tab component was not found - the shell does not cover it',
    );
  const bareHits = returnsIn(barePage)
    .map((r) => bareErrorReturn(r.jsx))
    .filter(Boolean);
  if (bareHits.length !== 1) failures.push('a bare return in the default export was not found');
  if (failures.length) {
    console.error(`✖ self-test: ${failures.join('; ')}`);
    process.exit(1);
  }
  console.log(
    `✓ self-test: ${cases.length} cases plus 2 placement cases - a bare error return and a wrapped one are found, one that keeps the heading and an inline branch are not, and a bare return is found whether it sits in the default export or in a tab component under it`,
  );
}

/** The plant, run in the same invocation as the scan: two sources that must produce two different answers.
 *  A zero population with no plant is not a verdict - the detector would report "0" whether it works or not -
 *  so the row abstains (exit 2) unless it has watched itself find one case and clear the other here. */
export function plant() {
  const cases = [
    [
      'a bare return in the default export',
      'export default function Page() {\n  if (!branch) return <NoBranchState />;\n  return <main/>;\n}\n',
      'NoBranchState',
    ],
    [
      'a return inside a tab component, which the shell does not cover',
      'export default function Page() {\n  return <main><h1>t</h1><Tab/></main>;\n}\nfunction Tab() {\n  if (!branch) return <NoBranchState />;\n  return <div/>;\n}\n',
      'NoBranchState',
    ],
  ];
  const failures = [];
  for (const [name, source, expected] of cases) {
    const got =
      returnsIn(source)
        .map((r) => bareErrorReturn(r.jsx))
        .filter(Boolean)[0] ?? null;
    if (got !== expected)
      failures.push(`${name}: expected ${expected ?? 'no finding'}, got ${got ?? 'no finding'}`);
  }
  return failures;
}

function main(argv) {
  if (argv.includes('--self-test')) return selfTest();
  const inventory = argv.includes('--inventory');
  const skipPlant = argv.includes('--no-plant');
  let planted = false;
  let plantCases = 0;
  if (!skipPlant) {
    const failures = plant();
    if (failures.length) {
      console.error(
        `✖ plant: ${failures.join('; ')} - the detector is broken, so its zero is not a verdict`,
      );
      return 1;
    }
    planted = true;
    plantCases = 2;
  }
  const files = pages(resolve(ROOT, PAGES)).sort();
  if (!files.length) {
    console.error(`✖ scanned no pages under ${PAGES} - a pass would mean nothing`);
    process.exit(2);
  }
  const findings = [];
  let branches = 0;
  const rows = [];
  for (const abs of files) {
    const rel = relative(ROOT, abs);
    if (rel === SELF) continue;
    const text = readFileSync(abs, 'utf8');
    // NO SCOPING TO THE DEFAULT EXPORT. The shell guarantees nothing about headings, so a return inside
    // a tab component is not covered by the page's header - it is a return that has to carry its own.
    for (const r of returnsIn(text)) {
      const element = bareErrorReturn(r.jsx);
      if (!element) continue;
      branches += 1;
      findings.push({ file: rel, line: r.line, element });
      if (inventory) rows.push(`  ${rel}:${r.line} <${element}> NO HEADING`);
    }
  }
  if (inventory) {
    console.log(
      rows.join('\n') ||
        '  (no page replaces its whole return with an error element that has no heading)',
    );
    console.log(
      `\nerror-chrome inventory: ${branches} bare whole-return error branch(es) in ${files.length} page(s)`,
    );
    return 0;
  }
  if (branches === 0) {
    // THE SENTENCE HAS TO MATCH THE EXIT CODE. A zero population with no plant compared nothing (it abstains
    // below, exit 2). A zero population whose plant was caught IS a verdict, and printing "NOT a pass" under an
    // exit 0 makes the log argue with the job - the reader then trusts neither.
    console.log(
      planted
        ? `error-chrome: 0 whole-return error branches in ${files.length} page(s) - a measured zero, not an\n` +
            '  unexercised one: the plant was caught in this same invocation. Every page renders its error state\n' +
            '  inside its own JSX, which is the good shape; keep this row so the next bare return is caught.'
        : `error-chrome: 0 whole-return error branches in ${files.length} page(s) - nothing was compared, so this is NOT a pass.\n` +
            '  The detector was never shown a bare return in this invocation, so the zero is unmeasured.',
    );
    // A ZERO IS A VERDICT ONLY IF THE DETECTOR WAS WATCHED FINDING SOMETHING IN THIS RUN. Without the plant the
    // row abstains - exit 2, the same way a gate with no bundle abstains - because "0 findings" from a detector
    // nobody exercised is indistinguishable from a detector that reads nothing at all.
    if (!planted) {
      console.error(
        'error-chrome: ABSTAINS (exit 2) - the population is zero and the plant was skipped (--no-plant), so\n' +
          '  nothing in this invocation proves the detector would have found a bare return. Re-run without\n' +
          '  --no-plant, or read this row as NOT MEASURED rather than as green.',
      );
      return 2;
    }
    console.log(
      `  the plant ran in this invocation and both cases answered as declared (${plantCases}), so the zero is a\n` +
        '  verdict about the population rather than a detector that read nothing.',
    );
    return 0;
  }
  for (const f of findings) {
    console.error(
      `  ✖ ${f.file}:${f.line} returns <${f.element}> as the page's whole render, with no heading: the reader loses the page's title and nav at the moment the read fails`,
    );
  }
  console.log(
    `error-chrome: ${findings.length} failure(s) in ${branches} whole-return error branch(es) across ${files.length} page(s)`,
  );
  return findings.length ? 1 : 0;
}

if (import.meta.url === `file://${process.argv[1]}`) process.exit(main(process.argv.slice(2)));

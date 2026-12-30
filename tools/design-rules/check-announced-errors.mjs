#!/usr/bin/env node
/**
 * AN ERROR MESSAGE THAT IS PAINTED AND NOT ANNOUNCED IS HALF AN ERROR MESSAGE.
 *
 * THE INSTANCE, 2026-12-20. `packages/ui/src/query-state.tsx` was given role="alert", and every page
 * that had grown its own error branch was left silent beside it. The app-administration lane's textual
 * scan found nineteen rendered `formatApiErrorMessage(` / `formatLoadErrorMessage(` calls in fifteen
 * files; /users had two of them, which is how the original defect survived a fix on the primitive. A
 * screen reader hears nothing from any of them, so the one state that exists to say the screen failed
 * is silence.
 *
 * WHAT THIS GATE DOES, AND WHY IT IS AN AST RATHER THAN A REGEX. It parses each `.tsx` with the
 * TypeScript compiler, finds every call to those two functions, and asks where the value goes:
 *
 *   render   the call sits inside a JSX expression container that is a CHILD of an element - it is
 *            painted text. Walk the ancestors; if none carries role="alert" / role="status" /
 *            role="alertdialog" / role="log" / role="timer" or any aria-live, it is a FINDING.
 *   prop     the call is the value of a JSX attribute. `errorText=` on QueryState and `error=` on
 *            QueryError and Field are announced by those components and are printed OK; any other
 *            component this gate cannot see into is printed as NOT MEASURED, not as a pass.
 *   code     the call is in plain code - a toast, a setState, a return, a variable. Printed as a
 *            population with counts, because a gate that silently ignores 90 of 120 call sites is
 *            reporting a truth about a smaller thing than the reader assumes.
 *
 * The textual scan that found the nineteen could not tell a message inside an ancestor live region from
 * one beside it, and it counted toasts and state setters as hits. This reads the tree, so a message
 * wrapped in a live region is cleared, a message in a sibling is not, and the blind spots are named on
 * every run instead of being mistaken for coverage.
 *
 * A GATE THAT FINDS N OF A KIND PRINTS ALL N, with the count on the first line.
 *
 * `--self-test` proves the reader both ways in memory: an unannounced message must be caught, the same
 * message inside role="alert" must be cleared, and a prop to a component that announces must not be
 * flagged. A gate that has only ever said "clean" cannot be told from one that is broken.
 *
 * Usage: node tools/design-rules/check-announced-errors.mjs [--self-test] [--root <dir>]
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
const FORMATTERS = new Set(['formatApiErrorMessage', 'formatLoadErrorMessage']);
/** Elements that are themselves the live region, or that render their message inside one. */
const LIVE_ROLES = new Set(['alert', 'status', 'alertdialog', 'log', 'timer']);
const ANNOUNCING_COMPONENTS = {
  QueryState: ['errorText'],
  QueryError: ['error'],
  Field: ['error'],
};
/**
 * PROPS A PERSON CHECKED BY HAND, because the component's own markup is the announcement and this gate
 * cannot see into another file. Each one names the file and what it renders, so the claim is auditable
 * and the row stops being a NOT MEASURED that every run has to re-earn.
 */
const CHECKED_BY_HAND = {
  'PosDrawerGate.error':
    'checked 2026-12-20: apps/web/src/components/pos-drawer-gate.tsx renders the prop in ' +
    '<p role="alert" className="text-sm text-danger">{error}</p> inside its modal, so the sentence the ' +
    'cashier needs is announced when the open-session request fails.',
};

let ts;
try {
  ts = (await import('typescript')).default;
} catch {
  console.error(
    'NOT RUN  typescript is not installed where this script can see it - run pnpm install at the repo root',
  );
  process.exit(2);
}

const attrText = (node) => {
  const init = node.initializer;
  if (!init) return null;
  if (ts.isStringLiteral(init)) return init.text;
  if (ts.isJsxExpression(init) && init.expression && ts.isStringLiteral(init.expression)) {
    return init.expression.text;
  }
  return '(expression)';
};

/** The attributes of a JSX element, whether it is a paired element or a self-closing one. */
function attributesOf(node) {
  if (ts.isJsxElement(node)) return node.openingElement.attributes?.properties ?? [];
  return node.attributes?.properties ?? [];
}

/** Does this JSX element open a live region? */
function elementIsLiveRegion(node) {
  const attrs = attributesOf(node);
  for (const attr of attrs) {
    if (!ts.isJsxAttribute(attr)) continue;
    const name = attr.name.getText();
    if (name === 'aria-live' || name === 'aria-atomic') return true;
    if (name === 'role') {
      const v = attrText(attr);
      if (v && LIVE_ROLES.has(v)) return true;
    }
  }
  return false;
}

const elementName = (node) => {
  const tag = ts.isJsxElement(node) ? node.openingElement.tagName : node.tagName;
  return tag ? tag.getText() : '(fragment)';
};

/** Walk up from a node to the nearest enclosing JSX element that is a live region, if any. */
function enclosingLiveRegion(node) {
  for (let n = node.parent; n; n = n.parent) {
    if (ts.isJsxElement(n) || ts.isJsxSelfClosingElement(n)) {
      if (elementIsLiveRegion(n)) return elementName(n);
    }
  }
  return null;
}

/** The element whose children hold this expression, for the report. */
function enclosingElement(node) {
  for (let n = node.parent; n; n = n.parent) {
    if (ts.isJsxElement(n)) return elementName(n);
    if (ts.isJsxSelfClosingElement(n)) return elementName(n);
  }
  return '(not in jsx)';
}

const FUNCTION_LIKE = (n) =>
  ts.isArrowFunction(n) ||
  ts.isFunctionExpression(n) ||
  ts.isFunctionDeclaration(n) ||
  ts.isMethodDeclaration(n);

function classifyCall(call) {
  let jsxExpression = null;
  for (let n = call.parent; n; n = n.parent) {
    // A CALL INSIDE A CALLBACK IS NOT PAINTED WHERE IT IS WRITTEN. `onClick={() => setError(format(e))}`
    // has a JSX attribute two levels up, but the value goes to state and is rendered somewhere this gate
    // cannot follow; classifying it as a prop claimed a component could not be seen into when no component
    // was involved. A function boundary means the value travels, so it is `code` and counted as such.
    if (FUNCTION_LIKE(n)) return { shape: 'code' };
    if (ts.isJsxExpression(n)) {
      jsxExpression = n;
      break;
    }
    // A call inside an attribute value is a prop even when a ternary hides it: keep walking until a
    // JSX expression turns up, but stop at the element boundary so we do not escape the attribute.
    if (ts.isJsxElement(n) || ts.isJsxSelfClosingElement(n) || ts.isSourceFile(n)) break;
  }
  if (!jsxExpression) return { shape: 'code' };

  // Attribute value?
  const attr = jsxExpression.parent;
  if (ts.isJsxAttribute(attr)) {
    let element = null;
    for (let n = attr.parent; n; n = n.parent) {
      if (ts.isJsxOpeningElement(n) || ts.isJsxSelfClosingElement(n)) {
        element = n;
        break;
      }
    }
    const component = element ? elementName(element) : '(unknown)';
    const propName = attr.name.getText();
    const declared = CHECKED_BY_HAND[`${component}.${propName}`];
    const announced =
      (ANNOUNCING_COMPONENTS[component] ?? []).includes(propName) || Boolean(declared);
    return { shape: 'prop', component, prop: propName, announced, declared };
  }

  // Otherwise it is painted text: a child of an element or a fragment.
  const region = enclosingLiveRegion(call);
  return { shape: 'render', region, element: enclosingElement(call) };
}

function scanText(file, text) {
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const out = { render: [], prop: [], code: [] };
  const visit = (node) => {
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      FORMATTERS.has(node.expression.text)
    ) {
      const where = sf.getLineAndCharacterOfPosition(node.getStart(sf));
      const hit = { file, line: where.line + 1, call: node.expression.text, ...classifyCall(node) };
      out[hit.shape].push(hit);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return out;
}

function scanTree(root) {
  const files = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      if (SKIP.has(name)) continue;
      const p = join(dir, name);
      const st = statSync(p);
      if (st.isDirectory()) walk(p);
      else if (/\.tsx$/.test(name)) files.push(p);
    }
  };
  walk(root);
  const render = [];
  const prop = [];
  const code = [];
  for (const file of files) {
    const rel = relative(root, file);
    const r = scanText(rel, readFileSync(file, 'utf8'));
    render.push(...r.render);
    prop.push(...r.prop);
    code.push(...r.code);
  }
  return { files, render, prop, code };
}

if (argv.includes('--self-test')) {
  const dir = mkdtempSync(join(tmpdir(), 'announced-errors-'));
  const write = (name, body) => writeFileSync(join(dir, name), body);
  write(
    'silent.tsx',
    'export const A = () => <div><p className="text-danger">{formatApiErrorMessage(err)}</p></div>;\n',
  );
  write(
    'announced.tsx',
    'export const B = () => <div><p role="alert">{formatApiErrorMessage(err)}</p></div>;\n',
  );
  write(
    'prop.tsx',
    'export const C = () => <QueryState errorText={formatApiErrorMessage(err)} isEmpty />;\n',
  );
  write(
    'sibling.tsx',
    'export const D = () => <div><span role="status">ok</span><p>{formatApiErrorMessage(err)}</p></div>;\n',
  );
  const silent = scanText('silent.tsx', readFileSync(join(dir, 'silent.tsx'), 'utf8')).render;
  const announced = scanText(
    'announced.tsx',
    readFileSync(join(dir, 'announced.tsx'), 'utf8'),
  ).render;
  const prop = scanText('prop.tsx', readFileSync(join(dir, 'prop.tsx'), 'utf8')).prop;
  const sibling = scanText('sibling.tsx', readFileSync(join(dir, 'sibling.tsx'), 'utf8')).render;
  rmSync(dir, { recursive: true, force: true });
  const caught = silent.length === 1 && !silent[0].region;
  const cleared = announced.length === 1 && announced[0].region === 'p';
  const propOk = prop.length === 1 && prop[0].announced === true;
  const siblingCaught = sibling.length === 1 && !sibling[0].region;
  console.log(
    `  silent message:   wanted 1 unannounced, got ${silent.length} with region ${silent[0]?.region ?? 'none'} - ${caught ? 'caught' : 'MISSED'}`,
  );
  console.log(
    `  role=alert:       wanted cleared, got ${announced.length} with region ${announced[0]?.region ?? 'none'} - ${cleared ? 'cleared' : 'FLAGGED A LIVE REGION'}`,
  );
  console.log(
    `  prop to QueryState: wanted announced, got ${prop.length} announced=${prop[0]?.announced} - ${propOk ? 'cleared' : 'FLAGGED'}`,
  );
  console.log(
    `  live sibling:     wanted still unannounced, got ${sibling.length} with region ${sibling[0]?.region ?? 'none'} - ${siblingCaught ? 'caught' : 'MISSED (a region in a sibling is not an ancestor)'}`,
  );
  const ok = caught && cleared && propOk && siblingCaught;
  console.log(
    ok ? '\nSELF-TEST OK: the reader follows ancestors, not proximity' : '\nSELF-TEST FAILED',
  );
  process.exit(ok ? 0 : 2);
}

const { files, render, prop, code } = scanTree(ROOT);
const findings = render.filter((r) => !r.region);
const announcedRender = render.filter((r) => r.region);
const propOk = prop.filter((p) => p.announced);
const propUnknown = prop.filter((p) => !p.announced);

console.log(
  `announced-errors: ${findings.length} unannounced message(s) in ${files.length} file(s)`,
);
for (const f of findings) {
  console.log(
    `  ${f.file}:${f.line}  ${f.call}(...) painted in <${f.element}> with no live region above it`,
  );
}
console.log(
  `\npopulation: ${render.length} painted message(s), ${announcedRender.length} already inside a live region, ` +
    `${findings.length} not; ${prop.length} passed as a prop, ${propOk.length} to a component that announces, ` +
    `${propUnknown.length} to a component this gate cannot see into; ${code.length} in plain code (toast / setState / return).`,
);
if (propUnknown.length) {
  const grouped = new Map();
  for (const p of propUnknown) {
    const key = `${p.component}.${p.prop}`;
    grouped.set(key, (grouped.get(key) ?? 0) + 1);
  }
  console.log('  NOT MEASURED - a prop on a component this gate cannot see into:');
  for (const [key, count] of [...grouped].sort((a, b) => b[1] - a[1]))
    console.log(`    ${key} x${count}`);
  for (const p of propUnknown) console.log(`      ${p.file}:${p.line}`);
}
if (findings.length) {
  console.error(
    `\nFAIL: ${findings.length} rendered error message(s) sit outside any live region, so a screen reader hears silence ` +
      'from a failure that is painted on screen. Put role="alert" on the element that carries the sentence (or wrap ' +
      'just the sentence in one) - and if the message is one clause of a longer sentence, wrap the clause, not the line.',
  );
  process.exit(1);
}
console.log('announced-errors OK: every painted error message has a live region above it');
process.exit(0);

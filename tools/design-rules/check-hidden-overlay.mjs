#!/usr/bin/env node
/**
 * A WRAPPER THAT HIDES AN OVERLAY IS A DEAD CONTROL - WHEN THE TRIGGER LIVES OUTSIDE IT.
 *
 * THE INSTANCE, 2026-12-20. The POS page hid its drawer gate at 390 with `max-sm:hidden` on a div around
 * the whole `PosDrawerGate`, and `Modal` renders inline rather than through a portal. The cashier pressed
 * the bar's «افتح الوردية» - a control OUTSIDE that div - and the dialog mounted inside a `display:none`
 * subtree. Nothing appeared: no dialog, no sentence, no way out, on the till, at the width a phone
 * actually is. It was found by shooting a state whose assertion was green at both widths, because the
 * assertion read the DOM and the DOM had the dialog.
 *
 * THE RULE, AND THE HALF THAT MAKES IT USABLE. A hidden wrapper around an overlay is only a defect when
 * the trigger lives somewhere else. If the trigger is inside the same wrapper, the trigger and the thing
 * it opens disappear together and there is no press that does nothing - which is the case for all four
 * hidden wrappers that hold a Popover on this tree. So the gate fails on "the overlay is opened from
 * outside it", and says which side the trigger was on.
 *
 * TWO SHAPES, AND THE SECOND IS THE ONE THAT ACTUALLY HAPPENED:
 *   1. the overlay element is in the wrapper - a `Modal`, `Popover`, `role="dialog"`, a `fixed inset-0`
 *      layer. Its trigger is outside if its open state is passed in (`open={gateOpen}`,
 *      `onOpenChange={setGateOpen}`) with a value that is not a literal, or if the wrapper holds no
 *      control at all.
 *   2. the wrapper holds a COMPONENT that renders an overlay in its own markup - `PosDrawerGate`, a
 *      lane's own dialog wrapper - and the wrapper passes that component its open state. The overlay is
 *      in another file, so a gate that only looked for overlay elements in the subtree would have passed
 *      the exact defect this file exists for. The component index below is why it does not.
 *
 * WHAT IT CANNOT SEE, printed on every run rather than left looking green: an overlay opened from a store
 * or a context read inside the component, and a trigger that lives in a sibling component in another file
 * from the wrapper. Both would be judged by the wrapper's own subtree and the component's own props.
 *
 * A GATE THAT FINDS N OF A KIND PRINTS ALL N, with the count on the first line, and prints what it cleared
 * with the reason it cleared it.
 *
 * `--self-test` proves the reader both ways in memory: a trigger-outside case is caught, a trigger inside
 * the same wrapper is cleared, a `trigger` prop is cleared, a component that renders an overlay and takes
 * its open state from the wrapper is caught, and a hidden wrapper with no overlay is cleared. A gate that
 * has only ever said "clean" cannot be told from one that is broken.
 *
 * Usage: node tools/design-rules/check-hidden-overlay.mjs [--self-test] [--root <dir>]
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
const HIDING_TOKEN = /^(?:max-)?(?:sm|md|lg|xl|2xl)?:?hidden$/;
const OVERLAY_COMPONENT =
  /(Modal|Dialog|Drawer|Sheet|Toast|Toaster|Popover|AlertDialog|Overlay|Palette|Lightbox|Scrim|Popconfirm|CommandMenu)$/;
const OPEN_PROPS = new Set(['open', 'isOpen', 'onOpenChange', 'onClose', 'setOpen']);
const CONTROL_TAGS = new Set(['button', 'Button', 'a', 'input', 'select', 'textarea']);

let ts;
try {
  ts = (await import('typescript')).default;
} catch {
  console.error(
    'NOT RUN  typescript is not installed where this script can see it - run pnpm install at the repo root',
  );
  process.exit(2);
}

const attrsOf = (node) =>
  (ts.isJsxElement(node) ? node.openingElement.attributes : node.attributes)?.properties ?? [];
const tagOf = (node) =>
  ts.isJsxElement(node) ? node.openingElement.tagName.getText() : node.tagName.getText();
const attrValue = (attr, sf) => {
  const init = attr.initializer;
  if (!init) return { text: '', literal: true };
  if (ts.isStringLiteral(init)) return { text: init.text, literal: true };
  return { text: init.getText(sf), literal: false };
};

function classNameOf(node, sf) {
  for (const attr of attrsOf(node)) {
    if (!ts.isJsxAttribute(attr) || attr.name.getText() !== 'className') continue;
    const init = attr.initializer;
    if (!init) return '';
    return ts.isStringLiteral(init) ? init.text : init.getText(sf);
  }
  return '';
}

function hides(node, sf) {
  return classNameOf(node, sf)
    .split(/\s+/)
    .map((token) => token.replace(/['"`{}$]/g, ''))
    .some((token) => HIDING_TOKEN.test(token));
}

function isOverlay(node, sf) {
  const tag = tagOf(node);
  if (OVERLAY_COMPONENT.test(tag)) return `component ${tag}`;
  for (const attr of attrsOf(node)) {
    if (!ts.isJsxAttribute(attr)) continue;
    const name = attr.name.getText();
    const { text } = attrValue(attr, sf);
    if (name === 'role' && /^(alertdialog|dialog)$/.test(text)) return `role=${text}`;
    if (name === 'className' && /fixed inset-0/.test(text)) return 'fixed inset-0 layer';
  }
  return null;
}

/** Pass 1: which components render an overlay, and which of them take their open state as a prop. */
function indexComponents(sf, into) {
  const consider = (name, body) => {
    if (!name || !body) return;
    let rendersOverlay = false;
    // A COMPONENT THAT RENDERS ITS OWN TRIGGER IS NOT OPENED FROM OUTSIDE. InventoryRowActions renders a
    // Popover and the button that opens it, so a wrapper around the whole component holds the trigger even
    // though nothing at the wrapper's own level looks interactive. Without this the gate charged two
    // correct screens for a control it could not see across a file boundary.
    let hasOwnControl = false;
    const walk = (n) => {
      if (ts.isJsxElement(n) || ts.isJsxSelfClosingElement(n)) {
        if (isOverlay(n, sf)) rendersOverlay = true;
        const tag = tagOf(n);
        const attrs = attrsOf(n);
        const interactive =
          CONTROL_TAGS.has(tag) ||
          attrs.some(
            (attr) =>
              ts.isJsxAttribute(attr) &&
              attr.name.getText() === 'role' &&
              attrValue(attr, sf).text === 'button',
          ) ||
          attrs.some(
            (attr) =>
              ts.isJsxAttribute(attr) &&
              /^on(Click|MouseDown|KeyDown|Submit)/.test(attr.name.getText()),
          );
        if (interactive) hasOwnControl = true;
      }
      ts.forEachChild(n, walk);
    };
    walk(body);
    if (!rendersOverlay) return;
    const openProps = new Set();
    const first = body.parameters?.[0];
    const members = first?.type && ts.isTypeLiteralNode(first.type) ? first.type.members : [];
    for (const m of members) {
      const propName = m.name?.getText?.();
      if (propName && OPEN_PROPS.has(propName.replace(/\?$/, '')))
        openProps.add(propName.replace(/\?$/, ''));
    }
    into.set(name, { rendersOverlay: true, openProps, hasOwnControl });
  };
  const visit = (node) => {
    if (ts.isFunctionDeclaration(node) && node.name && node.body)
      consider(node.name.getText(), node.body);
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      const init = node.initializer;
      if (ts.isArrowFunction(init) || ts.isFunctionExpression(init))
        consider(node.name.getText(), init);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
}

/** Pass 2: what a hidden wrapper holds, and whether the thing it holds is opened from above. */
function inspect(wrapper, sf, components) {
  const overlays = [];
  const controls = [];
  const outsideState = [];
  let triggerProp = false;
  const visit = (node) => {
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = tagOf(node);
      const attrs = attrsOf(node);
      const direct = isOverlay(node, sf);
      const indexed = !direct ? components.get(tag) : null;
      const viaComponent = indexed?.rendersOverlay ? `component ${tag}` : null;
      if (direct || viaComponent) {
        overlays.push({
          what: direct ?? viaComponent,
          ownTrigger: indexed?.hasOwnControl ?? false,
        });
        for (const attr of attrs) {
          if (!ts.isJsxAttribute(attr)) continue;
          const name = attr.name.getText();
          // A `trigger` prop IS a trigger inside the wrapper: the element the user presses is passed in
          // here, so it disappears with the overlay instead of surviving it.
          if (name === 'trigger') {
            triggerProp = true;
            continue;
          }
          if (!OPEN_PROPS.has(name)) continue;
          const { text, literal } = attrValue(attr, sf);
          if (!literal && text)
            outsideState.push(`${name}=${text.replace(/^\{|\}$/g, '').slice(0, 40)}`);
        }
      }
      const interactive =
        CONTROL_TAGS.has(tag) ||
        attrs.some(
          (attr) =>
            ts.isJsxAttribute(attr) &&
            attr.name.getText() === 'role' &&
            attrValue(attr, sf).text === 'button',
        ) ||
        attrs.some(
          (attr) =>
            ts.isJsxAttribute(attr) &&
            /^on(Click|MouseDown|KeyDown|Submit)/.test(attr.name.getText()),
        );
      if (interactive && !direct) controls.push(tag);
    }
    ts.forEachChild(node, visit);
  };
  ts.forEachChild(wrapper, visit);
  return { overlays, controls, outsideState: [...new Set(outsideState)], triggerProp };
}

function scanText(file, text, components) {
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  indexComponents(sf, components);
  const failed = [];
  const cleared = [];
  const visit = (node) => {
    if (ts.isJsxElement(node) && hides(node, sf)) {
      const { overlays, controls, outsideState, triggerProp } = inspect(node, sf, components);
      if (overlays.length) {
        const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
        const record = {
          file,
          line: line + 1,
          cls: classNameOf(node, sf).replace(/\s+/g, ' ').slice(0, 60),
          overlays: [...new Set(overlays.map((o) => o.what))],
        };
        if (outsideState.length) {
          failed.push({
            ...record,
            trigger: 'outside',
            why: `its open state is passed in (${outsideState.join(', ')}), so the control that opens it is not in this wrapper`,
          });
        } else if (overlays.some((o) => o.ownTrigger)) {
          cleared.push({
            ...record,
            trigger: 'inside',
            why: 'the component renders the overlay and the control that opens it, so the trigger is in this wrapper',
          });
        } else if (controls.length === 0 && !triggerProp) {
          failed.push({
            ...record,
            trigger: 'nowhere',
            why: 'no control in this wrapper can open it, so it can only be opened from outside',
          });
        } else {
          const how = triggerProp
            ? 'the overlay takes its trigger as a prop, so the trigger travels with it'
            : `a control in the same wrapper (${[...new Set(controls)].slice(0, 3).join(', ')}) opens it`;
          cleared.push({ ...record, trigger: 'inside', why: how });
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return { failed, cleared };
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
  // THE INDEX IS BUILT FROM THE WHOLE TREE FIRST, so a wrapper in one file can be judged against a
  // component defined in another - which is the shape the POS defect had.
  const sources = files.map((f) => ({ file: relative(root, f), text: readFileSync(f, 'utf8') }));
  const components = new Map();
  for (const s of sources)
    indexComponents(
      ts.createSourceFile(s.file, s.text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX),
      components,
    );
  const failed = [];
  const cleared = [];
  for (const s of sources) {
    const r = scanText(s.file, s.text, components);
    failed.push(...r.failed);
    cleared.push(...r.cleared);
  }
  return { files, failed, cleared, components };
}

if (argv.includes('--self-test')) {
  const dir = mkdtempSync(join(tmpdir(), 'hidden-overlay-'));
  const write = (name, body) => writeFileSync(join(dir, name), body);
  write(
    'outside.tsx',
    'export const A = ({ open, setOpen }) => (\n  <div className="max-sm:hidden">\n    <Modal open={open} onClose={() => setOpen(false)}>x</Modal>\n  </div>\n);\n',
  );
  write(
    'inside.tsx',
    'export const B = () => (\n  <div className="sm:hidden">\n    <Popover trigger={<Button>more</Button>}><div>x</div></Popover>\n  </div>\n);\n',
  );
  write(
    'nowhere.tsx',
    'export const C = () => (\n  <div className="hidden md:block">\n    <Modal open>always</Modal>\n  </div>\n);\n',
  );
  write(
    'none.tsx',
    'export const D = () => (\n  <div className="sm:hidden"><span>x</span></div>\n);\n',
  );
  // The POS shape: the overlay is in another component, and the wrapper passes its open state in.
  write(
    'gate.tsx',
    'export function Gate({ open, onOpenChange }) {\n  return <Modal open={open} onClose={() => onOpenChange(false)}>x</Modal>;\n}\n',
  );
  write(
    'wrapped.tsx',
    'export const E = ({ gateOpen, setGateOpen }) => (\n  <div className="max-sm:hidden">\n    <Gate open={gateOpen} onOpenChange={setGateOpen} />\n  </div>\n);\n',
  );
  const scan = (name) => {
    const components = new Map();
    for (const f of ['gate.tsx', 'wrapped.tsx']) {
      indexComponents(
        ts.createSourceFile(
          f,
          readFileSync(join(dir, f), 'utf8'),
          ts.ScriptTarget.Latest,
          true,
          ts.ScriptKind.TSX,
        ),
        components,
      );
    }
    return scanText(name, readFileSync(join(dir, name), 'utf8'), components);
  };
  const outside = scan('outside.tsx').failed;
  const inside = scan('inside.tsx').cleared;
  const nowhere = scan('nowhere.tsx').failed;
  const none = scan('none.tsx').failed;
  const wrapped = scan('wrapped.tsx').failed;
  rmSync(dir, { recursive: true, force: true });
  const a = outside.length === 1 && outside[0].trigger === 'outside';
  const b = inside.length === 1 && inside[0].trigger === 'inside';
  const c = nowhere.length === 1 && nowhere[0].trigger === 'nowhere';
  const d = none.length === 0;
  const e = wrapped.length === 1 && wrapped[0].trigger === 'outside';
  console.log(
    `  open state from outside:  wanted caught, got ${outside.length} (${outside[0]?.trigger ?? '-'}) - ${a ? 'caught' : 'MISSED'}`,
  );
  console.log(
    `  trigger prop inside:      wanted cleared, got ${inside.length} (${inside[0]?.trigger ?? '-'}) - ${b ? 'cleared' : 'FLAGGED'}`,
  );
  console.log(
    `  nothing inside can open:  wanted caught, got ${nowhere.length} (${nowhere[0]?.trigger ?? '-'}) - ${c ? 'caught' : 'MISSED'}`,
  );
  console.log(
    `  hidden wrapper, no overlay: wanted nothing, got ${none.length} - ${d ? 'cleared' : 'FLAGGED'}`,
  );
  console.log(
    `  overlay in another file:  wanted caught, got ${wrapped.length} (${wrapped[0]?.trigger ?? '-'}) - ${e ? 'caught' : 'MISSED'}`,
  );
  const ok = a && b && c && d && e;
  console.log(
    ok
      ? '\nSELF-TEST OK: the reader asks which side the trigger is on, across files'
      : '\nSELF-TEST FAILED',
  );
  process.exit(ok ? 0 : 2);
}

const { files, failed, cleared, components } = scanTree(ROOT);
console.log(
  `hidden-overlay: ${failed.length} hidden wrapper(s) holding an overlay they cannot open, in ${files.length} file(s)`,
);
for (const f of failed) {
  console.log(
    `  ${f.file}:${f.line}  «${f.cls}» holds ${f.overlays.join(', ')} - trigger: ${f.trigger}`,
  );
  console.log(`      ${f.why}`);
}
if (cleared.length) {
  console.log(`\ncleared, with the reason (${cleared.length}):`);
  for (const c of cleared)
    console.log(
      `  ${c.file}:${c.line}  «${c.cls}» holds ${c.overlays.join(', ')} - trigger inside: ${c.why}`,
    );
}
console.log(
  `\npopulation: every .tsx walked, ${components.size} component(s) indexed as rendering an overlay; what this cannot see is an ` +
    'overlay opened from a store or a context, and a trigger that lives in a sibling component in another file.',
);
if (failed.length) {
  console.error(
    `\nFAIL: ${failed.length} hidden wrapper(s) contain an overlay whose trigger is not inside them. The control survives and the ` +
      'thing it opens does not: the press does nothing. Move the hiding class onto the part that should hide, or move the overlay ' +
      'out of the wrapper.',
  );
  process.exit(1);
}
console.log('hidden-overlay OK: no wrapper hides an overlay it cannot open');
process.exit(0);

// A local ESLint plugin: the design-token rule, enforced at the speed of lint.
//
// Why this exists when there is already a design-system gate. The gate counts the
// backlog and fails only above a ceiling, which is the right shape for a debt
// number but the wrong shape for a rule: a raw value added to a file that is
// already under the ceiling passes the gate silently. Lint runs per file on every
// save and in every `check:all`, so this is where "you may not write this" belongs.
//
// The two work together and must not drift, so both read their patterns from
// tools/design-rules/patterns.mjs.
//
// Ratchet semantics, deliberately the same as harness/icon-order.ratchet.json:
// `allow` holds today's count per file, and only the count ABOVE it is reported.
// The list can only go down, because a file that gains one fails lint and the only
// way to make it pass is to remove the raw value, not to raise the number.
import { realpathSync } from 'node:fs';
import { relative } from 'node:path';

import { PALETTE, RAW_VALUE, matches, stripComments } from '../design-rules/patterns.mjs';

const PALETTE_HINT =
  'use a token: bg-surface / bg-panel / text-ink / text-muted / text-faint / border-border / border-control';
const RAW_HINT =
  'use the spacing or type scale, or a token reference like rounded-[var(--radius-md)]';

const rule = {
  meta: {
    type: 'problem',
    docs: {
      description:
        'Components may not declare a raw colour or a literal spacing/type value. Use a token.',
    },
    schema: [
      {
        type: 'object',
        properties: {
          allow: {
            type: 'object',
            description:
              "Today's count per repo-relative file. Only matches above it are reported.",
            additionalProperties: { type: 'integer', minimum: 0 },
          },
          root: {
            type: 'string',
            description:
              'The repository root the allow keys are relative to. Without it the rule resolves a file against the directory eslint was started in, and every key misses.',
          },
        },
        additionalProperties: false,
      },
    ],
    messages: {
      palette: 'Raw colour "{{value}}" is not a token. ' + PALETTE_HINT + '.',
      raw: 'Raw value "{{value}}" is a literal. ' + RAW_HINT + '.',
      over: 'This file declares {{count}} raw design values and its budget is {{budget}}. Remove {{excess}}; the number may only fall.',
    },
  },

  create(context) {
    const options = context.options[0] ?? {};
    const allow = options.allow ?? {};
    // Real paths on both sides: a checkout reached through a symlink reports one
    // side as the link and the other as the target, and the budget then keys on
    // ../../somewhere rather than on the file the reviewer can find.
    const real = (value) => {
      try {
        return realpathSync(value);
      } catch {
        return value;
      }
    };
    const root = options.root ? real(options.root) : real(context.cwd ?? process.cwd());
    const key = relative(root, real(context.filename)).split('\\').join('/');
    const budget = allow[key] ?? 0;

    // Two behaviours, because they answer two different questions.
    //
    // A file with no budget is the normal case for a primitive: every match is
    // reported at its own line, so the developer sees the exact class to replace.
    //
    // A file with a budget is paying down debt. Reporting the matches past the
    // budget would blame whichever values happen to come last in the file, which
    // is almost never the line that was just edited. So an over-budget file gets
    // one finding on the program node carrying both numbers, which is the fact
    // the author actually needs: this file is over, by this much.
    const hits = [];
    // A Literal's value is a string; a TemplateElement's value is {raw, cooked}.
    // Reading the template element as if it were a literal is how this rule
    // missed every class name written in a template string - one palette match and
    // an unknown number of raw values - until the gate's count was reconciled
    // against the rule's and the two disagreed by exactly one.
    const textOf = (node) =>
      typeof node.value === 'string' ? node.value : (node.value?.cooked ?? node.value?.raw ?? '');
    const collect = (node, pattern, messageId) => {
      const text = textOf(node);
      if (!text) return;
      for (const match of matches(text, pattern)) hits.push({ node, messageId, value: match[0] });
    };

    // A raw colour is not debt and has no budget: zero is the number, the same number the
    // hardcoded-colour guard holds the whole tree to (tools/design-rules/check-hardcoded-colour.mjs).
    // Counting it here against a per-file allowance would give one defect two ceilings, and the two
    // numbers would have to be reconciled by hand every time a file moved. So it is reported at the
    // line it was written on, always, and the budget below belongs to raw values alone.
    const palette = (node) => {
      const text = textOf(node);
      if (!text) return;
      for (const match of matches(text, PALETTE))
        context.report({ node, messageId: 'palette', data: { value: match[0] } });
    };

    return {
      Literal(node) {
        palette(node);
        collect(node, RAW_VALUE, 'raw');
      },
      TemplateElement(node) {
        palette(node);
        collect(node, RAW_VALUE, 'raw');
      },
      'Program:exit'(program) {
        if (hits.length <= budget) return;
        if (budget === 0) {
          for (const hit of hits) {
            context.report({
              node: hit.node,
              messageId: hit.messageId,
              data: { value: hit.value },
            });
          }
          return;
        }
        context.report({
          node: program,
          messageId: 'over',
          data: { count: hits.length, budget, excess: hits.length - budget },
        });
      },
    };
  },
};

// ---------------------------------------------------------------------------
// no-runtime-class-token
//
// The companion rule to the one above. That one reads class names that exist in
// the source; this one refuses to let a class name be BUILT at runtime, because
// a token assembled from parts is invisible to every static check: the string
// `p-[${n}px]` never appears in the source, so no gate, ratchet or reviewer can
// count it, and the design rule reports green while a raw value is on the screen.
//
// It is scoped to where class names actually live - a className attribute, or a
// call to cn / clsx / classNames / cva / twMerge - and it only fires on the
// signature of a token being assembled: a static fragment ending in "[" or in a
// utility prefix ending in "-". That is deliberately narrow: a template that
// inserts a whole class name, `${active ? 'bg-panel' : ''}`, is legitimate and
// appears 33 times in this tree. A rule that refused those would be disabled
// within a week, and then it would protect nothing.
const UTILITY_PREFIX =
  /(?:^|\s)(?:p|px|py|pt|pb|ps|pe|m|mx|my|mt|mb|ms|me|gap|w|h|size|text|rounded|leading|tracking|bg|border|ring|fill|stroke|from|to|via)-$/;
const OPEN_BRACKET = /\[\s*$/;
const CLASS_CALLEES = new Set(['cn', 'clsx', 'classNames', 'cva', 'twMerge']);

const opensToken = (fragment) =>
  typeof fragment === 'string' && (OPEN_BRACKET.test(fragment) || UTILITY_PREFIX.test(fragment));

const calleeName = (node) => {
  if (!node) return null;
  if (node.type === 'Identifier') return node.name;
  if (node.type === 'MemberExpression' && node.property?.type === 'Identifier')
    return node.property.name;
  return null;
};

const inClassContext = (node) => {
  for (let current = node; current; current = current.parent) {
    if (current.type === 'JSXAttribute') {
      return current.name?.name === 'className' || current.name?.name === 'class';
    }
    if (current.type === 'CallExpression' && CLASS_CALLEES.has(calleeName(current.callee)))
      return true;
    if (current.type === 'ArrowFunctionExpression' || current.type === 'FunctionDeclaration')
      return false;
  }
  return false;
};

const runtimeRule = {
  meta: {
    type: 'problem',
    docs: {
      description: 'A class name may not be assembled at runtime; write the finished class.',
    },
    schema: [],
    messages: {
      runtime:
        'This class name is assembled at runtime, so the token it produces never appears in the source and no gate can count it. Write the finished class, or a whole class name from a token, instead of building one.',
    },
  },
  create(context) {
    const report = (node) => context.report({ node, messageId: 'runtime' });
    return {
      TemplateLiteral(node) {
        if (!inClassContext(node)) return;
        if (node.quasis.some((quasi) => opensToken(quasi.value.cooked ?? quasi.value.raw)))
          report(node);
      },
      BinaryExpression(node) {
        if (node.operator !== '+') return;
        if (!inClassContext(node)) return;
        const sides = [node.left, node.right];
        const built = sides.some((side) => side.type === 'Literal' && opensToken(side.value));
        if (built) report(node);
      },
      CallExpression(node) {
        // A helper can also be handed the halves as separate arguments,
        // cn('text-', 'sm'), which concatenates just as invisibly. A finished class
        // name never ends in "-" or "[", so a string argument that does is a
        // fragment by construction.
        if (!CLASS_CALLEES.has(calleeName(node.callee))) return;
        const fragment = node.arguments.some(
          (argument) => argument.type === 'Literal' && opensToken(argument.value),
        );
        if (fragment) report(node);
      },
    };
  },
};

// ---------------------------------------------------------------------------
// no-label-control-split
//
// The defect that happened three times: a flex row with `justify-between` holding
// a label and its control. In Arabic the row reads as two unrelated things, one
// pinned to each edge, and the association the Field primitive exists to create
// is visually undone. The Field gate checks that a control HAS a name; nothing
// checked that the name was not pushed to the far edge from the thing it names.
//
// Narrow on purpose: it needs `justify-between` AND a label-ish child AND a
// control child, so a header row, a toolbar or a list item with space between
// them is untouched. Those are the false positives that would get it switched off.
const LABEL_ELEMENTS = new Set(['Label', 'label']);
const CONTROL_ELEMENTS = new Set([
  'Input',
  'Select',
  'DateInput',
  'Textarea',
  'input',
  'select',
  'textarea',
]);

const elementName = (node) =>
  node?.type === 'JSXElement' && node.openingElement?.name?.type === 'JSXIdentifier'
    ? node.openingElement.name.name
    : null;

const splitRule = {
  meta: {
    type: 'problem',
    docs: {
      description: 'A label and its control may not be split to opposite edges by justify-between.',
    },
    schema: [],
    messages: {
      split:
        'This row puts a label and its control at opposite edges with justify-between, so in Arabic they read as two unrelated things. Use the Field primitive, which owns the label, the control and their relationship.',
    },
  },
  create(context) {
    return {
      JSXOpeningElement(node) {
        const className = node.attributes.find(
          (attribute) =>
            attribute.type === 'JSXAttribute' &&
            (attribute.name?.name === 'className' || attribute.name?.name === 'class'),
        );
        if (!className || !className.value) return;
        // Read the source of the whole value rather than its node type: a class can
        // arrive as a string, a static template, a template with holes, a call to
        // cn()/clsx(), or a concatenation, and enumerating those forms is how a rule
        // ends up blind to the sixth one. 97 className attributes in the tree carry
        // this class; 91 are plain strings and 6 are not.
        const text = stripComments(context.sourceCode.getText(className.value));
        if (!text.includes('justify-between')) return;

        const element = node.parent;
        const children = (element.children ?? []).map(elementName).filter(Boolean);
        const hasLabel = children.some((name) => LABEL_ELEMENTS.has(name));
        const hasControl = children.some((name) => CONTROL_ELEMENTS.has(name));
        if (hasLabel && hasControl) context.report({ node, messageId: 'split' });
      },
    };
  },
};

/**
 * A BANNED FONT WEIGHT. The product ships four text weights - 400, 500, 600, 700 - and a screen may use
 * at most three of them in its content. 300 (light), 800 (extrabold) and 900 (black) are not in the
 * scale: --font-arabic is a named system stack (see docs/design-rounds/font-defect.md), so an extra
 * weight costs no extra font file, and the reason to refuse it is hierarchy rather than weight. A fifth
 * weight is a hierarchy nobody can name.
 *
 * The wordmark is artwork and is not a weight decision, which is why it is a component rather than a
 * utility class here.
 */
const BANNED_WEIGHT = /(?:^|[\s"'`])font-(?:thin|extralight|light|extrabold|black)(?=[\s"'`]|$)/;

const weightRule = {
  meta: {
    type: 'problem',
    docs: {
      description: 'A font weight outside the four the product ships (400, 500, 600, 700)',
    },
    schema: [],
    messages: {
      banned:
        '"{{value}}" is outside the weight scale. The product ships 400 body, 500 label, 600 control, 700 for the one line that shouts - 300, 800 and 900 are banned outright.',
    },
  },
  create(context) {
    const check = (node, text) => {
      const m = BANNED_WEIGHT.exec(text);
      if (m) context.report({ node, messageId: 'banned', data: { value: m[0].trim() } });
    };
    return {
      Literal(node) {
        if (typeof node.value === 'string') check(node, node.value);
      },
      TemplateElement(node) {
        check(node, node.value.raw);
      },
    };
  },
};

export default {
  meta: { name: 'pharmaos-design-values', version: '1.0.0' },
  rules: {
    'no-raw-design-values': rule,
    'no-runtime-class-token': runtimeRule,
    'no-label-control-split': splitRule,
    'no-banned-font-weight': weightRule,
  },
};

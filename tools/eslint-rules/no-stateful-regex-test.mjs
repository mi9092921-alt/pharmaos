// A local ESLint rule: do not test a global regex twice.
//
// WHY THIS EXISTS. `const r = /a/g; r.test('a'); r.test('a')` is true then false. `test()` and `exec()` on a
// /g or /y regex advance `lastIndex`, so the second call starts past the match and answers about a different
// string than the caller thinks. In a keying wrapper it made a gate unable to tell a new finding from an old
// one (measured 22 Dec: fixing a real defect raised "new" findings from 2 to 4). In a VALIDATOR it is worse:
// every second value is skipped, the one value a test happens to try passes, and the bug looks correct
// forever.
//
// WHAT IT ALLOWS: the reset idiom. A call whose enclosing block resets `X.lastIndex = 0` after it is
// deliberate and correct, so it is not reported - four gates in this repository do exactly that, and a rule
// that flags them would be turned off within a day.
//
// WHAT IT FLAGS: a .test()/.exec() on a regex literal carrying /g or /y, and on a variable initialised to one
// in the same file, when nothing resets it.

const GLOBAL_FLAGS = /[gy]/;

function regexHasState(node) {
  return Boolean(
    node && node.type === 'Literal' && node.regex && GLOBAL_FLAGS.test(node.regex.flags),
  );
}

export default {
  meta: {
    type: 'problem',
    docs: {
      description:
        'A /g or /y regex keeps lastIndex between test()/exec() calls, so the second call answers about a different string.',
    },
    schema: [],
    messages: {
      stateful:
        '`{{name}}.test()/exec()` on a global regex keeps lastIndex between calls: the next call starts past the match and can return false for a string that matches. Test a non-global copy, or reset `{{name}}.lastIndex = 0` after every call.',
    },
  },
  create(context) {
    const statefulVars = new Map(); // name -> definition node

    const nameOf = (node) =>
      node.type === 'Identifier'
        ? node.name
        : node.type === 'MemberExpression' && !node.computed && node.property.type === 'Identifier'
          ? node.property.name
          : null;

    const resetsAfter = (node, name) => {
      let block = node.parent;
      while (block && !['BlockStatement', 'Program', 'SwitchCase'].includes(block.type))
        block = block.parent;
      if (!block) return false;
      const statements = block.body ?? [];
      const at = statements.findIndex(
        (s) =>
          s === node ||
          (s.range && node.range && s.range[0] <= node.range[0] && s.range[1] >= node.range[1]),
      );
      for (let i = Math.max(at, 0); i < statements.length; i += 1) {
        const text = context.sourceCode.getText(statements[i]);
        if (new RegExp(`\\b${name}\\.lastIndex\\s*=\\s*0\\b`).test(text)) return true;
      }
      return false;
    };

    return {
      VariableDeclarator(node) {
        if (node.id.type === 'Identifier' && regexHasState(node.init)) {
          statefulVars.set(node.id.name, node);
        }
      },
      CallExpression(node) {
        const callee = node.callee;
        if (callee.type !== 'MemberExpression' || callee.computed) return;
        const method = callee.property.name;
        if (method !== 'test' && method !== 'exec') return;
        const receiver = callee.object;
        const name = nameOf(receiver);
        if (!name) return;
        const isStateful = regexHasState(receiver) || statefulVars.has(name);
        if (!isStateful) return;
        if (resetsAfter(node, name)) return;
        context.report({ node, messageId: 'stateful', data: { name } });
      },
    };
  },
};

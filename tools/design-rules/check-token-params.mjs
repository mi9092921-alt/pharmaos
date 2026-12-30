#!/usr/bin/env node
/**
 * A DICTIONARY TOKEN AND THE PARAMS AT ITS CALL SITE CANNOT DISAGREE.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, on the shipping tip: the POS cart's stock bar rendered
 * «{lines} بلا رصيد كافٍ» - the placeholder itself, in the bar a cashier reads with a patient standing
 * there. The dictionary had been changed to a counted noun and the call site still passed
 * `{ count: String(n) }`. `interpolate()` printed the unknown token instead of swallowing it, which is
 * the only reason anyone saw it.
 *
 * Every automated check passed on that pair: tsc, check:i18n ("4033 keys in both dictionaries, tokens
 * aligned"), check:design raw-text 0. check:i18n compares the two dictionaries TO EACH OTHER, so it can
 * say Arabic and English agree and it cannot say whether any caller supplies what the entry requires.
 *
 * WHAT THIS MEASURES. For every `t(...)` call site under apps/web/src it compares the tokens the
 * dictionary entry declares with the params the call site actually supplies, in both directions:
 *
 *   missing  an entry declares {count} and the call site supplies no `count` - a placeholder that
 *            reaches a screen.
 *   extra    the call site passes an argument the entry has no token for - harmless on its own and the
 *            leading indicator of the first: it means the entry and the call site have drifted apart.
 *
 * WHY IT IS AN AST AND NOT A SCANNER. The first version of this file matched text with regular
 * expressions. It reported 35 defects on correct code - 33 call sites filled their tokens with a
 * `.replace()` chain after the call, 2 with a chain on the enclosing ternary - and it silently skipped
 * every call site whose key was not a bare string literal. On the tree it was written against that was
 * 161 call sites out of 4,463: a key from a variable, a key from a call, a key from a template, params
 * from a property. A text scanner cannot see those, so it reported success over the part of the tree it
 * could read. This version parses each file with the TypeScript compiler and resolves:
 *
 *   key       string literal, no-substitution template, parenthesised expression, conditional
 *             (`t(c ? 'a' : 'b')` - both branches are checked), `+` concatenation of literals, a
 *             variable bound to any of those, and an element access into an object or array literal
 *             (`ACTION_LABEL_KEYS[row.action]` - every value in the literal is checked).
 *   params    an object literal, including shorthand properties and a spread of a variable bound to an
 *             object literal.
 *   chain     `.replace('{token}', …)` / `.replaceAll` calls on the call itself or on any enclosing
 *             expression - `(a ? t(k1) : t(k2)).replace('{list}', l)` fills `{list}` for both branches.
 *   family    a template-built key (`t(`alerts.tab_${s}`)`) whose matching dictionary entries all
 *             declare the same tokens. The value set does not have to be known for the requirement to
 *             be: if every entry the template can produce needs `{lines}`, so does the call site.
 *
 * WHAT IT CANNOT SEE, AND WHAT HAPPENS THEN. A key from a function call (`t(familyLabelKey(f))`), a key
 * from a variable that is not bound to a literal, params from a property (`t(k, state.params)`), a
 * spread whose source is not an object literal in this file, and a template family whose entries
 * disagree about their tokens. Those are NOT SKIPPED. Every call site lands in exactly one bucket and
 * the buckets must add up to the walk's total; an unreadable call site is printed with its reason and
 * PINNED in the ratchet, and a new one fails the run. That is the difference between a gate and a
 * scanner that reports success: the way to bypass this gate is to fix the ratchet by hand in a diff
 * somebody reviews, not to write code in a shape it does not parse.
 *
 * WHAT IT STILL CANNOT SEE, stated rather than implied:
 *   - a token the dictionary spells with something other than `{word}` (a format specifier, a
 *     positional `{0}` is fine, `{count:n}` is not - it would be read as the name `count:n` and
 *     reported as a disagreement rather than missed);
 *   - an entry whose text is not a literal in i18n.ts (a concatenation is folded; a computed value is
 *     reported as an unreadable entry and every call site that resolves to it becomes unreadable);
 *   - whether the value passed for a token is the right KIND (a count where a name belongs) - this
 *     compares names, not types, and the types are `string | number` at the signature;
 *   - components that build their own interpolator instead of calling `t()`. `tOr(key, fallback)` and
 *     `textForKey(key)` return the entry WITHOUT interpolating it, so they are subjects too, and are
 *     read by the same resolution with `interpolated: false`: an entry that declares tokens reaching
 *     either of them prints its placeholders exactly as the cashier saw them.
 *
 * THE POPULATION. The gate prints how many call sites it walked, how many files, how many dictionary
 * keys, and the size of every bucket. It refuses to pass on an empty walk (exit 2) or on a tree where
 * no call site was measurable (exit 2), and it refuses a dictionary whose two locales disagree about a
 * key's tokens (exit 2) - that is check:i18n's question, but this gate cannot measure a dictionary that
 * disagrees with itself, and saying so is the only honest option.
 *
 * THE FIXTURE PAIR, WHICH IS THIS GATE'S OWN TEST. `--self-test` runs the gate over six fixture trees
 * under tools/design-rules/__fixtures__/token-params/ and requires each one's exit code AND its
 * message: a tree that must pass, the cashier instance itself as the tree that must be refused, a
 * call site that passes an argument nothing consumes, a call site the gate cannot read, a walk that
 * finds nothing, and a dictionary that disagrees with itself. It is run by `check:token-params-proves`,
 * which is a gate in the register, so the proof runs on every push rather than on the day it was
 * written. A gate nobody has seen fail is a gate nobody knows works.
 *
 * Usage:
 *   node tools/design-rules/check-token-params.mjs [--root <dir>] [--ratchet <path>] [--write-ratchet <path>]
 *                                                  [--self-test] [--list-unreadable]
 * Exit:
 *   0  every measurable call site agrees with its entry and nothing unpinned is unreadable
 *   1  a new disagreement, a new unreadable call site, a stale pin, or a unit problem in the ratchet
 *   2  nothing was measured (empty walk, no call site, dictionary missing or self-disagreeing)
 *   78 could not run (the TypeScript compiler is not installed)
 */
import {
  readFileSync,
  readdirSync,
  statSync,
  writeFileSync,
  mkdtempSync,
  cpSync,
  rmSync,
  renameSync,
} from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { spawnSync } from 'node:child_process';

const HERE = dirname(fileURLToPath(import.meta.url));
const TOKEN = /\{(\w+)\}/g;

let ts;
try {
  ts = (await import('typescript')).default;
} catch (error) {
  console.error(
    `token params: NOT RUN - cannot import the TypeScript compiler (${String(error.message).split('\n')[0]}). ` +
      'It is a root devDependency; run the package manager install first.',
  );
  process.exit(78);
}

const argv = process.argv.slice(2);
const argValue = (flag, fallback = null) => {
  const at = argv.indexOf(flag);
  return at === -1 ? fallback : argv[at + 1];
};
const ROOT = resolve(argValue('--root', resolve(HERE, '../..')));
const RATCHET_ARG = argValue('--ratchet');
const WRITE_ARG = argValue('--write-ratchet');

// ---------------------------------------------------------------------------------------------
// THE FIXTURE PAIR, WHICH IS THIS GATE'S OWN TEST.
//
// A gate nobody has seen fail is a gate nobody knows works. Each case below is a tree on disk with
// the one thing it is meant to prove, the exit code it must produce, and a phrase from the message it
// must print - a gate that fails for the wrong reason is not proven either. The trees carry a
// `.fixture` suffix so no other toolchain (tsc, eslint, prettier) compiles a file whose defect is the
// point; the test copies each one to a temporary directory and strips the suffix before running.
// ---------------------------------------------------------------------------------------------
if (argv.includes('--self-test')) {
  const FIXTURES = join(HERE, '__fixtures__/token-params');
  const cases = [
    {
      name: 'pass',
      exit: 0,
      expect: ['token params: 6 call site(s)', 'PASS', 'chain', 'family'],
      proves:
        'a params object, no params, a .replace chain, a template family, a ternary key and a spread of a local literal all agree',
    },
    {
      name: 'refuse',
      exit: 1,
      expect: ['pos.insufficient_stock_banner', 'declares {lines} {items}', 'passes it'],
      proves:
        'THE CASHIER INSTANCE - the entry declares {lines} and {items}, the call passes {count}',
    },
    {
      name: 'extra',
      exit: 1,
      expect: ['declares no {count}'],
      proves: 'the other direction alone: an argument nothing consumes',
    },
    {
      name: 'unreadable',
      exit: 1,
      expect: ['UNREADABLE', 'key from a variable'],
      proves:
        'a call site the gate cannot read is refused rather than skipped - the way around it is a reviewed ratchet entry',
    },
    {
      name: 'empty',
      exit: 2,
      expect: ['no source'],
      proves: 'a walk that finds nothing fails instead of passing',
    },
    {
      name: 'silent',
      exit: 2,
      expect: ['not one call to t()'],
      proves: 'a dictionary with no call site fails: nothing measured is not nothing wrong',
    },
    {
      name: 'disagree',
      exit: 2,
      expect: ['disagree about a key'],
      proves: 'a dictionary whose two locales disagree about a key token is refused, not guessed',
    },
  ];

  const materialise = (source, target) => {
    cpSync(source, target, { recursive: true });
    const strip = (dir) => {
      for (const name of readdirSync(dir)) {
        const full = join(dir, name);
        if (statSync(full).isDirectory()) strip(full);
        else if (name.endsWith('.fixture'))
          renameSync(full, join(dir, name.slice(0, -'.fixture'.length)));
      }
    };
    strip(target);
  };

  let proved = 0;
  for (const testCase of cases) {
    const dir = mkdtempSync(join(tmpdir(), `token-params-${testCase.name}-`));
    try {
      materialise(join(FIXTURES, testCase.name), dir);
      const result = spawnSync(process.execPath, [fileURLToPath(import.meta.url), '--root', dir], {
        encoding: 'utf8',
      });
      const output = `${result.stdout ?? ''}\n${result.stderr ?? ''}`;
      const wrongExit = result.status !== testCase.exit;
      const absent = testCase.expect.filter((phrase) => !output.includes(phrase));
      const ok = !wrongExit && absent.length === 0;
      if (ok) proved += 1;
      console.log(
        `  ${ok ? 'PROVED ' : 'FAILED '} ${testCase.name.padEnd(11)} exit ${result.status} (must be ${testCase.exit})` +
          (wrongExit ? ' - WRONG EXIT' : '') +
          (absent.length
            ? ` - message missing: ${absent.map((phrase) => `\`${phrase}\``).join(', ')}`
            : '') +
          `\n           ${testCase.proves}`,
      );
      if (!ok)
        console.log(
          output
            .trim()
            .split('\n')
            .map((line) => `           | ${line}`)
            .join('\n'),
        );
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
  const refusals = cases.filter((testCase) => testCase.exit !== 0).length;
  console.log(
    `token params proves: ${proved} of ${cases.length} fixture(s) behaved (${cases.length - refusals} pass, ${refusals} refusal), each on a tree this test built and deleted`,
  );
  process.exit(proved === cases.length ? 0 : 1);
}

// ---------------------------------------------------------------------------------------------
// The dictionary, read with the compiler rather than with a regular expression.
//
// The regex this replaces read `'key': 'value'` pairs out of the source text. It missed a key whose
// value sits on the next line behind a comment (`pos.shortcuts`), missed two keys entirely (4031 of
// 4033), and read only the first half of an entry whose value is a `+` concatenation - so tokens in
// the second half were invisible. A dictionary is a data structure; it is read as one.
// ---------------------------------------------------------------------------------------------

function parseFile(file) {
  return ts.createSourceFile(
    file,
    readFileSync(file, 'utf8'),
    ts.ScriptTarget.Latest,
    true,
    /\.tsx$/.test(file) ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
}

/** A string initializer folded to its text, or null when the compiler cannot fold it. */
function foldString(node, depth = 0) {
  if (!node || depth > 8) return null;
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isParenthesizedExpression(node)) return foldString(node.expression, depth + 1);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const left = foldString(node.left, depth + 1);
    const right = foldString(node.right, depth + 1);
    return left === null || right === null ? null : left + right;
  }
  return null;
}

function loadDictionary(root) {
  const file = join(root, 'apps/web/src/lib/i18n.ts');
  // READABILITY PROBE, not a read: the parser below opens the file itself, so the only thing this
  // needs to know is that the file can be read at all, and to say which file if it cannot.
  try {
    readFileSync(file, 'utf8');
  } catch {
    return { error: `cannot read the dictionary at ${file}` };
  }
  const sf = parseFile(file);
  let literal = null;
  const find = (node) => {
    if (
      !literal &&
      ts.isVariableDeclaration(node) &&
      node.name.getText(sf) === 'dictionaries' &&
      node.initializer &&
      ts.isObjectLiteralExpression(node.initializer)
    ) {
      literal = node.initializer;
    }
    if (!literal) ts.forEachChild(node, find);
  };
  find(sf);
  if (!literal) return { error: `${file} declares no \`dictionaries\` object literal` };

  const locales = {};
  for (const property of literal.properties) {
    if (!ts.isPropertyAssignment(property) || !ts.isObjectLiteralExpression(property.initializer))
      continue;
    const locale = property.name.getText(sf).replace(/['"]/g, '');
    const entries = new Map();
    for (const entry of property.initializer.properties) {
      if (!ts.isPropertyAssignment(entry)) continue;
      const nameNode = entry.name;
      const key = ts.isIdentifier(nameNode)
        ? nameNode.text
        : ts.isStringLiteral(nameNode)
          ? nameNode.text
          : null;
      if (key === null) continue;
      const text = foldString(entry.initializer);
      // AN ENTRY WHOSE TEXT IS NOT A LITERAL IS NOT AN EMPTY ENTRY. It is a value this gate cannot
      // read, and every call site that resolves to it becomes unreadable rather than passing.
      entries.set(
        key,
        text === null ? null : [...new Set([...text.matchAll(TOKEN)].map((m) => m[1]))],
      );
    }
    locales[locale] = entries;
  }
  const names = Object.keys(locales);
  if (names.length < 2) {
    return {
      error: `${file} declares ${names.length} locale(s) (${names.join(', ') || 'none'}) - the gate needs at least two to compare`,
    };
  }
  const [primary, secondary] = names;
  if (locales[primary].size === 0)
    return { error: `${file} declares an empty \`${primary}\` dictionary` };

  // THE TWO DICTIONARIES HAVE TO AGREE ABOUT A KEY'S TOKENS, OR THIS GATE MEASURES THE WRONG ONE.
  // t() falls back to the default locale, so either text can reach a screen; a key that needs
  // {count} in one language and nothing in the other makes "the requirement" a question about which
  // language the user reads. check:i18n owns the fix; this gate refuses to guess.
  const disagreements = [];
  for (const [key, tokens] of locales[primary]) {
    const other = locales[secondary].get(key);
    if (other === undefined) continue; // a missing key is check:i18n's finding, not this one
    if (other === null || tokens === null) continue;
    // ORDER IS NOT A DISAGREEMENT: Arabic and English order the same placeholders differently on
    // purpose (`{username} {attempts} {window_minutes}`), and interpolate() fills by name.
    const left = [...tokens].sort().join(',');
    const right = [...other].sort().join(',');
    if (left !== right) {
      disagreements.push(
        `${key} (${primary}: {${[...tokens].sort().join('} {')}} / ${secondary}: {${[...other].sort().join('} {')}})`,
      );
    }
  }
  return {
    file,
    locales: names,
    primary,
    tokens: locales[primary],
    keys: locales[primary].size,
    unreadableEntries: [...locales[primary]]
      .filter(([, tokens]) => tokens === null)
      .map(([key]) => key),
    disagreements,
  };
}

// ---------------------------------------------------------------------------------------------
// Reading one expression to the strings it can be, and one params argument to the names it supplies.
// ---------------------------------------------------------------------------------------------

/** The string values of an object or array literal, for `MAP[key]` and for spread resolution. */
function literalValues(node, depth = 0) {
  if (!node || depth > 6) return null;
  if (ts.isParenthesizedExpression(node)) return literalValues(node.expression, depth + 1);
  if (ts.isObjectLiteralExpression(node)) {
    const values = [];
    for (const property of node.properties) {
      if (ts.isPropertyAssignment(property)) {
        const text = foldString(property.initializer, depth + 1);
        if (text !== null) values.push(text);
      } else if (ts.isShorthandPropertyAssignment(property)) {
        const bound = literalValues(resolveIdentifier(property.name), depth + 1);
        if (bound) values.push(...bound);
      } else if (ts.isSpreadAssignment(property)) {
        const spread = literalValues(property.expression, depth + 1);
        if (spread) values.push(...spread);
      }
    }
    return values.length ? values : null;
  }
  if (ts.isArrayLiteralExpression(node)) {
    const values = [];
    for (const element of node.elements) {
      const text = foldString(element, depth + 1);
      if (text !== null) values.push(text);
    }
    return values.length ? values : null;
  }
  if (ts.isIdentifier(node)) {
    const init = resolveIdentifier(node);
    return init ? literalValues(init, depth + 1) : null;
  }
  return null;
}

/**
 * The initializer a local identifier is bound to, or null. Walks out through the scopes a declaration
 * can live in; a parameter (or anything it cannot find) answers null, which makes the call site
 * unreadable rather than guessed.
 */
function resolveIdentifier(id) {
  const name = id.text;
  let scope = id.parent;
  while (scope) {
    if (
      ts.isBlock(scope) ||
      ts.isSourceFile(scope) ||
      ts.isModuleBlock(scope) ||
      ts.isCaseClause(scope)
    ) {
      for (const statement of scope.statements) {
        if (ts.isVariableStatement(statement)) {
          for (const declaration of statement.declarationList.declarations) {
            if (ts.isIdentifier(declaration.name) && declaration.name.text === name) {
              return declaration.initializer ?? null;
            }
          }
        }
      }
    }
    if (ts.isFunctionLike(scope)) {
      for (const parameter of scope.parameters) {
        if (ts.isIdentifier(parameter.name) && parameter.name.text === name) return null;
      }
    }
    scope = scope.parent;
  }
  return null;
}

/** The dictionary keys an expression can name, or { reason } when this gate cannot read it. */
function resolveKeys(node, dict, depth = 0) {
  if (!node || depth > 8) return { reason: 'no key expression' };
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node))
    return { keys: [node.text] };
  if (ts.isParenthesizedExpression(node)) return resolveKeys(node.expression, dict, depth + 1);
  // A WRAPPER IS NOT A DIFFERENT KEY. `KEY[x]!`, `'literal' as const`, `x satisfies T` - the type-level
  // syntax around a key says nothing about which entry it names, and refusing to read through it would
  // be this gate calling its own syntax blindness a property of the tree.
  if (
    ts.isNonNullExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isTypeAssertionExpression(node) ||
    (typeof ts.isSatisfiesExpression === 'function' && ts.isSatisfiesExpression(node))
  ) {
    return resolveKeys(node.expression, dict, depth + 1);
  }
  if (ts.isConditionalExpression(node)) {
    const whenTrue = resolveKeys(node.whenTrue, dict, depth + 1);
    const whenFalse = resolveKeys(node.whenFalse, dict, depth + 1);
    if (whenTrue.keys && whenFalse.keys)
      return { keys: [...new Set([...whenTrue.keys, ...whenFalse.keys])] };
    return {
      reason: `conditional key, one branch unreadable (${whenTrue.reason ?? whenFalse.reason})`,
    };
  }
  // `a ?? 'fallback'` AND `a || 'fallback'` ARE CONDITIONALS WRITTEN SHORT. Both branches can reach the
  // screen, so both are checked - `t(LEVEL_LABEL[n] ?? 'catalog.level')` is two entries, not one.
  if (
    ts.isBinaryExpression(node) &&
    (node.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken ||
      node.operatorToken.kind === ts.SyntaxKind.BarBarToken)
  ) {
    const left = resolveKeys(node.left, dict, depth + 1);
    const right = resolveKeys(node.right, dict, depth + 1);
    if (left.keys && right.keys) return { keys: [...new Set([...left.keys, ...right.keys])] };
    return {
      reason: `\`${node.operatorToken.getText()}\` key, one side unreadable (${left.reason ?? right.reason})`,
    };
  }
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const left = resolveKeys(node.left, dict, depth + 1);
    const right = resolveKeys(node.right, dict, depth + 1);
    if (left.keys && right.keys && left.keys.length * right.keys.length <= 64) {
      return { keys: [...new Set(left.keys.flatMap((a) => right.keys.map((b) => a + b)))] };
    }
    return { reason: 'concatenated key with a part that is not a literal' };
  }
  if (ts.isIdentifier(node)) {
    const initializer = resolveIdentifier(node);
    if (!initializer) return { reason: `key from a variable this gate cannot bind (${node.text})` };
    return resolveKeys(initializer, dict, depth + 1);
  }
  if (ts.isElementAccessExpression(node)) {
    const values = literalValues(node.expression, depth + 1);
    if (values) return { keys: [...new Set(values)] };
    return { reason: 'key from an element access this gate cannot read' };
  }
  // A PROPERTY OF A LITERAL IS A LITERAL. `t(copy.headlineKey)` where `copy` is an object literal three
  // lines up names a key this file can see; a property of anything else is a key from a value whose
  // contents live outside this file, and is reported as unreadable rather than guessed.
  if (ts.isPropertyAccessExpression(node)) {
    const base = ts.isIdentifier(node.expression) ? resolveIdentifier(node.expression) : null;
    if (base && ts.isObjectLiteralExpression(base)) {
      for (const property of base.properties) {
        if (
          ts.isPropertyAssignment(property) &&
          property.name.getText().replace(/['"]/g, '') === node.name.text
        ) {
          return resolveKeys(property.initializer, dict, depth + 1);
        }
      }
    }
    return {
      reason: `key is a property of a value this gate cannot read (${node.getText().replace(/\s+/g, ' ').slice(0, 50)})`,
    };
  }
  if (ts.isTemplateExpression(node)) {
    // A FAMILY IS READABLE WHEN EVERY ENTRY IT CAN PRODUCE DECLARES THE SAME TOKENS. The value set
    // does not have to be known for the requirement to be: if every `alerts.tab_*` entry is a bare
    // noun, the call site needs no params whatever `s` turns out to be.
    const parts = [node.head.text, ...node.templateSpans.map((span) => span.literal.text)];
    const pattern = new RegExp(
      `^${parts.map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('[\\s\\S]*')}$`,
    );
    const matches = [...dict.tokens.keys()].filter((key) => pattern.test(key));
    if (matches.length === 0)
      return { reason: `template key \`${parts.join('${…}')}\` matches no dictionary entry` };
    const tokenSets = new Set(
      matches.map((key) => {
        const tokens = dict.tokens.get(key);
        return tokens === null ? 'UNREADABLE' : tokens.join(',');
      }),
    );
    if (tokenSets.size > 1) {
      return {
        reason: `template key \`${parts.join('${…}')}\` covers ${matches.length} entries that do not agree on their tokens`,
      };
    }
    const [only] = [...tokenSets];
    if (only === 'UNREADABLE')
      return { reason: 'template key covers an entry whose text is not a literal' };
    return { keys: matches, family: true };
  }
  if (
    node.kind === ts.SyntaxKind.NullKeyword ||
    (ts.isIdentifier(node) && node.text === 'undefined')
  )
    return { keys: [] };
  if (ts.isCallExpression(node)) {
    // CLOSEDNESS, NOT SIMULATION. A call site is readable when every value the callee can return is drawn
    // from a literal set this gate can already read. It does not work out WHICH entry the callee picks -
    // that would be a simulation of the callee, and a simulation drifts from the thing it simulates. It
    // establishes what the expression CAN return, which is a fact about the source.
    //
    // metaLabelKey(name) is `return META_LABEL_KEYS[name] ?? null`: a table of literals declared in the
    // same file as the callee, plus a null that names no key. Every entry it can produce is visible, so a
    // call site needs no params whatever the argument turns out to be. chainProblemKey is the arm that
    // stays unreadable: it returns `entry.key` from an array of objects, which is a value this gate cannot
    // see, so the rule refuses rather than guesses - the honest refusal is the point.
    const callee = ts.isIdentifier(node.expression) ? node.expression.text : null;
    const returns = callee && depth < 4 ? calleeReturns(callee) : null;
    if (returns) {
      const keys = [];
      let refused = null;
      for (const expression of returns) {
        const resolved = resolveKeys(expression, dict, depth + 1);
        if (resolved.keys) keys.push(...resolved.keys);
        else {
          refused = resolved.reason;
          break;
        }
      }
      if (!refused && keys.length > 0) return { keys: [...new Set(keys)] };
      if (refused)
        return {
          reason: `key from a call whose returns are not all readable (${callee}(): ${refused})`,
        };
    }
    return {
      reason: `key from a call this gate cannot read (${node.expression.getText().slice(0, 40)}())`,
    };
  }
  return { reason: `key is ${ts.SyntaxKind[node.kind]}` };
}

/** The param names a call site supplies, or { reason }. */
function resolveParams(node, depth = 0) {
  if (!node) return { kind: 'none', names: [] };
  if (ts.isObjectLiteralExpression(node)) {
    const names = [];
    for (const property of node.properties) {
      if (ts.isPropertyAssignment(property)) {
        const nameNode = property.name;
        const name =
          ts.isIdentifier(nameNode) || ts.isStringLiteral(nameNode) ? nameNode.text : null;
        if (name !== null) names.push(name);
        else
          return {
            kind: 'unreadable',
            reason: `a computed param name (${nameNode.getText().slice(0, 30)})`,
          };
      } else if (ts.isShorthandPropertyAssignment(property)) {
        names.push(property.name.text);
      } else if (ts.isSpreadAssignment(property)) {
        // A SPREAD IS READ WHEN ITS SOURCE IS AN OBJECT LITERAL THIS FILE CAN SEE. It is the shape a
        // caller uses to forward a whole params object, and calling it unreadable when the object is
        // three lines up would be this gate refusing the tree it was written for.
        const spreadNames = resolveParams(property.expression, depth + 1);
        if (spreadNames.kind === 'names') names.push(...spreadNames.names);
        else if (spreadNames.kind === 'none')
          return { kind: 'unreadable', reason: 'a spread of nothing this gate can read' };
        else return spreadNames;
      } else {
        return {
          kind: 'unreadable',
          reason: `a ${ts.SyntaxKind[property.kind]} in the params object`,
        };
      }
    }
    return { kind: 'names', names };
  }
  if (
    ts.isIdentifier(node) ||
    ts.isElementAccessExpression(node) ||
    ts.isPropertyAccessExpression(node)
  ) {
    const initializer = ts.isIdentifier(node) ? resolveIdentifier(node) : null;
    if (initializer) {
      const resolved = resolveParams(initializer, depth + 1);
      if (resolved.kind !== 'none') return resolved;
    }
    return { kind: 'unreadable', reason: `params from \`${node.getText().slice(0, 40)}\`` };
  }
  if (ts.isParenthesizedExpression(node)) return resolveParams(node.expression, depth + 1);
  if (ts.isConditionalExpression(node)) {
    const whenTrue = resolveParams(node.whenTrue, depth + 1);
    const whenFalse = resolveParams(node.whenFalse, depth + 1);
    if (whenTrue.kind === 'names' && whenFalse.kind === 'names') {
      return { kind: 'names', names: [...new Set([...whenTrue.names, ...whenFalse.names])] };
    }
    return { kind: 'unreadable', reason: 'conditional params, one branch unreadable' };
  }
  return { kind: 'unreadable', reason: `params is ${ts.SyntaxKind[node.kind]}` };
}

/**
 * The tokens a `.replace('{token}', …)` chain supplies, read from the call outward: the chain may sit
 * on the call itself, on a parenthesised expression around it, or on a ternary that contains it.
 */
function chainTokens(call) {
  const found = new Set();
  let node = call;
  for (;;) {
    const parent = node.parent;
    if (!parent) break;
    if (
      ts.isPropertyAccessExpression(parent) &&
      parent.expression === node &&
      (parent.name.text === 'replace' || parent.name.text === 'replaceAll') &&
      parent.parent &&
      ts.isCallExpression(parent.parent)
    ) {
      const first = parent.parent.arguments[0];
      if (first && (ts.isStringLiteral(first) || ts.isNoSubstitutionTemplateLiteral(first))) {
        const match = /^\{(\w+)\}$/.exec(first.text);
        if (match) found.add(match[1]);
      }
      node = parent.parent;
      continue;
    }
    // Any other enclosing expression keeps the chain reachable: `(a ? t(k) : t(k)).replace(…)`,
    // `(t(k) as string).replace(…)`, `[t(k)].join('').replace(…)` - the receiver is whatever encloses
    // the call, and the chain belongs to it.
    if (ts.isExpression(parent) && !ts.isCallExpression(parent)) {
      node = parent;
      continue;
    }
    if (ts.isCallExpression(parent) && parent.expression !== node) {
      // The call is an ARGUMENT of another call, not its receiver: the chain is not this call's.
      break;
    }
    break;
  }
  return found;
}

// ---------------------------------------------------------------------------------------------
// The walk.
// ---------------------------------------------------------------------------------------------

function walk(dir, out = []) {
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return out;
  }
  for (const name of entries) {
    const full = join(dir, name);
    const stat = statSync(full);
    if (stat.isDirectory()) {
      if (name === 'node_modules' || name === '.next' || name === 'dist') continue;
      walk(full, out);
    } else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) {
      out.push(full);
    }
  }
  return out;
}

// THE CALLEE'S RETURNS, READ FROM THE FILE THAT DECLARES IT. Built once, on the first call site that needs
// it. Only a function declaration or a const bound to a function expression/arrow is indexed, and only the
// returns of its own body - a return inside a nested function belongs to that function, not to this one.
let calleeIndex = null;
function buildCalleeIndex() {
  const index = new Map();
  for (const file of walk(join(ROOT, 'apps/web/src'))) {
    const sf = parseFile(file);
    const add = (name, body) => {
      if (!index.has(name)) index.set(name, { file, body });
    };
    const visit = (node) => {
      if (ts.isFunctionDeclaration(node) && node.name && node.body) add(node.name.text, node.body);
      else if (
        ts.isVariableDeclaration(node) &&
        ts.isIdentifier(node.name) &&
        node.initializer &&
        (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer))
      )
        add(node.name.text, node.initializer.body);
      ts.forEachChild(node, visit);
    };
    visit(sf);
  }
  return index;
}
function calleeReturns(name) {
  if (!calleeIndex) calleeIndex = buildCalleeIndex();
  const entry = calleeIndex.get(name);
  if (!entry) return null;
  const returns = [];
  if (!ts.isBlock(entry.body)) returns.push(entry.body);
  else {
    const collect = (node) => {
      if (ts.isReturnStatement(node) && node.expression) returns.push(node.expression);
      ts.forEachChild(node, (child) => {
        if (ts.isFunctionLike(child)) return;
        collect(child);
      });
    };
    collect(entry.body);
  }
  return returns.length > 0 ? returns : null;
}

/** The names this file calls the dictionary through, and whether it declares the function itself. */
function dictionaryBindings(sf) {
  const names = new Set();
  let declares = false;
  const isI18nModule = (specifier) => /(^|[/.])i18n$/.test(specifier);
  const visit = (node) => {
    if (
      ts.isImportDeclaration(node) &&
      node.moduleSpecifier &&
      ts.isStringLiteral(node.moduleSpecifier)
    ) {
      if (
        isI18nModule(node.moduleSpecifier.text) &&
        node.importClause?.namedBindings &&
        ts.isNamedImports(node.importClause.namedBindings)
      ) {
        for (const element of node.importClause.namedBindings.elements) {
          const imported = (element.propertyName ?? element.name).text;
          if (
            imported === 't' ||
            imported === 'tOr' ||
            imported === 'textForKey' ||
            imported === 'roleTextFor'
          ) {
            names.add(element.name.text);
          }
        }
      }
    }
    if (
      ts.isFunctionDeclaration(node) &&
      node.name &&
      ['t', 'tOr', 'textForKey', 'roleTextFor'].includes(node.name.text)
    ) {
      declares = true;
      names.add(node.name.text);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return { names, declares };
}

const files = walk(join(ROOT, 'apps/web/src'));
if (files.length === 0) {
  console.error(
    `token params: NOT MEASURED - the walk found no source under ${join(ROOT, 'apps/web/src')}. An empty subject set is not a clean tree.`,
  );
  process.exit(2);
}

const dictionary = loadDictionary(ROOT);
if (dictionary.error) {
  console.error(
    `token params: NOT MEASURED - ${dictionary.error}. A gate over no dictionary measures nothing.`,
  );
  process.exit(2);
}
if (dictionary.disagreements.length) {
  console.error(
    `token params: NOT MEASURED - the two dictionaries disagree about a key's tokens in ${dictionary.disagreements.length} place(s):`,
  );
  for (const line of dictionary.disagreements.slice(0, 10)) console.error(`  ${line}`);
  console.error(
    'A key that needs a token in one language and none in the other makes "the requirement" a question about which language the reader uses. check:i18n owns the fix; this gate will not guess which side is right.',
  );
  process.exit(2);
}

const findings = [];
const unreadable = [];
const buckets = { exact: 0, chain: 0, family: 0, uninterpolated: 0 };
let callSites = 0;
let filesWithSubjects = 0;

for (const file of files) {
  const rel = relative(ROOT, file);
  const sf = parseFile(file);
  const bindings = dictionaryBindings(sf);
  if (bindings.names.size === 0) continue;
  const lineOf = (node) => sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1;
  let sawSubject = false;

  const visit = (node) => {
    if (ts.isCallExpression(node)) {
      const callee = node.expression;
      const name = ts.isIdentifier(callee)
        ? callee.text
        : ts.isPropertyAccessExpression(callee)
          ? callee.name.text
          : null;
      if (name && bindings.names.has(name)) {
        // `t` interpolates; `tOr`, `textForKey` and `roleTextFor` return the entry as written. Both are
        // subjects: a token reaching either one reaches a screen as a token.
        const interpolated = name === 't';
        const where = `${rel}:${lineOf(node)}`;
        callSites += 1;
        sawSubject = true;
        const keyNode = node.arguments[0];
        const resolved = resolveKeys(keyNode, dictionary);
        const source = keyNode ? keyNode.getText(sf).replace(/\s+/g, ' ').slice(0, 80) : '(none)';

        if (!resolved.keys) {
          unreadable.push({
            where,
            file: rel,
            shape: `${name}(${source})`,
            reason: resolved.reason,
          });
        } else {
          const known = resolved.keys.filter((key) => dictionary.tokens.has(key));
          const unknown = resolved.keys.filter((key) => !dictionary.tokens.has(key));
          if (known.length === 0) {
            unreadable.push({
              where,
              file: rel,
              shape: `${name}(${source})`,
              reason: `key(s) in no dictionary entry: ${resolved.keys.join(', ')}`,
            });
          } else if (known.some((key) => dictionary.tokens.get(key) === null)) {
            unreadable.push({
              where,
              file: rel,
              shape: `${name}(${source})`,
              reason: 'the entry text is not a literal this gate can read',
            });
          } else {
            const required = [...new Set(known.flatMap((key) => dictionary.tokens.get(key)))];
            const params = interpolated
              ? resolveParams(node.arguments[1])
              : { kind: 'none', names: [] };
            if (params.kind === 'unreadable') {
              unreadable.push({
                where,
                file: rel,
                shape: `${name}(${source})`,
                reason: params.reason,
              });
            } else {
              const chain = interpolated ? chainTokens(node) : new Set();
              const supplied = new Set([...params.names, ...chain]);
              const label = resolved.keys.join('|');
              const missing = required.filter((token) => !supplied.has(token));
              const extra = params.names.filter((param) => !required.includes(param));
              if (!interpolated && required.length) {
                buckets.uninterpolated += 1;
                findings.push({
                  arm: 'uninterpolated',
                  file: rel,
                  key: label,
                  sig: `unfilled(${required.join(',')})`,
                  where,
                  detail: `${name}() returns the entry without interpolating it, and ${label} declares {${required.join('} {')}} - the placeholders reach the screen`,
                });
              } else {
                if (resolved.family) buckets.family += 1;
                else if (chain.size) buckets.chain += 1;
                else buckets.exact += 1;
                if (missing.length) {
                  findings.push({
                    arm: 'missing',
                    file: rel,
                    key: label,
                    sig: `missing(${missing.join(',')})`,
                    where,
                    detail: `${label} declares {${missing.join('} {')}} and the call supplies {${[...supplied].join(', ') || 'nothing'}}`,
                  });
                }
                if (extra.length) {
                  findings.push({
                    arm: 'extra',
                    file: rel,
                    key: label,
                    sig: `extra(${extra.join(',')})`,
                    where,
                    detail: `${label} declares no {${extra.join('} {')}} and the call passes it`,
                  });
                }
              }
              if (unknown.length) {
                unreadable.push({
                  where,
                  file: rel,
                  shape: `${name}(${source})`,
                  reason: `some keys in no dictionary entry: ${unknown.join(', ')}`,
                });
              }
            }
          }
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  if (sawSubject) filesWithSubjects += 1;
}

const measured = buckets.exact + buckets.chain + buckets.family + buckets.uninterpolated;
const total = measured + unreadable.length;
if (callSites === 0) {
  console.error(
    `token params: NOT MEASURED - ${files.length} file(s) walked and not one call to t(), tOr(), textForKey() or roleTextFor(). A tree with no call site is not a tree with no disagreement.`,
  );
  process.exit(2);
}
if (measured === 0) {
  console.error(
    `token params: NOT MEASURED - ${callSites} call site(s) walked and none of them readable (${unreadable.length} unreadable). A gate that can read nothing cannot pass anything.`,
  );
  process.exit(2);
}
if (measured + unreadable.length !== callSites) {
  // AN ACCOUNTING ERROR IS A GATE ERROR, NOT A TREE ERROR. Every call site must land in exactly one
  // bucket; a site that lands in none is the empty-subject defect wearing a different hat.
  console.error(
    `token params: NOT MEASURED - ${callSites} call site(s) walked but the buckets hold ${measured + unreadable.length} (${measured} measured, ${unreadable.length} unreadable). The gate cannot account for its own subjects.`,
  );
  process.exit(2);
}

// ---------------------------------------------------------------------------------------------
// The ratchet: the ceiling is zero and may only fall, in both units, on both populations.
// ---------------------------------------------------------------------------------------------

const idOf = (finding) => `${finding.file}|${finding.arm}|${finding.key}|${finding.sig}`;
const unreadableId = (entry) => `${entry.file}|unreadable|${entry.shape}`;
for (const finding of findings) finding.id = idOf(finding);
for (const entry of unreadable) entry.id = unreadableId(entry);

function areaOf(rel) {
  const app = /apps\/web\/src\/app\/\(app\)\/([^/]+)\//.exec(rel);
  if (app) return app[1];
  if (/apps\/web\/src\/components\//.test(rel)) return 'components';
  if (/apps\/web\/src\/lib\//.test(rel)) return 'lib';
  return 'other';
}

const header = `token params: ${total} call site(s) over ${filesWithSubjects} of ${files.length} file(s), ${dictionary.keys} dictionary key(s) in ${dictionary.locales.length} locales`;
console.log(header);
console.log(
  `  exact        ${buckets.exact}  a literal key and a params object or none, compared in both directions`,
);
console.log(
  `  chain        ${buckets.chain}  tokens supplied by a .replace() chain at or above the call`,
);
console.log(
  `  family       ${buckets.family}  a template key whose every matching entry declares one token set`,
);
console.log(
  `  uninterp.    ${buckets.uninterpolated}  tOr()/textForKey() - read by the same resolution, without interpolation`,
);
console.log(
  `  unreadable   ${unreadable.length}  a key or params this gate cannot read (pinned, and printed below)`,
);
if (dictionary.unreadableEntries.length) {
  console.log(
    `  entries whose text is not a literal: ${dictionary.unreadableEntries.length} (${dictionary.unreadableEntries.slice(0, 5).join(', ')})`,
  );
}

if (WRITE_ARG) {
  const byArea = {};
  for (const finding of findings)
    byArea[areaOf(finding.file)] = (byArea[areaOf(finding.file)] ?? 0) + 1;
  const unreadableByReason = {};
  for (const entry of unreadable) {
    const reason = entry.reason.replace(/`[^`]*`/g, '`…`').replace(/\(.*?\)/g, '(…)');
    unreadableByReason[reason] = (unreadableByReason[reason] ?? 0) + 1;
  }
  const payload = {
    note:
      'A CEILING THAT MAY ONLY FALL, IN TWO POPULATIONS. `pinned` is every disagreement between a dictionary entry and ' +
      'its t() call site, by file + arm + key + direction rather than by line, so an edit above it does not break the ' +
      'match. `unreadable` is every call site whose key or params this gate cannot read - a subject it cannot prove ' +
      'either way, pinned so that a new one fails instead of joining a number nobody compares. Both may only fall: ' +
      'removing an entry is a fix, adding one is the thing this file exists to prevent. Written by ' +
      'check-token-params.mjs --write-ratchet.',
    ceiling: new Set(findings.map((finding) => finding.id)).size,
    occurrences: findings.length,
    byArea,
    pinned: [
      ...new Map(
        findings.map((finding) => [
          finding.id,
          {
            id: finding.id,
            area: areaOf(finding.file),
            where: finding.where,
            detail: finding.detail,
          },
        ]),
      ).values(),
    ],
    unreadable: {
      ceiling: new Set(unreadable.map((entry) => entry.id)).size,
      occurrences: unreadable.length,
      byReason: unreadableByReason,
      pinned: [
        ...new Map(
          unreadable.map((entry) => [
            entry.id,
            { id: entry.id, area: areaOf(entry.file), where: entry.where, reason: entry.reason },
          ]),
        ).values(),
      ],
    },
  };
  writeFileSync(join(ROOT, WRITE_ARG), `${JSON.stringify(payload, null, 2)}\n`);
  console.log(
    `wrote ${WRITE_ARG}: ${payload.ceiling} unique disagreement(s) (${payload.occurrences} occurrence(s)) over ${new Set(findings.map((f) => f.file)).size} file(s); ` +
      `${payload.unreadable.ceiling} unique unreadable call site(s) (${payload.unreadable.occurrences} occurrence(s)) over ${new Set(unreadable.map((u) => u.file)).size} file(s)`,
  );
  process.exit(0);
}

if (argv.includes('--list-unreadable')) {
  for (const entry of unreadable)
    console.log(`  unreadable  ${entry.where}  ${entry.shape}  - ${entry.reason}`);
}

if (RATCHET_ARG) {
  const budget = JSON.parse(readFileSync(join(ROOT, RATCHET_ARG), 'utf8'));
  const pinned = new Map((budget.pinned ?? []).map((entry) => [entry.id, entry]));
  const nowIds = new Set(findings.map((finding) => finding.id));
  const fresh = findings.filter((finding) => !pinned.has(finding.id));
  const stale = [...pinned.keys()].filter((id) => !nowIds.has(id));
  const ceiling = typeof budget.ceiling === 'number' ? budget.ceiling : pinned.size;
  const occurrenceCeiling =
    typeof budget.occurrences === 'number' ? budget.occurrences : findings.length;

  // THE UNREADABLE POPULATION IS PINNED WITH THE SAME TWO UNITS. It used to be printed and never
  // compared, which made it the way around the gate: write `t(someVariable)` and the call site left the
  // measured set without any number moving. A pinned unreadable call site may only fall, and a new one
  // fails - including a second occurrence of a pinned one at a new site, which is what `occurrences` is
  // for.
  const pinnedUnreadable = new Map(
    (budget.unreadable?.pinned ?? []).map((entry) => [entry.id, entry]),
  );
  const unreadableIds = new Set(unreadable.map((entry) => entry.id));
  const freshUnreadable = unreadable.filter((entry) => !pinnedUnreadable.has(entry.id));
  const staleUnreadable = [...pinnedUnreadable.keys()].filter((id) => !unreadableIds.has(id));
  const unreadableCeiling =
    typeof budget.unreadable?.ceiling === 'number'
      ? budget.unreadable.ceiling
      : pinnedUnreadable.size;
  const unreadableOccurrences =
    typeof budget.unreadable?.occurrences === 'number'
      ? budget.unreadable.occurrences
      : unreadable.length;

  const units = [];
  if (pinned.size !== ceiling) {
    units.push(
      `the file records ceiling ${ceiling} and pins ${pinned.size} unique id(s) - the two sides are in different units`,
    );
  }
  if (findings.length > occurrenceCeiling) {
    units.push(
      `${findings.length} occurrence(s) against a recorded ${occurrenceCeiling}: a pinned disagreement is now made at a new call site`,
    );
  }
  if (pinnedUnreadable.size !== unreadableCeiling) {
    units.push(
      `the unreadable block records ceiling ${unreadableCeiling} and pins ${pinnedUnreadable.size} unique id(s) - the two sides are in different units`,
    );
  }
  if (unreadable.length > unreadableOccurrences) {
    units.push(
      `${unreadable.length} unreadable occurrence(s) against a recorded ${unreadableOccurrences}: a pinned unreadable call site is now made at a new site`,
    );
  }

  for (const finding of findings) {
    if (pinned.has(finding.id))
      console.log(`  pinned [${finding.arm}] ${finding.where}  ${finding.detail}`);
    else console.log(`  NEW    [${finding.arm}] ${finding.where}  ${finding.detail}`);
  }
  for (const entry of unreadable) {
    if (pinnedUnreadable.has(entry.id))
      console.log(`  pinned [unreadable] ${entry.where}  ${entry.shape} - ${entry.reason}`);
    else console.log(`  NEW    [unreadable] ${entry.where}  ${entry.shape} - ${entry.reason}`);
  }
  for (const unit of units) console.log(`  UNIT   ${unit}`);
  for (const id of stale)
    console.log(
      `  stale  ${id} - no longer present; remove it from ${RATCHET_ARG} (the ceiling may only fall)`,
    );
  for (const id of staleUnreadable)
    console.log(
      `  stale  ${id} - no longer unreadable; remove it from ${RATCHET_ARG} (the ceiling may only fall)`,
    );

  const problems =
    fresh.length + stale.length + units.length + freshUnreadable.length + staleUnreadable.length;
  if (problems > 0) {
    console.error(
      `FAIL  ${fresh.length} new disagreement(s), ${stale.length} stale pin(s), ${freshUnreadable.length} new unreadable call site(s), ` +
        `${staleUnreadable.length} stale unreadable pin(s), ${units.length} unit problem(s); ${pinned.size} unique disagreement(s) pinned over ` +
        `${new Set(findings.map((f) => f.file)).size} file(s) and ${pinnedUnreadable.size} unreadable over ${new Set(unreadable.map((u) => u.file)).size} file(s), ` +
        `over ${total} call site(s). A new disagreement is the defect this gate exists to catch; a new unreadable call site is a subject it ` +
        'cannot prove; a stale pin is the ceiling asking to be lowered.',
    );
    process.exit(1);
  }
  console.log(
    `PASS  ${pinned.size} unique disagreement(s) pinned of ${ceiling} recorded (${findings.length} occurrence(s) of ${occurrenceCeiling}); ` +
      `${pinnedUnreadable.size} unreadable call site(s) pinned of ${unreadableCeiling} recorded (${unreadable.length} occurrence(s) of ${unreadableOccurrences}); ` +
      `0 new, 0 stale, over ${total} call site(s) checked (${buckets.exact} exact, ${buckets.chain} chain, ${buckets.family} family, ` +
      `${buckets.uninterpolated} uninterpolated, ${unreadable.length} unreadable)`,
  );
  process.exit(0);
}

for (const finding of findings)
  console.log(`  FINDING [${finding.arm}] ${finding.where}  ${finding.detail}`);
for (const entry of unreadable)
  console.log(`  UNREADABLE ${entry.where}  ${entry.shape} - ${entry.reason}`);
if (findings.length === 0 && unreadable.length === 0) {
  console.log(
    `PASS  every dictionary token has a param at its call site, and no call site passes a param its entry does not declare ` +
      `(${measured} of ${total} call site(s) compared, ${unreadable.length} unreadable)`,
  );
  process.exit(0);
}
console.error(
  `FAIL  ${findings.length} disagreement(s) between a dictionary entry and its call site, ${unreadable.length} call site(s) this gate cannot read. ` +
    'Without a --ratchet every one of them is unpinned, so none of them may pass.',
);
process.exit(1);

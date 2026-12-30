/**
 * Class-token gate.
 *
 * A class name that the stylesheet never generated is not a style, it is a
 * comment: the element renders unstyled and nothing fails. That is how the
 * catalogue import modal ended up reporting a failed import with no danger
 * colour, and how the permissions screen lost four of its classes to a
 * vocabulary from another design system.
 *
 * So: compile the app's real stylesheet from globals.css through the app's own
 * postcss pipeline, read every class token the app writes, and fail on any token
 * the compiled CSS does not contain.
 *
 * Two things this has to get right, both learned the hard way:
 *  - CSS escapes a leading digit, so the rule for 2xl:flex is written
 *    .\32 xl\:flex. A matcher that searches for ".2xl\:flex" finds nothing and
 *    reports a confident zero. Selectors are unescaped before comparing.
 *  - people write classes in cn('a', cond && 'b') as well as in className="a".
 *    Every string argument of every cn() call is read, not just the first.
 *
 * Ratchet: RATCHET lists the tokens still known to be dead, one per line. The
 * target is zero, and the file may only shrink: a token that starts resolving
 * must be deleted from it, and a token that stops resolving fails the gate.
 */
import { readFileSync, writeFileSync, readdirSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const APP = dirname(dirname(fileURLToPath(import.meta.url)));
const SRC = join(APP, 'src');
const CSS = join(APP, 'src/app/globals.css');
const OUT = '/tmp/class-tokens-compiled.css';
const RATCHET_FILE = join(APP, 'scripts/class-tokens.ratchet.json');

// Resolved from the app's own dependencies, not from an absolute path. These were
// two /tmp/ui/node_modules/.pnpm/... strings, which meant this gate could only
// ever run on the machine that wrote them: on any other checkout it died with
// ERR_MODULE_NOT_FOUND and the token gate was red for a reason that had nothing
// to do with the tokens.
const require = createRequire(join(APP, 'package.json'));
// postcss is not a direct dependency of the app; it is the one @tailwindcss/postcss
// itself resolves, so it is asked for from that package's own position rather
// than from a guessed path.
const tailwindRequire = createRequire(require.resolve('@tailwindcss/postcss'));
const postcssModule = tailwindRequire('postcss');
const tailwindModule = require('@tailwindcss/postcss');
const postcss = postcssModule.default ?? postcssModule;
const tailwind = tailwindModule.default ?? tailwindModule;

const built = await postcss([tailwind()]).process(readFileSync(CSS, 'utf8'), { from: CSS });
writeFileSync(OUT, built.css);

/** Unescape a CSS identifier the way the browser does: \32 <space> is "2". */
const unescape = (s) =>
  s
    .replace(/\\([0-9a-fA-F]{1,6})\s?/g, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/\\(.)/g, '$1');

// Escaped sequences must be consumed as one unit, or "\32 xl" splits at the space.
const SELECTOR = /\.((?:\\[0-9a-fA-F]{1,6}\s?|\\[\s\S]|[^\s{},:>+~()[\].\\])+)/g;
const present = new Set();
for (const match of built.css.matchAll(SELECTOR)) present.add(unescape(match[1]));

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return walk(path);
    return /\.(tsx|ts)$/.test(name) ? [path] : [];
  });

/**
 * Every string literal inside a cn(...) call, plus every className literal.
 *
 * A scanner rather than a regex, because a cn() call carries comments (a
 * sentence about focus being visible is not four class names) and template
 * literals whose ${} expressions hold further class strings.
 */
function literalsIn(body) {
  const out = [];
  // Which parentheses we are inside, and whether each one opened a CALL's argument list. A literal that is
  // an argument to a call is not a class: `${payBlocker === t('pos.pay_blocked_checking') ? 'a' : 'b'}` inside
  // a className is a comparison against a translated sentence, and reading the sentence as a class token
  // reported an "unresolved token" that no stylesheet could ever contain - a blind spot of this reader
  // wearing the clothes of a defect in the page. cn/clsx/twMerge are exempt because their arguments ARE
  // classes.
  const CLASS_HELPERS = /^(?:cn|clsx|twMerge|classNames)$/;
  const calls = [];
  let i = 0;
  while (i < body.length) {
    const ch = body[i];
    if (ch === '(') {
      const named = /([A-Za-z_$][\w$]*)\s*$/.exec(body.slice(0, i).trimEnd());
      calls.push(Boolean(named) && !CLASS_HELPERS.test(named[1]));
      i++;
      continue;
    }
    if (ch === ')') {
      calls.pop();
      i++;
      continue;
    }
    if (ch === '/' && body[i + 1] === '/') {
      const nl = body.indexOf('\n', i);
      i = nl === -1 ? body.length : nl + 1;
      continue;
    }
    if (ch === '/' && body[i + 1] === '*') {
      const close = body.indexOf('*/', i + 2);
      i = close === -1 ? body.length : close + 2;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      const quote = ch;
      const start = i;
      let value = '';
      i++;
      while (i < body.length && body[i] !== quote) {
        if (body[i] === '\\') {
          value += body[i + 1] ?? '';
          i += 2;
          continue;
        }
        value += body[i];
        i++;
      }
      i++;
      // A literal compared against something is not a class: `tab === 'create' ? 'a b' : 'c'` lives
      // inside a className expression, and reading 'create' as a class token is how this gate
      // reported a token that no stylesheet could ever contain.
      const before = body.slice(0, start).trimEnd();
      if (/(?:===|!==|==|!=)$/.test(before)) continue;
      if (calls.includes(true)) continue;
      if (quote === '`') {
        // Classes outside the expressions, then the literals inside them.
        out.push(value.replace(/\$\{[^}]*\}/g, ' '));
        for (const nested of value.matchAll(/\$\{([^}]*)\}/g)) {
          out.push(...literalsIn(nested[1]));
        }
      } else {
        out.push(value);
      }
      continue;
    }
    i++;
  }
  return out;
}

function tokensOf(source) {
  const found = [];
  const push = (text) => {
    for (const raw of text.split(/\s+/)) {
      const token = raw.trim();
      if (!token) continue;
      if (/['"`$<>{}(),=|?&;:]/.test(token)) continue;
      if (/^\d+$/.test(token)) continue;
      found.push(token);
    }
  };

  for (const m of source.matchAll(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{'([^']*)'\})/g)) {
    push(m[1] ?? '');
    if (m[2] !== undefined) for (const lit of literalsIn('`' + m[2] + '`')) push(lit);
    push(m[3] ?? '');
  }

  for (const m of source.matchAll(/\bcn\(/g)) {
    let depth = 0;
    let i = m.index + m[0].length - 1;
    let body = '';
    for (; i < source.length; i++) {
      const ch = source[i];
      if (ch === '(') depth++;
      else if (ch === ')') {
        depth--;
        if (depth === 0) break;
      }
      body += ch;
    }
    for (const lit of literalsIn(body)) push(lit);
  }
  return found;
}

/**
 * Literals that reach cn() but are not classes: the operands of a comparison
 * that sits inside the call, such as cn(locale === 'ar' && ...). Listed rather
 * than filtered by shape, so the gate reports what it saw instead of guessing.
 */
const NOT_CLASSES = new Set(['ar', 'en', 'grace']);

// --plant feeds one synthetic source through the same token reader, carrying a class that cannot be in the
// compiled stylesheet. If the reader reports it as dead, the gate is reading class names; if not, it is
// reporting a number about something else.
const PLANT = process.argv.includes('--plant');
const PLANT_TOKEN = 'plant-token-not-in-the-stylesheet-xyz';
// The second half of the plant is the other direction: a translation key passed to t() inside a className
// expression must NOT come back as a class token. Without it the plant only proves the reader reads
// something, and this gate once reported a sentence as a lost class.
const PLANT_KEY = 'plant-translation-key-not-a-class';
const PLANT_SOURCE = [
  `export const planted = <div className="flex ${PLANT_TOKEN}" />;`,
  "export const planted2 = <div className={`p-2 ${cond === t('" +
    PLANT_KEY +
    "') ? 'a' : 'b'}`} />;",
].join('\n');

const used = new Map();
const FILES = walk(SRC);
if (FILES.length === 0) {
  console.log(
    `FAIL: the walk found no source under ${SRC} - a glob that stopped matching is not a clean tree`,
  );
  process.exit(1);
}
for (const file of FILES) {
  const source = readFileSync(file, 'utf8');
  for (const token of tokensOf(source)) {
    if (NOT_CLASSES.has(token)) continue;
    if (!used.has(token)) used.set(token, relative(APP, file));
  }
}

// --- a clamp that a display utility silently defeats -----------------------
// line-clamp-2 sets `display: -webkit-box`. Put `block` beside it and block
// wins on display, the box is gone and the clamp never applies: the catalogue's
// phone rows carried both, so a three-line ingredient pushed the row taller
// instead of ending in an ellipsis. Nothing failed - the classes all resolve,
// which is exactly why the token check above cannot see it.
const CLAMP = /(?:^|\s)line-clamp-\d+/;
const DISPLAY_UTILITY =
  /(?:^|\s)(?:[a-z0-9-]+:)*(?:block|inline-block|inline|flex|inline-flex|grid|inline-grid|table)(?:\s|$)/;
const clampClashes = [];
for (const file of walk(SRC)) {
  const source = readFileSync(file, 'utf8');
  for (const m of source.matchAll(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{'([^']*)'\})/g)) {
    const value = m[1] ?? m[2] ?? m[3] ?? '';
    if (CLAMP.test(value) && DISPLAY_UTILITY.test(value)) {
      clampClashes.push([relative(APP, file), value.replace(/\s+/g, ' ').trim().slice(0, 90)]);
    }
  }
}

if (PLANT) {
  for (const token of tokensOf(PLANT_SOURCE)) used.set(token, 'plant/synthetic.tsx');
}

const ratchet = JSON.parse(readFileSync(RATCHET_FILE, 'utf8'));
const dead = [...used.entries()]
  .filter((entry) => !present.has(entry[0]))
  .sort(([a], [b]) => a.localeCompare(b));

if (PLANT) {
  const caught = dead.some(([token]) => token === PLANT_TOKEN);
  if (!caught) {
    console.error(
      `class tokens: PLANT NOT CAUGHT - ${PLANT_TOKEN} was written in a source and not reported as dead, so this gate is not reading class names.`,
    );
    process.exit(2);
  }
  const leaked = [...used.keys()].some((token) => token === PLANT_KEY);
  if (leaked) {
    console.error(
      `class tokens: PLANT LEAKED - the translation key ${PLANT_KEY} inside a className expression was read as a class token, so a t() call in a className is being reported as a lost class.`,
    );
    process.exit(2);
  }
  console.log(
    `class tokens: plant caught - ${PLANT_TOKEN} reported dead; the t('${PLANT_KEY}') argument inside a className was not read as a class (${dead.length} dead token(s) in this run)`,
  );
  process.exit(0);
}

const unexpected = dead.filter((entry) => !ratchet.includes(entry[0]));
const stale = ratchet.filter((token) => !dead.some(([deadToken]) => deadToken === token));

// EVERY GATE COUNTS WHAT IT LOOKED AT, AND A COUNT OF ZERO REFUSES A VERDICT. An empty source walk
// left every set empty - used, dead, unexpected, stale - so the gate printed OK having compared
// nothing against nothing. Two inputs, two counts, and either one empty is a refusal.
if (used.size === 0 || present.size === 0) {
  console.error(
    `✖ REFUSING: looked for class names in ${relative(APP, SRC)} and selectors in the compiled ` +
      `stylesheet, found ${used.size} used and ${present.size} compiled - ` +
      'with either input empty, "0 unresolved" is a pass over nothing.',
  );
  process.exit(2);
}

console.log(
  `class tokens: ${used.size} used, ${present.size} selectors in the compiled stylesheet, ${dead.length} unresolved, ${ratchet.length} on the ratchet`,
);
for (const [token, file] of dead)
  console.log(`  ${ratchet.includes(token) ? '·' : '✗'} ${token}  ${file}`);
if (stale.length) {
  console.log(
    `\nratchet entries that now resolve and must be deleted from ${relative(APP, RATCHET_FILE)}: ${stale.join(', ')}`,
  );
}
for (const [file, value] of clampClashes) {
  console.log(`  ✗ line-clamp defeated by a display utility  ${file}  ${value}`);
}
if (unexpected.length || stale.length || clampClashes.length) {
  console.log(
    `\nFAIL: ${unexpected.length} new unresolved class token(s), ${stale.length} stale ratchet entry(ies), ${clampClashes.length} defeated line-clamp(s)`,
  );
  process.exit(1);
}
console.log('class-token gate OK');

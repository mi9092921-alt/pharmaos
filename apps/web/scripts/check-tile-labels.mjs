/**
 * Home tile label gate.
 *
 * Three labels tonight were found by a picture: one truncated mid-word, one read
 * as broken because its last word was cut, one needed an ellipsis the reviewer
 * had to notice. A label that needs an ellipsis in a 157px tile at 390 is a
 * layout failure the build can refuse, the same way the contrast gate refuses a
 * ratio and the class-token gate refuses a dead class.
 *
 * Method: build the harness page (the real app in the real shell, every tile
 * rendered from the real tile list), open it at each width the app runs at in
 * headless Chrome over CDP, and assert THREE things about every tile label:
 *
 *   1. THE WORDS ARE THE WORDS. The rendered text must equal the text recorded in
 *      tile-labels-text.json for that tile key. This is the assertion that was
 *      missing, and it is here because of how this gate was last beaten: the
 *      expiring_90 label was 91px in an 85px column, and it went green when a
 *      mechanical commit shortened the copy to «تنتهي 3 أشهر» while moving strings
 *      between patches. A width comparison cannot see that - a shorter string
 *      passes it perfectly - so the gate now refuses a changed string until
 *      somebody records the change on purpose with --record.
 *   2. NOTHING IS CLIPPED. scrollWidth within clientWidth AND scrollHeight within
 *      clientHeight. The second half is the one that matters once a label is
 *      allowed to wrap: a two-line label in a one-line box clips vertically, and
 *      the old width-only comparison called that a pass.
 *   3. NO ELLIPSIS IN THE COMPUTED TEXT. text-overflow: ellipsis with content that
 *      does not fit is the failure the reviewer had to catch by eye.
 *
 * A label that legitimately cannot fit gets a narrow variant - it wraps and the
 * tile grows a line - not an ellipsis for a reviewer to catch, and not a shorter
 * sentence for the gate to be happy about.
 */
import { spawn, execFileSync } from 'node:child_process';
import { assertFreshBundle } from '../harness/bundle-fresh.mjs';

assertFreshBundle();
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { URL } from 'node:url';

const APP = new URL('..', import.meta.url).pathname;
const PORT = 9931;
// THE WIDTHS THE APP ACTUALLY RUNS AT, not the one width that was convenient. A gate that measures one
// width certifies one width: this one measured 390 and reported OK while the same label needed 91px in
// the 79px a tile gives at 820. 390 is the phone, 820 the till at its narrowest with the strip in its
// dot state, 1100 a counter monitor.
const WIDTHS = [390, 820, 1100];
const HEIGHT = 844;
const CHROME = '/usr/bin/google-chrome-stable';
// The environment this gate measured in, and the record of the one it is allowed to answer in.
// The verdict turned out to depend on it: the same tree, the same 34 tiles, one label overflowing
// on one machine and fitting on another. A gate that answers differently depending on which
// Chromium and which font bytes are present is not a gate, so it records what it used and refuses
// to answer when that differs from the record rather than answering differently.
const ENV_RECORD = new URL('tile-labels-env.json', import.meta.url).pathname;

// THE PROXY DIED WITH THE FONT. This gate used to hash the bytes of @fontsource-variable/cairo, and
// Cairo was removed from the product on purpose (globals.css:180, layout.tsx:6): the package is not in
// pnpm-lock.yaml, is in no package.json and is not on disk, so the hash read a dependency the product
// stopped shipping. In a fresh clone that threw ENOENT, and a gate that crashes with a stack is
// indistinguishable from a gate that is broken. Two things replace it, and neither is a proxy:
//
//   1. the family the app DECLARES, read out of globals.css on every run, so the record cannot go stale
//      behind the product - a second copy of a token is exactly what went stale here;
//   2. which of those families this browser actually HAS, measured by advance width against a family
//      name that cannot exist. FontFaceSet.check() was tried first and is useless for this: with
//      document.fonts.size at 0 it answered true for every name including the removed Cairo face.
//
// If the app ships bundled font bytes they are hashed and counted. If it ships a system stack there are
// no bytes to hash, and the verdict says that instead of pretending to have hashed something.
function bundledFonts() {
  const roots = ['src/app', 'public', '../public'].map(
    (dir) => new URL(`${dir}/`, import.meta.url).pathname,
  );
  const files = [];
  const walk = (dir) => {
    if (!existsSync(dir)) return;
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = `${dir}${entry.name}`;
      if (entry.isDirectory()) walk(`${full}/`);
      else if (/\.(woff2?|ttf|otf)$/i.test(entry.name)) files.push(full);
    }
  };
  for (const root of roots) walk(root);
  if (files.length === 0) return { hash: null, files: [] };
  const hash = createHash('sha256');
  for (const file of [...files].sort()) {
    hash.update(file.slice(file.lastIndexOf('/') + 1));
    hash.update(readFileSync(file));
  }
  return {
    hash: hash.digest('hex').slice(0, 16),
    files: files.map((f) => f.slice(f.lastIndexOf('/') + 1)),
  };
}

// The declared Arabic stack, from the stylesheet the product ships.
function declaredArabic() {
  const css = readFileSync(new URL('../src/app/globals.css', import.meta.url), 'utf8');
  const match = /--font-arabic:\s*([^;]+);/.exec(css);
  return match ? match[1].trim() : null;
}

const bundled = bundledFonts();
const declaredFamily = declaredArabic();
if (!declaredFamily) {
  console.log(
    'REFUSING a verdict: globals.css declares no --font-arabic, so there is no family these labels are supposed to render in. A width measured against no declared family is not a measurement of this product.',
  );
  process.exit(2);
}

const chromiumVersion = execFileSync(CHROME, ['--version'], { encoding: 'utf8' }).trim();

// The page the gate measures: built from the current source, not a stored copy.
execFileSync('node', [`${APP}harness/render.mjs`], {
  env: {
    ...process.env,
    HARNESS_BUILD_ONLY: '1',
    HARNESS_PAGE: 'home',
    HARNESS_OUT: '/tmp/harness/dist',
    // THIS CALLER WANTS A BUILD, NOT EVIDENCE. render.mjs refuses a run with no HARNESS_PACK because every frame
    // it writes would carry no measurement - a guard added for the packs, and right for them. This gate uses the
    // build and reads the rendered page itself; it writes no frame anybody scores, so it declares that and takes
    // the escape hatch rather than inventing a pack directory. Before this line the two disagreed and the gate
    // could not pass for any branch: 'REFUSING: HARNESS_PACK is not set', exit 78.
    HARNESS_ALLOW_BARE_FRAMES: '1',
  },
  stdio: 'pipe',
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// A BROWSER THAT NEVER ATTACHED IS NOT A FAILING PAGE, AND IT IS NOT A STACK TRACE EITHER.
//
// Measured 30 Dec 2026, run 52644445129 job 162914050137 on integration b795ed4: the DevTools list never
// produced a page target, so `page` was undefined and `new WebSocket(page.webSocketDebuggerUrl)` threw
// "TypeError: Cannot read properties of undefined (reading 'webSocketDebuggerUrl')". A whole JS job went
// red on a stack trace that named no page, no row and no rule - which is the noise that hides the real
// state, and the real state was "nothing was measured here".
//
// The precedent in this tree is check-capture-mode (commit 2cc4cc8): retry the attach on a fresh port,
// keep chrome's own stderr, and exit 78 with a sentence when it still cannot attach. The register reads 78
// as NOT MEASURED with a reason, so a missing browser says so instead of pretending to be a red about the
// page. This gate does the same, in the same three states: green, red, not measured with a reason.
const ATTACH_ATTEMPTS = 2;
const ATTACH_POLLS = 150; // 150 x 200ms = 30s per attempt

async function attach(port) {
  const said = [];
  const chrome = spawn(
    CHROME,
    [
      '--headless=new',
      '--no-sandbox',
      '--disable-gpu',
      '--hide-scrollbars',
      '--allow-file-access-from-files',
      `--remote-debugging-port=${port}`,
      `--window-size=${WIDTHS[0]},${HEIGHT}`,
      'about:blank',
    ],
    { stdio: ['ignore', 'ignore', 'pipe'] },
  );
  chrome.stderr.on('data', (chunk) => said.push(String(chunk)));
  let target;
  for (let i = 0; i < ATTACH_POLLS && !target; i += 1) {
    let list = [];
    try {
      list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    } catch {
      // Chrome is still starting; the loop retries.
    }
    target = list.find((candidate) => candidate.type === 'page' && candidate.webSocketDebuggerUrl);
    if (!target) await sleep(200);
  }
  if (!target) {
    chrome.kill();
    return { chrome: null, target: null, said: said.join('').trim() };
  }
  return { chrome, target, said: '' };
}

let chrome = null;
let page = null;
for (let attempt = 1; attempt <= ATTACH_ATTEMPTS && !page; attempt += 1) {
  const tried = await attach(PORT + attempt);
  if (tried.target) {
    chrome = tried.chrome;
    page = tried.target;
    break;
  }
  const why = tried.said ? tried.said.split('\n').slice(-3).join(' | ') : 'chrome said nothing';
  console.error(
    `tile-labels: attempt ${attempt} of ${ATTACH_ATTEMPTS} opened no DevTools target on ${CHROME} - ${why}`,
  );
}
if (!page) {
  console.error(
    `NOT RUN  check:labels could not attach to a browser after ${ATTACH_ATTEMPTS} attempts (exit 78: there is nothing to measure in this environment, and that is not a finding about a label). The widths this gate measures are ${WIDTHS.join(', ')} at ${HEIGHT}px.`,
  );
  process.exit(78);
}
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve) => ws.addEventListener('open', resolve, { once: true }));
let id = 0;
const pending = new Map();
ws.addEventListener('message', (event) => {
  const message = JSON.parse(event.data);
  if (message.id && pending.has(message.id)) {
    pending.get(message.id)(message.result);
    pending.delete(message.id);
  }
});
const send = (method, params = {}) =>
  new Promise((resolve) => {
    const n = ++id;
    pending.set(n, resolve);
    ws.send(JSON.stringify({ id: n, method, params }));
  });

await send('Page.enable');

const EXPR = `
(() => {
  const pairs = [];
  const seen = new Set();
  const push = (el, kind, key, labelEl) => {
    if (seen.has(el)) return;
    seen.add(el);
    const label = labelEl || el.querySelector('[data-icon-slot-label]') || el;
    const text = (label.textContent || '').trim();
    const icon = el.querySelector('[data-icon-slot-icon]') || el.querySelector('svg');
    if (!text || !icon) return;
    const style = getComputedStyle(label);
    pairs.push({
      kind,
      key,
      text,
      scrollWidth: label.scrollWidth,
      clientWidth: label.clientWidth,
      scrollHeight: label.scrollHeight,
      clientHeight: label.clientHeight,
      boxWidth: el.clientWidth,
      fontSize: style.fontSize,
      family: style.fontFamily,
      textOverflow: style.textOverflow,
      whiteSpace: style.whiteSpace,
      lines: (() => {
        const range = document.createRange();
        range.selectNodeContents(label);
        return new Set([...range.getClientRects()].map((box) => Math.round(box.top))).size;
      })(),
    });
  };
  for (const tile of document.querySelectorAll('[data-home-tile], [data-home-tile-soon]')) {
    push(tile.querySelector('[data-icon-slot]') || tile, 'tile', tile.getAttribute('data-home-tile') || tile.getAttribute('data-home-tile-soon'));
  }
  // EVERY OTHER ICON AND LABEL PAIR ON THE PAGE: the tab strip's chips, the rail, the topbar,
  // every IconSlot inside a button or a card. Same contract - data-icon-slot wraps an icon and
  // a label - so the same three assertions apply. Until this loop existed the gate measured
  // the home screen's tiles and reported the app's labels checked.
  let n = 0;
  for (const slot of document.querySelectorAll('[data-icon-slot]')) {
    push(slot, 'slot', 'slot-' + n++);
  }
  // THE TAB STRIP. Its chips are icon + label pairs and they do NOT carry the IconSlot
  // contract - they are their own component - so a sweep written against data-icon-slot
  // alone measures the home screen and reports the app checked. The label is the deepest
  // text-bearing span inside the chip's button, which is the node the strip truncates.
  for (const chip of document.querySelectorAll('[data-tab-chip]')) {
    const button = chip.querySelector('[data-tab]');
    if (!button) continue;
    const spans = [...button.querySelectorAll('span')].filter(
      (el) => el.children.length === 0 && (el.textContent || '').trim(),
    );
    const labelEl = spans[0];
    if (!labelEl) continue;
    push(chip, 'chip', 'chip-' + (button.getAttribute('data-tab') || n++), labelEl);
  }
  const probe = document.querySelector('[data-icon-slot-label]');
  // WHICH DECLARED FAMILY THIS BROWSER ACTUALLY HAS, measured rather than asked: a family whose advance
  // width equals the width of a family name that cannot exist is not installed. The widths are printed,
  // so a reader can see the evidence rather than a boolean.
  const ctx = document.createElement('canvas').getContext('2d');
  const widthIn = (family) => {
    ctx.font = '16px ' + family;
    return Math.round(ctx.measureText('بين 1 و30 يومًا').width * 100) / 100;
  };
  const impossible = widthIn('__no_such_family_installed__');
  const declared = ${JSON.stringify(
    (declaredFamily ?? '').split(',').map((f) => f.trim().replace(/^['"]|['"]$/g, '')),
  )};
  const widths = Object.fromEntries(declared.map((f) => [f, widthIn(f)]));
  return {
    innerWidth,
    pairs,
    bodyChars: (document.body.textContent || '').trim().length,
    declared,
    impossibleWidth: impossible,
    widths,
    installed: declared.filter((f) => widthIn(f) !== impossible),
    labelFamily: probe ? getComputedStyle(probe).fontFamily : null,
  };
})()`;

// THE SWEEP, NOT ONE SCREEN. A label rule enforced on the home page is a rule every other page
// breaks: the strip's chips, the rail, the topbar and each screen's buttons all carry the same
// icon+label contract and none of them was measured. Every page the harness can render is
// walked at every width, and the report says how many pairs it judged - a count of zero is a
// broken sweep, not a clean screen.
const argv = process.argv.slice(2);
const at = (flag, fallback) =>
  argv.indexOf(flag) === -1 ? fallback : argv[argv.indexOf(flag) + 1];
const PAGES = at(
  '--pages',
  'home,pos,catalog,settings,design,cashier,returns,inventory,reports,receipt,exchange',
).split(',');

// The states this gate reaches. One URL per page measures the default screen, and a label
// inside a popover, a dialog or a drawer is outside that sample while the row still reads as
// a pass. `min` is a floor: a state that measures fewer pairs than it holds is a finding,
// because the next step is zero and zero still prints as green.
const STATES = {
  pos: [
    { name: 'default', suffix: '', min: 0 },
    // Measured, not chosen: the POS carries one icon+label pair in each of these states.
    { name: 'cart', suffix: '&cart=1', min: 1 },
    {
      name: 'results',
      suffix:
        '&cart=1&type=%5Bdata-pos-scan%5D%7C%D8%A8%D8%A7%D8%B1%D8%A7%D8%B3%D9%8A%D8%AA%D8%A7%D9%85%D9%88%D9%84',
      min: 0,
    },
    {
      name: 'alternatives',
      suffix: '&cart=1&click=%5Bdata-pos-alternatives-open%5D',
      min: 0,
    },
  ],
};

const statesFor = (page) => STATES[page] ?? [{ name: 'default', suffix: '', min: 0 }];

const runs = [];
for (const page of PAGES) {
  for (const state of statesFor(page)) {
    for (const WIDTH of WIDTHS) {
      await send('Emulation.setDeviceMetricsOverride', {
        width: WIDTH,
        height: HEIGHT,
        deviceScaleFactor: 1,
        mobile: WIDTH < 500,
      });
      await send('Page.navigate', {
        url: `file:///tmp/harness/dist/page.html?theme=light&page=${page}${state.suffix}`,
      });
      await sleep(page === 'home' ? 2500 : state.name === 'default' ? 1200 : 2200);
      const measured = await send('Runtime.evaluate', { returnByValue: true, expression: EXPR });
      if (page === 'home') {
        const shot = await send('Page.captureScreenshot', {
          format: 'png',
          clip: { x: 0, y: 0, width: WIDTH, height: HEIGHT, scale: 1 },
        });
        if (shot?.data)
          writeFileSync(`/tmp/tile-labels-${WIDTH}.png`, Buffer.from(shot.data, 'base64'));
      }
      runs.push({
        page,
        state: state.name,
        min: state.min,
        width: WIDTH,
        ...measured.result.value,
      });
    }
  }
}
chrome.kill();

// The environment is read from the HOME run, which is the page the label widths were
// recorded on - not from runs[0], which is whichever page the caller asked for first. Running
// the sweep for one page made that difference visible: the record then compared pos's font
// against home's and refused a verdict that was not actually in doubt.
const homeRun = runs.find((run) => run.page === 'home') ?? null;
const envSource = homeRun ?? runs[0];
const environment = {
  chromium: chromiumVersion,
  bundledFonts: bundled.hash,
  bundledFiles: bundled.files.length,
  declaredFamily,
  installedFamily: envSource.installed ?? [],
  // A LABEL'S COMPUTED FAMILY IS A PRODUCT FACT, NOT AN ENVIRONMENT ONE. It was in this record, so a
  // component that overrode its own font family read as "the environment changed" and the gate refused
  // with exit 2 - a sentence about the machine for a defect in the app. The environment keeps what the
  // browser brings (Chromium, bundled bytes, installed families); the family an element actually renders
  // in is asserted per pair below, as a finding.
};
// THE FONT SENTENCE, IN THE VERDICT RATHER THAN IN A PROXY. Two facts, both measured on this run:
// what the app ships (bundled bytes, hashed, or a system stack with nothing to hash) and which of the
// declared families this browser actually resolves to. A label width is only the product's width if
// the face is the product's face.
console.log(
  `tile-label fonts: ${bundled.hash ? `${bundled.files.length} bundled file(s) hashed ${bundled.hash}` : 'no bundled font - the app ships a system stack, so there are no font bytes to hash'}; declared ${declaredFamily}; installed here: ${(envSource.installed ?? []).join(', ') || 'none'}; advance widths ${JSON.stringify(envSource.widths ?? {})}`,
);
if (homeRun && (envSource.installed ?? []).length === 0) {
  console.log(
    '\nREFUSING a verdict: none of the families globals.css declares is installed in this browser, so every label width here is measured in a face the product does not name. Install one of them, or record the intended family on purpose.',
  );
  process.exit(2);
}
console.log(`tile-label environment: ${JSON.stringify(environment)}`);

if (!homeRun) {
  // Narrowed sweep: the record was made on home, so there is nothing to compare it against.
  // Say that rather than refusing a verdict the caller did not ask for - and rather than
  // silently comparing one page's font against another's, which is what produced a refusal
  // that looked like an environment change and was not.
  console.log('tile-label environment: not compared, this run did not include home');
}
const recordEnv = argv.includes('--record-env');
const recorded =
  homeRun && !recordEnv
    ? existsSync(ENV_RECORD)
      ? JSON.parse(readFileSync(ENV_RECORD, 'utf8'))
      : null
    : null;
if (homeRun && (recordEnv || !recorded)) {
  writeFileSync(ENV_RECORD, `${JSON.stringify(environment, null, 2)}\n`);
  console.log(
    `tile-label environment ${recordEnv ? 'RE-recorded deliberately' : 'recorded'} at ${ENV_RECORD}; this run is the baseline`,
  );
} else if (homeRun) {
  const differs = Object.keys(environment).filter(
    (key) => JSON.stringify(environment[key]) !== JSON.stringify(recorded[key]),
  );
  if (differs.length) {
    for (const key of differs) {
      console.log(
        `  environment differs in ${key}: recorded ${JSON.stringify(recorded[key])}, now ${JSON.stringify(environment[key])}`,
      );
    }
    console.log(
      '\nREFUSING a verdict: this is not the environment the label widths were measured in. A width that moves with the Chromium or the font bytes is not a property of the label, and answering anyway is how a gate reports a number it did not measure. Re-record deliberately if the environment change is intended.',
    );
    process.exit(2);
  }
  console.log('tile-label environment matches the record');
}

// THE WORDS, recorded deliberately - for the home tiles, which is what the record is for.
const TEXT_RECORD = new URL('tile-labels-text.json', import.meta.url).pathname;
const record = argv.includes('--record');
const expected = existsSync(TEXT_RECORD) ? JSON.parse(readFileSync(TEXT_RECORD, 'utf8')) : null;
const seenText = {};
for (const run of runs)
  for (const pair of run.pairs) if (pair.kind === 'tile') seenText[pair.key] = pair.text;
if (record || !expected) {
  writeFileSync(TEXT_RECORD, `${JSON.stringify(seenText, null, 2)}\n`);
  console.log(
    `${record ? 'recorded' : 'no record found, recording'} the tile label text at ${TEXT_RECORD}: ${Object.keys(seenText).length} labels`,
  );
}

let failures = 0;
let measuredPairs = 0;
for (const run of runs) {
  const pairs = run.pairs;
  measuredPairs += pairs.length;
  const clipped = pairs.filter(
    // Two pixels of slack on the vertical: scrollHeight rounds a line box up, so a
    // single-line label reads 21 against a 19px content box on every tile. The defect this
    // catches is a whole line of difference (42 in 19), not a rounding remainder.
    // Horizontal: one pixel of slack. Vertical: four, because the sweep now meets labels at
    // 16px whose line box rounds to 27 in a 24px content box on every one of them, and a
    // tolerance of two encoded the home tile's 14px label and nothing else. The defect this
    // half catches is a whole line (42 in 19, +23), not a rounding remainder.
    (pair) => pair.scrollWidth > pair.clientWidth + 1 || pair.scrollHeight > pair.clientHeight + 4,
  );
  const ellipsised = pairs.filter(
    (pair) => pair.textOverflow === 'ellipsis' && pair.scrollWidth > pair.clientWidth + 1,
  );
  const reworded =
    expected && run.page === 'home'
      ? pairs.filter(
          (pair) =>
            pair.kind === 'tile' &&
            expected[pair.key] !== undefined &&
            expected[pair.key] !== pair.text,
        )
      : [];
  // THE FAMILY ASSERTION. A label rendered in a family the app does not declare is a label whose width
  // is not the product's width, and the old gate could not see it because it compared font bytes to a
  // stored hash instead of comparing the painted family to the declared one.
  const normalise = (value) =>
    (value ?? '')
      .split(',')
      .map((f) =>
        f
          .trim()
          .replace(/^['"]|['"]$/g, '')
          .toLowerCase(),
      )
      .join(',');
  const familyOff = pairs.filter(
    (pair) => pair.family && normalise(pair.family) !== normalise(declaredFamily),
  );
  const floor = run.min ?? 0;
  if (floor > 0 && pairs.length < floor) {
    console.log(
      `tile labels: ${run.page}/${run.state} at ${run.width}px: BELOW FLOOR, ${pairs.length} pairs against a floor of ${floor} - content left this state; if that was intended, re-choose the floor in the same commit and say why`,
    );
    failures += 1;
  }
  if (pairs.length === 0) {
    // A zero that reads as a pass is how a gate certifies a page it never saw. Say which it
    // is: a page with no icon+label pair, or a page that did not render.
    console.log(
      `tile labels: ${run.page}/${run.state} at ${run.width}px: NOT MEASURED, no icon+label pair on this page (page body ${run.bodyChars} chars)`,
    );
    continue;
  }
  console.log(
    `tile labels: ${run.page}/${run.state ?? 'default'} at ${run.width}px: ${pairs.length} icon+label pairs measured, ${clipped.length} clipped, ${ellipsised.length} with an ellipsis, ${reworded.length} reworded, ${familyOff.length} in an undeclared family`,
  );
  for (const pair of familyOff) {
    console.log(
      `  x ${run.page}/${pair.key}: "${pair.text}" renders in ${pair.family}, and globals.css declares ${declaredFamily}`,
    );
  }
  for (const pair of clipped) {
    console.log(
      `  x ${run.page}/${pair.key}: "${pair.text}" is ${pair.scrollWidth}x${pair.scrollHeight} in ${pair.clientWidth}x${pair.clientHeight} (box ${pair.boxWidth}px, ${pair.lines} line(s), white-space ${pair.whiteSpace}, font ${pair.fontSize})`,
    );
  }
  for (const pair of ellipsised) {
    console.log(
      `  x ${run.page}/${pair.key}: "${pair.text}" is clipped with text-overflow: ellipsis`,
    );
  }
  for (const pair of reworded) {
    console.log(
      `  x ${pair.key}: the label reads "${pair.text}", the record says "${expected[pair.key]}". A label that fits because the words changed is not a label that was made to fit; if the new wording is intended, record it with --record and say why in the commit.`,
    );
  }
  failures += clipped.length + ellipsised.length + reworded.length + familyOff.length;
}
console.log(
  `tile labels: ${measuredPairs} icon+label pairs measured across ${PAGES.length} pages at ${WIDTHS.join(', ')}px`,
);
if (measuredPairs === 0) {
  console.log(
    'FAIL: the sweep measured no icon+label pair at all. A zero here is a broken sweep, not a clean app.',
  );
  failures += 1;
}
if (failures > 0) {
  console.log(
    '\nFAIL: an icon+label pair is clipped, ellipsised or reworded at one of the widths the app runs at. Let it wrap and give the tile the line, or change the layout; do not shrink the type, do not hide the truncation behind a tooltip, and do not shorten the sentence to fit the box.',
  );
  process.exit(1);
}
console.log(`frames: /tmp/tile-labels-{${WIDTHS.join(',')}}.png at ${HEIGHT}px tall, light theme`);
console.log('tile-label gate OK');

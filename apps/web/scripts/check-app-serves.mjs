#!/usr/bin/env node
/**
 * THE APP IS SERVED ONCE, FROM THIS TREE, AND THE PAGE IS ALIVE.
 *
 * Why this exists. On 28 Dec 2026 the product could not be served from this tree at all: a class-shaped
 * token inside a non-source file had been compiled into the stylesheet, `next dev` answered 500 on every
 * route, and every visual gate was green because the harness compiles the stylesheet itself and never
 * asked the product to serve anything. That was found by hand, after a frame had been reported.
 *
 * The gate is not a grep for the token that broke it. It asks the product to serve one page and then
 * proves the page is ALIVE, because a 200 is not proof of anything: the second half of the same day was
 * spent in a browser that received every chunk with status 200, logged no error, issued no request, and
 * never mounted - a page that answers and does nothing. So the check is two things:
 *
 *   1. the served document is 200 and its stylesheet comes back 200 and non-empty, with no build error
 *      in the HTML - that is the Tailwind class of defect;
 *   2. the page MOUNTS: a React root is attached to the rendered input, which only exists after
 *      hydration - that is the dead-bundle class of defect.
 *
 * It names which state it got, and those names are the point:
 *   never mounted   - the document was served, the bundle loaded, and nothing attached.
 *   mounted, errored- it attached and the console or the page reported an error.
 *   mounted         - green, and it prints the direction it rendered under.
 *
 * THE HOST IS `localhost` AND NOT `127.0.0.1`, DELIBERATELY. Next 16's dev server refuses a dev origin
 * it has not been told about: dialled at 127.0.0.1 it serves the bundle, never hydrates, and prints
 * "add it to allowedDevOrigins" in its own log. That is the exact dead-page signature above, produced by
 * the host the gate dialled rather than by the tree. Changing this URL to 127.0.0.1 turns the gate red
 * for a reason that has nothing to do with the product, which is the class of defect this whole file is
 * about. If the host ever has to change, change the allowlist in the product's own config first.
 *
 * Cost: measured 28 Dec 2026, 4s from spawn to /login 200 on a warm tree, plus about 4s of browser.
 */
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';

/**
 * Log in through the product's own form and prove an authenticated page mounts WITH DATA.
 *
 * The three states are the same three the login arm names, plus the one that only exists here:
 *   never mounted   - the form submitted and the shell never appeared.
 *   mounted, errored- the shell appeared and the console or the page reported an error.
 *   mounted, empty  - the shell appeared and no authenticated API call answered with data. This is
 *                     the failure mode this arm exists for: a page that draws its chrome and nothing
 *                     else reads as "still loading" to everyone who is not looking at the network.
 *   served with data- the shell rendered and at least one authenticated call answered.
 */
async function authenticatedArm({ ws, send, problems }) {
  const apiUrl = process.env.PHARMAOS_SERVE_API_URL;
  const keyPath = process.env.PHARMAOS_SERVE_LICENSE_KEY;
  const passphrase = process.env.PHARMAOS_SERVE_LICENSE_PASSPHRASE || '';
  const user = process.env.PHARMAOS_SERVE_USER || '';
  const password = process.env.PHARMAOS_SERVE_PASSWORD || '';
  const page = process.env.PHARMAOS_SERVE_AUTH_PAGE || '/cashier';

  // THE TRUST SET IS PART OF THE OUTPUT. A line that says a page mounted without saying which
  // licence it mounted under is a line nobody can audit later, and the shoot's fixture header sets
  // the same rule for the same reason.
  const status = await fetch(`${apiUrl}/api/v1/license/status`)
    .then((r) => r.json())
    .catch(() => null);
  const hwid = status?.data?.hwid || '';
  if (!hwid)
    return {
      state: 'never served',
      detail: `the API at ${apiUrl} answered no hwid, so no licence could be minted for it`,
    };
  let licenceId = status?.data?.licence_id || '';
  if (!licenceId) {
    const issued = spawnSync(
      process.env.PYTHON || 'python3',
      [
        '-m',
        'pharmaos_license_cli',
        '--key-file',
        keyPath,
        'issue',
        '--customer',
        'PharmaOS serve gate',
        '--hwid',
        hwid,
        '--preset',
        'annual',
        '--out',
        `/tmp/serve-gate-${hwid}.license`,
      ],
      {
        cwd: process.env.PHARMAOS_LICENSE_CLI || '.',
        env: { ...process.env, PHARMAOS_LICENSE_PASSPHRASE: passphrase, PYTHONPATH: 'src' },
        encoding: 'utf8',
        timeout: 120000,
      },
    );
    const said = `${issued.stdout || ''}${issued.stderr || ''}`;
    if (issued.status !== 0)
      return {
        state: 'licence not minted',
        detail: `the issuer exited ${issued.status}: ${said.trim().split('\n').slice(-3).join(' | ')}`,
      };
    const found = said.match(/LIC-\d{4}-\d{6}/);
    licenceId = found ? found[0] : '(the issuer printed no LIC- id)';
    const activated = await fetch(`${apiUrl}/api/v1/license/activate`, {
      method: 'POST',
      body: readFileSync(`/tmp/serve-gate-${hwid}.license`),
    })
      .then((r) => r.json())
      .catch((e) => ({ error: e.message }));
    if (!activated || activated.success !== true)
      return {
        state: 'licence not activated',
        detail: `activation answered ${JSON.stringify(activated).slice(0, 200)}`,
      };
  }

  const data = [];
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (
      m.method === 'Network.responseReceived' &&
      /\/api\/v1\//.test(m.params.response.url) &&
      m.params.response.status === 200
    )
      data.push(m.params.response.url);
  });
  await send('Network.enable');
  await send('Page.navigate', { url: `${BASE}/login` });
  await sleep(6000);
  await send('Runtime.evaluate', {
    expression: `(() => { const set=(el,v)=>{const d=Object.getOwnPropertyDescriptor(el.__proto__,'value');d.set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}));}; const u=document.querySelector('input[name="username"]'),p=document.querySelector('input[type="password"]'); if(u&&p){set(u,${JSON.stringify(user)});set(p,${JSON.stringify(password)});u.closest('form').requestSubmit();} return 1; })()`,
    returnByValue: true,
  });
  const started = Date.now();
  let shell = null;
  while (Date.now() - started < MOUNT_DEADLINE_MS) {
    const probe = await send('Runtime.evaluate', {
      expression: `(() => { const nav = document.querySelector('nav'); const main = document.querySelector('main'); return JSON.stringify({ nav: !!nav, main: !!main, text: (document.body.innerText || '').slice(0, 40) }); })()`,
      returnByValue: true,
    });
    const value = JSON.parse(probe.result?.value || '{}');
    if (value.nav && value.main) {
      shell = value;
      break;
    }
    await sleep(500);
  }
  if (!shell) {
    // THE PAGE'S OWN WORDS, NOT ONLY ITS ELEMENT NAMES. A row that says "no nav and no main" tells a
    // reader nothing about whether the login was refused or the shell is still drawing.
    const said = await send('Runtime.evaluate', {
      expression: `JSON.stringify({ url: location.href, text: (document.body.innerText || '').replace(/\\s+/g, ' ').slice(0, 160) })`,
      returnByValue: true,
    });
    return {
      state: 'never mounted',
      detail: `${MOUNT_DEADLINE_MS}ms after login the shell had no nav and no main region; the page said: ${said.result?.value || '(nothing readable)'}`,
    };
  }
  if (problems.length > 0) return { state: 'mounted, errored', detail: problems[0].slice(0, 300) };
  await send('Page.navigate', { url: `${BASE}${page}` });
  await sleep(8000);
  const after = await send('Runtime.evaluate', {
    expression: `JSON.stringify({ url: location.href, dir: getComputedStyle(document.documentElement).direction, text: (document.body.innerText || '').slice(0, 60) })`,
    returnByValue: true,
  });
  const seen = JSON.parse(after.result?.value || '{}');
  if (problems.length > 0) return { state: 'mounted, errored', detail: problems[0].slice(0, 300) };
  if (data.length === 0)
    return {
      state: 'mounted, empty',
      detail: `${page} rendered with no authenticated API call answering - the shell drew and nothing filled it`,
    };
  return {
    state: 'served with data',
    detail: `${page} rendered, direction ${seen.dir}, ${data.length} authenticated call(s) answered 200, licence ${licenceId} under the dev trust set (hwid ${hwid})`,
  };
}

const PORT = Number(process.env.PHARMAOS_SERVE_PORT || 3311);
// THE DEFAULT IS `localhost`, AND THE OVERRIDE EXISTS ONLY SO THE MOUNT ARM CAN BE PROVEN TO FAIL.
// A control that cannot fail is not a control: run once with PHARMAOS_SERVE_HOST=127.0.0.1 and the
// gate must report "never mounted", because that is the origin Next 16 refuses to hydrate. The stage
// never sets this variable; if it is set in a stage, the gate is being measured against something the
// product is not served at.
const HOST = process.env.PHARMAOS_SERVE_HOST || 'localhost';
const BASE = `http://${HOST}:${PORT}`;
const DEADLINE_MS = Number(process.env.PHARMAOS_SERVE_DEADLINE_MS || 120_000);
const MOUNT_DEADLINE_MS = 20_000;
const CHROME = process.env.PHARMAOS_CHROME || '/usr/bin/google-chrome';
const DEBUG_PORT = Number(process.env.PHARMAOS_SERVE_CDP_PORT || 9981);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const say = (s) => process.stdout.write(`${s}\n`);

function bail(state, detail) {
  say(`FAIL (${state}${detail ? `: ${detail}` : ''})`);
  process.exit(1);
}

// A PORT SOMEBODY ELSE IS ALREADY SERVING ON IS NOT THIS TREE'S ANSWER.
//
// Met on 28 Dec 2026: a run left its dev server behind, the next run's server could not bind, and the
// gate measured the stranger that was already answering - reporting "never mounted" about a page it had
// not built. So the port is probed first and a busy one is a named refusal, not a verdict.
try {
  const busy = await fetch(`http://${HOST}:${PORT}/login`, { redirect: 'manual' });
  if (busy.status < 500) {
    say(
      `FAIL (port ${PORT} is already answering - something else is serving there, so this run would measure that instead of the tree)`,
    );
    process.exit(1);
  }
} catch {
  // nothing answering: the port is ours
}

// DETACHED, SO THE WHOLE GROUP CAN BE STOPPED. `npx next dev` is a wrapper around a server process, and
// killing the wrapper left the server listening - met on 28 Dec 2026, when a green run left 3311 held and
// the next run refused it. A gate that leaks the thing it started makes the next run measure the last one.
const server = spawn('npx', ['next', 'dev', '-p', String(PORT)], {
  cwd: new URL('..', import.meta.url).pathname,
  stdio: ['ignore', 'pipe', 'pipe'],
  detached: true,
  // THE PROXY POINTS AT A REAL API ONLY WHEN THE AUTHENTICATED ARM WILL RUN. The login arm needs no
  // API at all, and pointing the proxy at a dead port is what proves that - but the authenticated arm
  // logs in through this same server, so with an API named the proxy has to reach it.
  env: {
    ...process.env,
    PHARMAOS_API_INTERNAL_URL: process.env.PHARMAOS_SERVE_API_URL || 'http://127.0.0.1:9',
  },
});
let serverLog = '';
server.stdout.on('data', (d) => {
  serverLog += d.toString();
});
server.stderr.on('data', (d) => {
  serverLog += d.toString();
});

const stop = () => {
  try {
    process.kill(-server.pid, 'SIGTERM');
  } catch {
    try {
      server.kill('SIGTERM');
    } catch {
      // a server that is already gone is the state this wants
    }
  }
};

// 1. THE DOCUMENT, AND ITS STYLESHEET.
let html = null;
const started = Date.now();
while (Date.now() - started < DEADLINE_MS) {
  try {
    const res = await fetch(`${BASE}/login`, { redirect: 'manual' });
    if (res.status === 200) {
      html = await res.text();
      break;
    }
  } catch {
    // not up yet: the loop's deadline is the answer, not this attempt
  }
  await sleep(500);
}
if (html === null) {
  stop();
  bail(
    'never served',
    `no 200 on ${BASE}/login within ${DEADLINE_MS}ms; next said: ${
      serverLog
        .split('\n')
        .filter((l) => /Error|error/.test(l))
        .slice(-3)
        .join(' | ') || 'nothing'
    }`,
  );
}
if (/Module build failed|Failed to compile|SyntaxError/i.test(html)) {
  stop();
  bail('served a build error', 'the HTML carries a compile error');
}
const cssHref = (html.match(/\/_next\/static\/[^"']+\.css/) || [])[0];
if (!cssHref) {
  stop();
  bail('served without a stylesheet', 'no /_next/static/*.css link in the document');
}
const css = await fetch(`${BASE}${cssHref}`);
const cssText = await css.text();
if (css.status !== 200 || cssText.length === 0) {
  stop();
  bail(
    'stylesheet did not serve',
    `${cssHref} answered ${css.status} with ${cssText.length} bytes`,
  );
}
const servedMs = Date.now() - started;

// 2. THE PAGE IS ALIVE. A React root on the input only exists once the bundle has mounted it.
if (!existsSync(CHROME)) {
  stop();
  bail('no browser', `${CHROME} is not installed, so mounting was not measured`);
}
const chrome = spawn(
  CHROME,
  [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--hide-scrollbars',
    `--remote-debugging-port=${DEBUG_PORT}`,
    '--window-size=1440,900',
    `--user-data-dir=/tmp/pharmaos-serve-gate`,
  ],
  { stdio: 'ignore' },
);

let ws;
let id = 0;
const pending = new Map();
const send = (method, params = {}) =>
  new Promise((resolve) => {
    const n = ++id;
    pending.set(n, resolve);
    ws.send(JSON.stringify({ id: n, method, params }));
  });
try {
  for (let i = 0; i < 80; i += 1) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json/list`)).json();
      const tab = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (tab) {
        ws = new WebSocket(tab.webSocketDebuggerUrl);
        break;
      }
    } catch {
      // the debugging endpoint is not listening yet
    }
    await sleep(250);
  }
  if (!ws) {
    stop();
    chrome.kill();
    bail('no browser', 'the debugging endpoint never answered');
  }
  await new Promise((r) => ws.addEventListener('open', r));
  const problems = [];
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      pending.get(m.id)(m.result);
      pending.delete(m.id);
    }
    if (m.method === 'Runtime.exceptionThrown') {
      const ex = m.params.exceptionDetails.exception;
      problems.push(
        (ex && (ex.description || ex.value)) || m.params.exceptionDetails.text || 'exception',
      );
    }
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      problems.push(
        'console: ' + (m.params.args || []).map((a) => a.value || a.description || '').join(' '),
      );
    }
  });
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1440,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await send('Page.navigate', { url: `${BASE}/login` });

  const mountedAt = Date.now();
  let mounted = null;
  while (Date.now() - mountedAt < MOUNT_DEADLINE_MS) {
    const probe = await send('Runtime.evaluate', {
      expression: `(() => {
        const input = document.querySelector('input[name="username"]');
        if (!input) return JSON.stringify({ field: false });
        const react = Object.keys(input).filter((k) => k.startsWith('__react'));
        return JSON.stringify({
          field: true,
          react: react.length,
          direction: getComputedStyle(document.documentElement).direction,
        });
      })()`,
      returnByValue: true,
    });
    const value = JSON.parse(probe.result?.value || '{}');
    if (value.react > 0) {
      mounted = value;
      break;
    }
    await sleep(500);
  }
  // THE BROWSER STAYS OPEN FOR THE AUTHENTICATED ARM BELOW. It used to be killed here, and an arm that
  // then asked the dead debugging socket to enable the network hung until node reported an unsettled
  // top-level await - a gate that stops without a verdict, which is the shape this file is about.
  if (!mounted) {
    chrome.kill();
    stop();
    bail(
      'never mounted',
      `${MOUNT_DEADLINE_MS}ms after load the input had no React root - the bundle loaded and did not attach`,
    );
  }
  if (problems.length > 0) {
    chrome.kill();
    stop();
    bail('mounted, errored', problems[0].slice(0, 300));
  }
  say(
    `OK (served /login in ${servedMs}ms, stylesheet ${cssHref.split('/').pop()} ${cssText.length} bytes, mounted with ${mounted.react} React root keys, direction ${mounted.direction}, dialled ${HOST})`,
  );

  // THE AUTHENTICATED ARM, AND WHY IT IS A SEPARATE LINE RATHER THAN A SEPARATE GATE.
  //
  // The login screen mounting proves the bundle attaches. It does not prove an authenticated page
  // mounts with data, and the failure this gate was built for - a page that answers, loads every
  // chunk, logs nothing and never issues a request - happened on an authenticated route. So the arm
  // below logs in through the product's own form and requires the shell to render AND at least one
  // authenticated API call to answer with data, because a shell that mounts and then draws an empty
  // page is the same dead page one layer further in.
  //
  // IT NEEDS THREE THINGS THAT ARE NOT ON EVERY MACHINE: a running API, a database it can log into,
  // and the vendor signing key's private half to mint a licence. The private half is NOT in CI and
  // should not be, so this arm runs where the pieces exist and reports NOT RUN - naming which piece is
  // missing - where they do not. Exit 78 is the repository's "nothing to measure here", which the
  // register counts as not-measured rather than green; a skip would count as neither.
  const apiUrl = process.env.PHARMAOS_SERVE_API_URL || '';
  const keyPath = process.env.PHARMAOS_SERVE_LICENSE_KEY || '';
  if (!apiUrl || !keyPath || !existsSync(keyPath)) {
    const missing = [
      !apiUrl ? 'no API named (PHARMAOS_SERVE_API_URL)' : null,
      !keyPath ? 'no signing key named (PHARMAOS_SERVE_LICENSE_KEY)' : null,
      keyPath && !existsSync(keyPath)
        ? `the signing key at ${keyPath} is not on this machine`
        : null,
    ].filter(Boolean);
    chrome.kill();
    stop();
    say(
      `NOT RUN (the authenticated arm needs ${missing.join(' and ')}, so no logged-in page can be served here; the login arm above still measured, and it measures less than the whole class)`,
    );
    process.exit(78);
  }

  const auth = await authenticatedArm({ ws, send, problems });
  chrome.kill();
  stop();
  if (auth.state !== 'served with data') {
    bail(auth.state, auth.detail);
  }
  say(`OK (authenticated arm: ${auth.detail})`);
  process.exit(0);
} catch (error) {
  chrome.kill();
  stop();
  bail('measurement failed', error && error.message ? error.message : String(error));
}

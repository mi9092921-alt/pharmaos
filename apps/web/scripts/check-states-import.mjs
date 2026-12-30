/**
 * EVERY STATE MODULE MUST IMPORT IN NODE, because Node is what imports them when the harness renders.
 *
 * Twice on 22 December a `window.say(...)` sat in module data under harness/states - once in
 * _shared.mjs, once in roles.mjs and cashier.mjs - and each time the harness render died with
 * "ReferenceError: window is not defined". The first one took the whole JS job down at step 13 and was
 * only found because that step had just been added; before it, nothing imported these modules before
 * the gates that read the same files, so a module-level error could sit there for a day.
 *
 * A module that cannot be imported is not a state, and this says so in four lines.
 */
import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const DIR = new URL('../harness/states/', import.meta.url).pathname;
const files = readdirSync(DIR).filter((f) => f.endsWith('.mjs'));
if (files.length === 0) {
  console.error(
    `NOT MEASURED  states-import: no module under ${DIR} - a walk that finds nothing is a scan that did not reach the code`,
  );
  process.exit(78);
}

const broken = [];
for (const file of files) {
  try {
    await import(pathToFileURL(join(DIR, file)).href);
  } catch (error) {
    broken.push({ file, why: String(error && error.message ? error.message : error) });
  }
}

for (const b of broken) console.error(`  ${b.file}: ${b.why.split('\n')[0]}`);
if (broken.length) {
  console.error(
    `FAIL  ${broken.length} of ${files.length} state module(s) cannot be imported in Node. The harness ` +
      'render imports them, so a module-level error here is a render that dies and a JS job that goes ' +
      'red five steps later than the cause.',
  );
  process.exit(1);
}
console.log(`states-import: ${files.length} state module(s) imported in Node, 0 failed`);

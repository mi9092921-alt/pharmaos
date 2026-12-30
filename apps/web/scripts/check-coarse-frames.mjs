#!/usr/bin/env node
/**
 * A FRAME THAT CLAIMS A COARSE POINTER MUST CARRY THE EVIDENCE.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: a scorer pixel-diffed two frames that a lane believed
 * were different runs - a "coarse" one and a mouse one - and found ZERO changed pixels. The flag is not
 * decorative: `HARNESS_COARSE_POINTER=1` launches Chrome with Blink's own pointer settings and refuses
 * when the tab reports `coarse !== true`. What happened is one level up from `ddi` and `plant`: not a value
 * that stops between the environment and the render, but a RUN that never carried the value, producing an
 * artefact that claims it did. A run that forgot the variable leaves no trace that it did, and the frame
 * comes out clean-looking with a confident label.
 *
 * So the pack must record what it was. `pointerRule` is written by the pack writer on every capture, and
 * this refuses:
 *   absent     a pack frame with no `pointerRule` is a frame that does not say what pointer produced it
 *   mislabelled a pack directory named `coarse` whose frames record `fine` is the defect above
 *   unlabelled  a frame that records `coarse` inside a pack not named for it - the reverse, and the way a
 *               touch measurement ends up filed as a mouse one
 *
 * FOUR OUTCOMES, AND THE FOURTH IS THE ONE THAT KEEPS THE ROW ALIVE: NOT APPLICABLE (no pack directory, or
 * none carrying a `*.pack.json` - this machine is not where the gate runs, exit 69), NOT RUN (a pack
 * directory exists and nothing in it could be read - a finding, exit 1), FAIL, PASS. A row that exits 1 for
 * "nothing to read" is a row that gets deleted or made to exit 0 by whoever next needs a green at 2am, and
 * both are worse than the row not being there; 69 lets the runner say "did not apply here, and why" without
 * either pretending to a verdict or pretending to a red.
 * Usage: node scripts/check-coarse-frames.mjs <packdir> [<packdir> ...]
 */
import { readdirSync, readFileSync, existsSync, statSync } from 'node:fs';
import { missingArms } from '../harness/pack-arms.mjs';
import { join, resolve, relative } from 'node:path';

let dirs = process.argv.slice(2).filter((a) => !a.startsWith('-'));
if (dirs.length === 0) {
  // No argument: every pack directory under /downloads/runs. A machine with no packs is NOT RUN, which is
  // the truth about that machine - a gate that passed with nothing to read would be the defect it exists for.
  const RUNS = '/downloads/runs';
  dirs = existsSync(RUNS)
    ? readdirSync(RUNS)
        .map((n) => join(RUNS, n))
        .filter((d) => {
          try {
            return (
              statSync(d).isDirectory() && readdirSync(d).some((f) => f.endsWith('.pack.json'))
            );
          } catch {
            return false;
          }
        })
    : [];
  if (dirs.length === 0) {
    // 69 IS NOT A FAILURE AND NOT A PASS. This machine holds no pack, so the gate has no subject here;
    // the condition travels in the sentence so nobody has to know it from memory.
    console.log(
      `NOT APPLICABLE  no pack directory with *.pack.json under ${RUNS} - this machine is not where it runs; call it where packs exist`,
    );
    process.exit(69);
  }
}

let frames = 0;
const failures = [];
for (const dir of dirs) {
  const abs = resolve(dir);
  if (!existsSync(abs) || !statSync(abs).isDirectory()) {
    failures.push(`not a directory: ${dir}`);
    continue;
  }
  const packs = readdirSync(abs)
    .filter((n) => n.endsWith('.pack.json'))
    .sort();
  if (packs.length === 0) {
    failures.push(`${dir}: no *.pack.json - a pack that recorded nothing cannot be certified`);
    continue;
  }
  const dirSaysCoarse = /coarse/i.test(dir);
  const counts = { coarse: 0, fine: 0 };
  for (const name of packs) {
    frames++;
    let pack;
    try {
      pack = JSON.parse(readFileSync(join(abs, name), 'utf8'));
    } catch (e) {
      failures.push(
        `${relative(abs, join(abs, name))}: does not parse - ${String(e && e.message).split('\n')[0]}`,
      );
      continue;
    }
    const rule = pack.pointerRule;
    if (rule !== 'coarse' && rule !== 'fine') {
      failures.push(
        `${name}: pointerRule is ${JSON.stringify(rule)} - a frame must record which pointer produced it`,
      );
      continue;
    }
    counts[rule]++;
    if (dirSaysCoarse && rule !== 'coarse') {
      failures.push(
        `${name}: pack is named coarse and the frame records pointerRule "${rule}" - a mouse frame wearing a coarse name`,
      );
    }
    if (!dirSaysCoarse && rule === 'coarse') {
      failures.push(
        `${name}: frame records pointerRule "coarse" inside a pack not named for it - a touch measurement filed as a mouse one`,
      );
    }
  }
  // THE ARMS A PACK COVERS, FROM ITS OWN FRAME NAMES. 1024 is required: 55 run directories held 88 desktop frames
  // and 0 at 768/1024 on 2026-12-20, and the first look at 1024 found a real defect. A pack missing a required
  // arm is not a pack of the screen - it is a pack of the part somebody happened to look at, and it looks complete.
  // 768 portrait (arm `tablet`) is required since 2026-12-20: it is the counter tablet, and it is the only
  // required arm that is both finger-width and portrait. 320 stays optional, per harness/pack-arms.mjs.
  const arms = [
    ...new Set(
      packs.map((n) => (n.match(/-([a-z]+)-(?:light|dark)\.pack\.json$/) ?? [])[1]).filter(Boolean),
    ),
  ];
  const missing = missingArms(arms);
  if (missing.length) {
    failures.push(
      `${dir}: covers ${arms.join(', ') || 'no recognisable arm'} and omits required arm(s) ${missing.join(', ')} - ` +
        `a pack that never shot ${missing.join('/')} cannot show a defect that only exists there`,
    );
  }
  console.log(
    `  ${dir}: ${packs.length} frame(s), ${counts.coarse} coarse, ${counts.fine} fine, arms ${arms.join('/') || 'none'}`,
  );
}

if (frames === 0) {
  console.log(
    `NOT RUN  ${failures.length} directory problem(s), no frame read - a pack directory exists and nothing in it could be read, which is a finding and not an absent precondition`,
  );
  for (const f of failures) console.log(`  FAIL  ${f}`);
  process.exit(1);
}
if (failures.length) {
  for (const f of failures) console.log(`  FAIL  ${f}`);
  console.log(
    `FAIL  ${failures.length} finding(s) across ${frames} frame(s): a frame that does not record its pointer, records one its pack name contradicts, or a pack that never shot a required arm`,
  );
  process.exit(1);
}
console.log(
  `PASS  ${frames} frame(s) across ${dirs.length} pack(s), every one recording the pointer that produced it and agreeing with its pack's name`,
);
process.exit(0);

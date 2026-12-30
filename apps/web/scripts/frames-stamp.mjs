#!/usr/bin/env node
/**
 * Stamp a finished pack's frames with their own provenance, then refuse the set if two frames that should
 * differ are the same picture.
 *
 * The pack is the record: it already names the commit, the build, the route and the font for the set, and
 * each frame's state, theme and viewport. This writes those into the PNGs so a frame separated from its
 * pack is still attributable, and then runs the IDAT check over the stamped files.
 *
 * Usage: node scripts/frames-stamp.mjs <pack.json> [--in-place]
 */
import { readFileSync, writeFileSync } from 'node:fs';

import {
  assertDistinctPictures,
  idatHash,
  pngSize,
  readProvenance,
  withProvenance,
} from './frame-provenance.mjs';

const packPath = process.argv[2];
const inPlace = process.argv.includes('--in-place');
if (!packPath) {
  console.error('usage: frames-stamp.mjs <pack.json> [--in-place]');
  process.exit(2);
}

const pack = JSON.parse(readFileSync(packPath, 'utf8'));
// THE FONT COMES FROM THE TREE, NOT FROM THE PACK. A pack that names no font is the case that made a
// manifest unable to say what painted it, so the declared stack is read from globals.css and written into
// every chunk. If it cannot be read, the set is refused rather than stamped with an empty field.
const declaredStack = (() => {
  const css = readFileSync(new URL('../src/app/globals.css', import.meta.url), 'utf8');
  const m = css.match(/--font-arabic:\s*([^;]+);/);
  return m ? m[1].trim() : '';
})();
const font = pack.font?.family ?? pack.fontFamily ?? declaredStack;
if (!font) {
  console.error(
    'REFUSED: no font in the pack and none readable from globals.css; a frame that cannot say what painted it is not attributable.',
  );
  process.exit(1);
}

// THE ROUTE IS REQUIRED. A frame whose route is not recorded is the case that let a batch of login screens
// pass as captures; the rig must say where it was, and a pack that cannot is refused rather than stamped
// with an absent field.
const missingRoute = pack.frames.filter((f) => !f.path);
if (missingRoute.length > 0) {
  console.error(
    `REFUSED: ${missingRoute.length} frame(s) carry no route: ${missingRoute.map((f) => f.file.split('/').pop()).join(', ')}. A frame that does not say where it was taken cannot be attributed.`,
  );
  process.exit(1);
}

// THE API THE FRAMES CAME FROM. Cause 2 of the grace round: a restart dropped DATABASE_URL, the process
// came up on another database, every screen answered with plausible data, and the frames looked like
// settings frames. The database is read from the API's own health probe at capture time and recorded in the
// pack; a pack that cannot say which database it was shot against is not evidence.
const api = pack.api ?? {};
if (!api.database) {
  console.error(
    'REFUSED: the pack names no API database. A frame whose database is unknown cannot be told from one taken against another database that answered with plausible data.',
  );
  process.exit(1);
}
if (api.status && api.status !== 'ok') {
  console.error(
    `REFUSED: the API reported status "${api.status}" at capture. Frames from an API that is not healthy are not a record of the product.`,
  );
  process.exit(1);
}
if (api.chainDatabase && api.database && api.chainDatabase !== api.database) {
  console.error(
    `REFUSED: the licence chain is written to "${api.chainDatabase}" while the device data lives in "${api.database}". A device whose chain and data are in different databases can flag itself tampered on the next boot; frames from that setup are not a record of one device.`,
  );
  process.exit(1);
}
if (pack.declaredDatabase && pack.declaredDatabase !== api.database) {
  console.error(
    `REFUSED: the run declared database "${pack.declaredDatabase}" but the API reports "${api.database}". The environment changed what was being measured.`,
  );
  process.exit(1);
}

const frames = pack.frames.map((frame) => {
  const png = readFileSync(frame.file);
  // THE FILE MUST BE THE WIDTH THE PACK CLAIMS. A capture that went through a downscaling metrics override,
  // or that was clipped to a collapsed container, is a smaller picture labelled with a viewport it never had;
  // the height may legitimately be the whole page, so only the width is a refusal.
  const size = pngSize(png);
  if (frame.width && size.width !== frame.width) {
    console.error(
      `REFUSED: ${frame.file.split('/').pop()} is ${size.width}x${size.height} but the pack says ${frame.width} wide. A frame that is not the width it claims is a scaled or clipped capture.`,
    );
    process.exit(1);
  }
  const stamped = withProvenance(png, {
    // THE IDENTITY IS THE COMMIT. BUILD_ID is not deterministic - the same tree built twice gives two
    // ids - so it is a note about one build on one machine, not something a reader can check. Presenting
    // it as identity is the same class as a whole-file sha once frames carry chunks: a value that looks
    // like provenance and is not.
    // The code the frame is OF, versus the tree the rig stood on: both, named apart.
    Identity: pack.buildCommit ?? pack.commit,
    HeadAtCapture: pack.commit,
    BuildNote: pack.buildId ?? pack.build,
    Route: frame.path,
    // Older packs carry no state name; the file's own stem is a truthful fallback and never empty.
    State:
      frame.name ??
      frame.file
        .split('/')
        .pop()
        .replace(/\.png$/, ''),
    Theme: frame.theme,
    Viewport: `${frame.width}x${frame.height}`,
    Image: `${size.width}x${size.height}`,
    Font: font,
    Database: api.database,
    ChainDatabase: api.chainDatabase,
    CapturedAt: pack.capturedAt ?? '',
  });
  const out = inPlace ? frame.file : frame.file.replace(/\.png$/, '.stamped.png');
  writeFileSync(out, stamped);
  const back = readProvenance(readFileSync(out));
  return {
    file: out,
    state:
      frame.name ??
      frame.file
        .split('/')
        .pop()
        .replace(/\.png$/, ''),
    theme: frame.theme,
    viewport: `${frame.width}x${frame.height}`,
    image: `${size.width}x${size.height}`,
    idat: idatHash(png).slice(0, 16),
    identity: back.Identity,
    buildNote: back.BuildNote,
  };
});

let distinct;
try {
  distinct = assertDistinctPictures(frames);
} catch (error) {
  console.error(`REFUSED: ${error.message}`);
  process.exit(1);
}

console.log(`${frames.length} frame(s) stamped from ${packPath}`);
for (const f of frames)
  console.log(
    `  ${f.file.split('/').pop()}  ${f.state} · ${f.theme} · ${f.viewport}  image ${f.image}  idat ${f.idat}  identity ${f.identity}  build-note ${f.buildNote}`,
  );
console.log(`distinct pictures: ${distinct}`);

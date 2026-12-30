#!/usr/bin/env node
/**
 * A frame carries its own provenance, and a duplicate check reads the PICTURE, not the file.
 *
 * Two rules, and the second is the trap:
 *
 * 1. Every frame written by a rig carries tEXt chunks naming the commit, the build, the route, the state,
 *    the theme, the viewport and the font stack. A frame separated from its pack is still attributable.
 *
 * 2. THE DUPLICATE CHECK HASHES THE CONCATENATED IDAT PAYLOAD, NEVER THE FILE. Writing a different State
 *    chunk into a copied PNG changes its bytes, so a whole-file sha256 can only ever catch a file copied
 *    without its chunks - and the moment the rig starts embedding provenance, the provenance itself
 *    defeats the check. The catalogue lane planted exactly that failure and watched a whole-file check
 *    pass a set it should have refused.
 *
 * A check that reads the file instead of the picture cannot catch a picture that was copied.
 */
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

const CRC_TABLE = (() => {
  const table = new Int32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c;
  }
  return table;
})();

function crc32(buf) {
  let c = -1;
  for (let i = 0; i < buf.length; i += 1) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ -1) >>> 0;
}

function chunks(png) {
  if (!png.subarray(0, 8).equals(SIGNATURE)) throw new Error('not a PNG');
  const out = [];
  let at = 8;
  while (at < png.length) {
    const length = png.readUInt32BE(at);
    const type = png.subarray(at + 4, at + 8).toString('ascii');
    const data = png.subarray(at + 8, at + 8 + length);
    out.push({ type, data, start: at, end: at + 12 + length });
    at += 12 + length;
  }
  return out;
}

/**
 * The file's own pixel size, read from the IHDR. A pack says which viewport it meant; the file says what it
 * actually is, and those two can disagree - a capture taken through a downscaling metrics override, or one
 * clipped to a collapsed container, is a smaller picture claiming a bigger viewport.
 */
export function pngSize(png) {
  const ihdr = chunks(png).find((c) => c.type === 'IHDR');
  if (!ihdr || ihdr.data.length < 8) throw new Error('no IHDR: this is not a PNG');
  return { width: ihdr.data.readUInt32BE(0), height: ihdr.data.readUInt32BE(4) };
}

/** The picture and nothing else: the concatenated IDAT payload, hashed. */
export function idatHash(png) {
  const idat = chunks(png)
    .filter((c) => c.type === 'IDAT')
    .map((c) => c.data);
  if (idat.length === 0) throw new Error('no IDAT: this is not an encoded image');
  return createHash('sha256').update(Buffer.concat(idat)).digest('hex');
}

/** Provenance as tEXt chunks, inserted before IEND so the image data is untouched. */
export function withProvenance(png, fields) {
  const iend = chunks(png).find((c) => c.type === 'IEND');
  if (!iend) throw new Error('no IEND');
  const pieces = [];
  for (const [key, value] of Object.entries(fields)) {
    if (value === undefined || value === null) continue;
    const body = Buffer.concat([
      Buffer.from(String(key), 'latin1'),
      Buffer.from([0]),
      Buffer.from(String(value), 'latin1'),
    ]);
    const typed = Buffer.concat([Buffer.from('tEXt', 'ascii'), body]);
    const length = Buffer.alloc(4);
    length.writeUInt32BE(body.length, 0);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(typed), 0);
    pieces.push(length, typed, crc);
  }
  return Buffer.concat([png.subarray(0, iend.start), ...pieces, png.subarray(iend.start)]);
}

export function readProvenance(png) {
  const out = {};
  for (const c of chunks(png)) {
    if (c.type !== 'tEXt') continue;
    const zero = c.data.indexOf(0);
    out[c.data.subarray(0, zero).toString('latin1')] = c.data.subarray(zero + 1).toString('latin1');
  }
  return out;
}

/**
 * Refuse a set in which two frames that should differ are the same picture.
 *
 * "Should differ" is the frame's own badge: State + Theme + Viewport. Two frames with the same badge are
 * allowed to be identical - a re-shoot of one state is not a defect - and two with different badges sharing
 * one IDAT hash are the failure this exists for.
 */
export function assertDistinctPictures(frames) {
  const byHash = new Map();
  for (const frame of frames) {
    const hash = idatHash(readFileSync(frame.file));
    const badge = `${frame.state} · ${frame.theme} · ${frame.viewport}`;
    if (!byHash.has(hash)) byHash.set(hash, []);
    byHash.get(hash).push({ ...frame, badge });
  }
  const collisions = [...byHash.entries()].filter(
    ([, list]) => new Set(list.map((f) => f.badge)).size > 1,
  );
  if (collisions.length > 0) {
    const detail = collisions
      .map(
        ([hash, list]) =>
          `${hash.slice(0, 12)}: ${list.map((f) => `${f.file.split('/').pop()} [${f.badge}]`).join(' vs ')}`,
      )
      .join('\n  ');
    throw new Error(`duplicate pictures in the set (same IDAT, different badges):\n  ${detail}`);
  }
  return byHash.size;
}

if (process.argv[1] && process.argv[1].endsWith('frame-provenance.mjs')) {
  const [, , file, out] = process.argv;
  if (file && out) {
    const png = readFileSync(file);
    writeFileSync(out, withProvenance(png, { CapturedAt: new Date().toISOString() }));
    console.log('idat', idatHash(png).slice(0, 16), '->', out);
  } else {
    console.log('usage: frame-provenance.mjs <in.png> <out.png>   (or import the functions)');
  }
}

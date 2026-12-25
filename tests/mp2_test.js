const assert = require('assert');
const fs = require('fs');
require('../tools/stapi/web/mp2.js');

const data = fs.readFileSync(process.argv[2]);
const decode = (chunks) => {
  const decoder = new globalThis.VBoxMP2();
  const frames = [];
  let at = 0;
  for (const size of chunks) {
    frames.push(...decoder.push(data.subarray(at, at + size)));
    at += size;
  }
  assert.equal(at, data.length);
  return frames;
};
const whole = decode([data.length]);
assert(whole.length > 1);
const chunks = [];
for (let remaining = data.length, size = 1; remaining;) {
  const n = Math.min(remaining, size);
  chunks.push(n);
  remaining -= n;
  size = (size * 17 + 3) % 241 + 1;
}
const split = decode(chunks);
assert.equal(split.length, whole.length);
const pcm = Buffer.alloc(whole.length * 1152 * 8);
let offset = 0;
for (let f = 0; f < whole.length; f++) {
  assert.equal(whole[f].sampleRate, 48000);
  assert.equal(whole[f].channels.length, 2);
  for (let ch = 0; ch < 2; ch++) {
    assert.equal(whole[f].channels[ch].length, 1152);
    assert.deepStrictEqual(split[f].channels[ch], whole[f].channels[ch]);
  }
  for (let i = 0; i < 1152; i++) for (let ch = 0; ch < 2; ch++) {
    assert(Number.isFinite(whole[f].channels[ch][i]));
    pcm.writeFloatLE(whole[f].channels[ch][i], offset);
    offset += 4;
  }
}
fs.writeFileSync(process.argv[3], pcm);

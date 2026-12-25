'use strict';
const assert = require('assert');
const path = require('path');
require(path.join(__dirname, '../tools/stapi/web/ts-demux.js'));
function pes(pts, bytes, stream = 0xe0) {
  const p = pts === null ? [] : [0x21 | ((Math.floor(pts / 1073741824) & 7) << 1),
    Math.floor(pts / 4194304) & 255, ((Math.floor(pts / 32768) & 127) << 1) | 1,
    Math.floor(pts / 128) & 255, ((pts & 127) << 1) | 1];
  return Uint8Array.from([0,0,1,stream,0,0,0x80,pts === null ? 0 : 0x80,p.length,...p,...bytes]);
}
function packet(pid, cc, body, start = true) {
  assert(body.length <= 182);
  const out = new Uint8Array(188); out.fill(255);
  out.set([0x47,(start ? 0x40 : 0) | (pid >> 8),pid & 255,0x30 | cc,183-body.length,0]);
  out.set(body,188-body.length); return out;
}
function fixture() {
  const video = [], audio = [];
  const demux = new VBoxTSDemux(100,101,(d,t)=>video.push([Array.from(d),t]),(d,t)=>audio.push([Array.from(d),t]));
  return {demux,video,audio};
}
function push(d, ...packets) {
  const input = Buffer.concat(packets);
  for (let i=0;i<input.length;i+=37) d.push(input.subarray(i,i+37));
}
const aud = [0,0,1,9,0xf0], a = [...aud,0,0,1,0x65,1], b = [...aud,0,0,1,0x41,2];
{
  const {demux,video,audio} = fixture();
  // AUD and picture payload both span PES boundaries without PTS.
  push(demux,packet(100,0,pes(90000,a.slice(0,8))),packet(100,1,pes(null,[...a.slice(8),0,0])),
    packet(100,2,pes(null,[1,...b.slice(3)])),packet(100,3,pes(99000,a)));
  assert.deepStrictEqual(video,[[a,1000000],[b,1050000]]);
  push(demux,packet(101,0,pes(90000,[1,2],0xc0)),packet(101,1,pes(null,[3],0xc0)),packet(101,2,pes(99000,[4],0xc0)));
  assert.deepStrictEqual(audio,[[[1,2,3],1000000]]);
}
{
  const {demux,video} = fixture();
  // Out-of-order PTS gives no trustworthy interpolation for a second AU.
  push(demux,packet(100,0,pes(180000,[...a,...b])),packet(100,1,pes(90000,a)));
  assert.deepStrictEqual(video,[[a,2000000]]);
}
{
  const {demux,video} = fixture();
  push(demux,packet(100,0,pes(90000,a)),packet(100,2,pes(null,b)),packet(100,3,pes(99000,a)),packet(100,4,pes(108000,b)));
  assert.deepStrictEqual(video,[[a,1100000]]);
}
{
  const {demux,video} = fixture();
  const malformed = pes(99000,b); malformed[9] &= 0xfe;
  push(demux,packet(100,0,pes(90000,a)),packet(100,1,malformed),packet(100,2,pes(108000,b)),packet(100,3,pes(117000,a)));
  assert.deepStrictEqual(video,[[b,1200000]]);
}
{
  const {demux,video} = fixture();
  const p = pes(90000,a);
  push(demux,packet(100,0,p.slice(0,7)),packet(100,1,p.slice(7),false),packet(100,2,pes(99000,b)));
  assert.deepStrictEqual(video,[[a,1000000]]);
}

{
  const {demux,audio} = fixture();
  // Emit a complete length-delimited audio PES immediately, even when its
  // header and payload span TS packets; a PTS-less continuation stays marked.
  const first = pes(90000,[1,2,3],0xc0); first[5] = first.length - 6;
  push(demux,packet(101,0,first.slice(0,7)),packet(101,1,first.slice(7,15),false));
  assert.deepStrictEqual(audio, []);
  push(demux,packet(101,2,first.slice(15),false));
  assert.deepStrictEqual(audio, [[[1,2,3],1000000]]);
  const continuation = pes(null,[4,5],0xc0); continuation[5] = continuation.length - 6;
  push(demux,packet(101,3,continuation));
  assert.deepStrictEqual(audio, [[[1,2,3],1000000],[[4,5],null]]);
  push(demux,packet(101,4,pes(99000,[6],0xc0)));
  assert.equal(audio.length,2);
}

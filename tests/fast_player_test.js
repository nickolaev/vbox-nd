const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = process.argv[2];
let now = 100, readerCancelled = false, decoder;
class AudioContext {
  constructor(){this.currentTime=1; this.destination={}; this.starts=[];}
  resume(){this.resumed=true; return Promise.resolve();}
  close(){this.closed=true; return Promise.resolve();}
  createBuffer(n,len,rate){this.lastBufferLength=len; return {copyToChannel(){}, duration:len/rate};}
  createBufferSource(){const context=this; return {connect(){},start(t){this.at=t; context.starts.push({at:t, duration:this.buffer.duration});},stop(){}};}
}
class VideoDecoder {
  constructor(callbacks){this.callbacks=callbacks;this.state='unconfigured';this.decodeQueueSize=0;decoder=this;}
  configure(config){this.config=config;this.state='configured';}
  decode(chunk){this.chunk=chunk;}
  close(){this.state='closed';}
}
class VBoxMP2 {push(){return [{sampleRate:48000,channels:[new Float32Array(1152),new Float32Array(1152)]}];}}
class EncodedVideoChunk {constructor(o){Object.assign(this,o);}}
let fetchResolve;
const sandbox={window:{AudioContext}, AudioContext, VideoDecoder, EncodedVideoChunk, VBoxMP2,
  AbortController, Uint8Array, Float32Array, performance:{now:()=>now}, setTimeout, clearTimeout,
  fetch:()=>new Promise(resolve=>{fetchResolve=resolve;}), console};
vm.createContext(sandbox);
for (const name of ['ts-demux.js','fast-player.js']) vm.runInContext(fs.readFileSync(path.join(web,name),'utf8'),sandbox);
const c={streams:[{type:27,pid:100},{type:3,pid:101}]};
assert(sandbox.VBoxFastPlayer.supported(c));
assert(!sandbox.VBoxFastPlayer.supported({streams:[{type:27,pid:100},{type:15,pid:101},{type:3,pid:102}]}));
let draws=0, clears=0, errors=0;
const canvas={width:0,height:0,getContext(){return {drawImage(){draws++;},clearRect(){clears++;}};}};
const timing={tap:0,firstData:null,firstFrame:null,firstSound:null};
const player = new sandbox.VBoxFastPlayer(c, canvas, timing, ()=>errors++);
assert(player.audio.resumed); player.startupReady = true;
player.start('/stream/1/2');
fetchResolve({ok:true,body:{getReader(){return {read:()=>new Promise(()=>{}),cancel(){readerCancelled=true;return Promise.resolve();}};}}});
const key = Uint8Array.from([0,0,1,0x67,0x42,0xc0,0x1e,0,0,1,0x68,0,0,1,0x65,1]);
player.video(key, 1000000);
assert.equal(decoder.config.codec,'avc1.42c01e');
assert.equal(decoder.chunk.type,'key');
assert.equal(decoder.chunk.timestamp,1000000);
player.sound(Uint8Array.from([1]),1000000);
assert.equal(timing.firstSound, null);
player.audio.currentTime=1.15;
let closed=false;
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){closed=true;}});
assert(timing.firstSound >= now);
player.audio.currentTime=1.25; player.present();
assert.equal(draws,1); assert.equal(timing.firstFrame,now); assert(closed);
new Promise(resolve=>setImmediate(resolve)).then(()=>{player.destroy();assert.equal(player.decoder.state,'closed');assert(clears >= 1);assert(readerCancelled);assert.equal(errors,0);}).catch(e=>{console.error(e);process.exitCode=1;});
// Split transport packets across arbitrary reads; ignore unrelated PIDs and
// preserve presentation timestamps even when they arrive out of order.
function pes(pts, payload) {
  const p = [0x21 | ((Math.floor(pts / 1073741824) & 7) << 1),
    Math.floor(pts / 4194304) & 255, ((Math.floor(pts / 32768) & 127) << 1) | 1,
    Math.floor(pts / 128) & 255, ((pts & 127) << 1) | 1];
  return Uint8Array.from([0,0,1,0xe0,0,0,0x80,0x80,5,...p,...payload]);
}
function packet(pid, cc, body) {
  const out = new Uint8Array(188); out.fill(255);
  out.set([0x47,0x40 | (pid >> 8),pid & 255,0x30 | cc,183-body.length,0],0);
  out.set(body,188-body.length); return out;
}
const received=[];
const demux = new sandbox.VBoxTSDemux(100,101,(data,pts)=>received.push([Array.from(data),pts]),()=>assert.fail('unexpected audio'));
const transport = Buffer.concat([packet(999,0,pes(1,[99])),packet(100,0,pes(180000,[1,2])),packet(100,1,pes(90000,[3])),packet(100,2,pes(270000,[4]))]);
for(let i=0;i<transport.length;i+=37) demux.push(transport.subarray(i,i+37));
assert.deepEqual(received, [[[1,2],2000000],[[3],1000000]]);
// Audio can precede the keyframe and must survive the hardware retry. Trim
// the overlapping MP2 frame to the first picture instead of playing stale audio.
const sync = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('sync failed'));
sync.startupReady = true;
sync.sound(Uint8Array.from([1]), 900000);
sync.sound(Uint8Array.from([1]), 990000);
sync.video(key, 1000000);
decoder.callbacks.error(new Error('hardware decoding error'));
sync.startupReady = true;
assert.equal(sync.startAudio.length, 2);
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
assert.equal(sync.audio.lastBufferLength, 672);
assert.equal(sync.timing.firstFrame, null);
sync.audio.currentTime = 1.016; sync.present();
assert.equal(sync.startAudio.length, 0);
assert(Math.abs(sync.time(1000000) - 1.016) < 0.000001);
sync.destroy();
assert.equal(sync.startAudio.length, 0);
// When matching audio starts later, drop early pictures until they meet.
const late = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('late audio failed'));
late.startupReady = true; late.video(key, 1000000); late.sound(Uint8Array.from([1]), 1100000);
let discarded = false;
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){discarded=true;}});
assert(discarded); assert.equal(late.anchor, null);
decoder.callbacks.output({timestamp:1080000,displayWidth:640,displayHeight:360,close(){}});
assert(late.anchor); assert(late.timing.firstSound != null); late.destroy();
// A timestamp-less PES continuation advances from the last decoded MP2 frame.
const continuation = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('continuation failed'));
continuation.startupReady = true; continuation.video(key, 1000000);
continuation.sound(Uint8Array.from([1]), 1000000);
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
const beforeContinuation = continuation.nextAudio;
continuation.sound(Uint8Array.from([1]), null);
assert(Math.abs(continuation.nextAudio - beforeContinuation - 0.024) < 0.000001);
assert.equal(continuation.audioPts, 1048000);
continuation.destroy();
// A frame split across PES boundaries keeps its old PTS; the next PES PTS
// applies to the next frame even if the split frame needs another push.
const split = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('split failed'));
let splitCall = 0;
const pcm = () => ({sampleRate:48000,channels:[new Float32Array(1152),new Float32Array(1152)]});
split.mp2 = {pending:new Uint8Array(0), push() {
  splitCall++;
  if (splitCall === 1) { this.pending=Uint8Array.from([255,253]); return [pcm()]; }
  if (splitCall === 2) return [];
  this.pending=new Uint8Array(0); return [pcm(),pcm()];
}};
split.sound(Uint8Array.from([1]),1000000);
split.sound(Uint8Array.from([1]),1048000);
split.sound(Uint8Array.from([1]),null);
assert.deepEqual(Array.from(split.startAudio, item => item.pts), [1000000,1024000,1048000]);
split.destroy();
const repeated = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('repeat failed'));
repeated.sound(Uint8Array.from([1]),1000000); repeated.sound(Uint8Array.from([1]),1000000);
assert.deepEqual(Array.from(repeated.startAudio, item => item.pts), [1000000,1024000]); repeated.destroy();
// A service that successfully used software decoding starts there next time.
const known = {...c, frequency_khz:482000, service_id:2906};
const first = new sandbox.VBoxFastPlayer(known, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('preference failed'));
first.startupReady = true; first.sound(Uint8Array.from([1]), 1000000); first.video(key, 1000000);
decoder.callbacks.error(new Error('hardware decoding error'));
first.startupReady = true;
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
first.audio.currentTime = 1.1; first.present(); first.destroy();
const remembered = new sandbox.VBoxFastPlayer(known, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('preference failed'));
remembered.video(key, 1000000);
assert.equal(decoder.config.hardwareAcceleration, 'prefer-software');
remembered.destroy();
// A decoder that rejects the first GOP is retried in software with the
// buffered keyframe, without creating another AudioContext or fetching again.
const retryTiming={tap:0,firstData:null,firstFrame:null,firstSound:null};
const retry = new sandbox.VBoxFastPlayer(c, canvas, retryTiming, ()=>assert.fail('retry failed'));
retry.sound(Uint8Array.from([1]), 100000);
retry.video(key, 1000000);
const hardware = decoder, audioContext = retry.audio;
hardware.callbacks.error(new Error('hardware decoding error'));
assert.notEqual(decoder,hardware);
assert.equal(decoder.config.hardwareAcceleration,'prefer-software');
assert.equal(decoder.chunk.type,'key');
assert.equal(retry.audio,audioContext);
assert.equal(retry.anchor, null);
retry.sound(Uint8Array.from([1]), 1000000);
retry.startupReady = true;
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
assert(Math.abs(retry.anchor.audio - 1.016) < 0.000001);
retry.audio.currentTime = 4;
retry.sound(Uint8Array.from([1]), 1000000);
assert(retry.nextAudio > retry.audio.currentTime, 'late audio advances common playback clock');
assert(Math.abs(retry.time(1000000) - (retry.nextAudio - 0.048)) < 0.000001, 'video PTS uses the same adjusted clock');
retry.destroy();
// A slightly late frame rebases the shared clock once and keeps future audio
// contiguous without overlapping buffers or dropping samples.
const recovery = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('recovery failed'));
recovery.startupReady = true; recovery.video(key, 1000000); recovery.sound(Uint8Array.from([1]), 1000000);
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
assert.equal(recovery.timing.firstFrame, null, 'picture waits for the audio clock');
assert(Math.abs(recovery.audio.starts[0].at - 1.016) < 0.000001);
recovery.audio.currentTime = 1.05;
recovery.sound(Uint8Array.from([1]), 1024000);
const rebased = recovery.anchor.audio;
assert(Math.abs(recovery.audio.starts[1].at - 1.066) < 0.000001);
assert(Math.abs(recovery.time(1024000) - 1.066) < 0.000001);
recovery.sound(Uint8Array.from([1]), 1048000);
assert.equal(recovery.anchor.audio, rebased, 'on-time frames do not move the clock');
assert(Math.abs(recovery.audio.starts[2].at - (recovery.audio.starts[1].at + recovery.audio.starts[1].duration)) < 0.000001);
assert.equal(recovery.audio.lastBufferLength, 1152, 'late recovery retains the full frame');
const drawsBeforeDestroy = draws;
recovery.destroy(); recovery.present();
assert.equal(draws, drawsBeforeDestroy, 'destroy prevents a pending presentation');
// A prioritized 3.84-second audio snapshot must not rebase or drop its tail,
// and it must not block reading the video that follows that snapshot.
const ahead = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('audio ahead failed'));
ahead.startupReady = true;
for (let i=0; i<160; i++) ahead.sound(Uint8Array.from([1]), 1000000+i*24000);
ahead.video(key, 1000000);
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
assert.equal(ahead.sources.size,160);
assert(Math.abs(ahead.anchor.audio - 1.016) < 0.000001);
assert(Math.abs(ahead.nextAudio - 4.856) < 0.000001);
assert.equal(ahead.audioBackpressure(),false, 'video may catch up to cached audio');
ahead.video(Uint8Array.from([0,0,1,0x41,1]), 3500000);
assert.equal(ahead.audioBackpressure(),true, 'steady state limits queued audio');
ahead.latestVideoPts = 1000000; ahead.nextAudio = ahead.audio.currentTime + 5.1;
assert.equal(ahead.audioBackpressure(),true, 'audio-only input remains bounded');
ahead.destroy(); assert.equal(ahead.sources.size,0);
// A future timestamp discontinuity is rebased so it cannot stall the reader.
const jump = new sandbox.VBoxFastPlayer(c, canvas, {tap:0,firstData:null,firstFrame:null,firstSound:null}, ()=>assert.fail('jump failed'));
jump.startupReady = true; jump.video(key, 1000000);
jump.sound(Uint8Array.from([1]), 1000000);
decoder.callbacks.output({timestamp:1000000,displayWidth:640,displayHeight:360,close(){}});
jump.sound(Uint8Array.from([1]), 11000000);
assert(Math.abs(jump.time(11000000) - (jump.audio.currentTime + 0.15)) < 0.000001);
// Compressed frames may accumulate while the small decoded queue is full.
jump.decoder.decodeQueueSize = 8;
for(let i=0;i<20;i++) jump.video(Uint8Array.from([0,0,1,0x41,1]), 12000000+i*40000);
assert.equal(jump.videoQueue.length,20);
jump.decoder.decodeQueueSize = 0;
jump.pumpVideo();
assert(jump.videoQueue.length < 20);
assert(jump.inFlight <= 16);
jump.destroy();
